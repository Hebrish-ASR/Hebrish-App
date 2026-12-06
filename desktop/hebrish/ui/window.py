"""Main window: header, then Voice Typing (the "dictate" page) / File / [History] / Dictionary / Models / Settings / About tabs.
History is there only while "Keep a history" is on (on by default again since 0.7.0, now
every transcript in a searchable SQLite file: hebrish.history)."""

import os
import sqlite3
import sys
import threading
import time

from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTime, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
                               QAbstractItemView, QHeaderView, QPushButton, QScrollArea,
                               QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QTimeEdit,
                               QToolButton, QVBoxLayout, QWidget)

from .. import __version__, agent_skills, audio, autostart, backup, bundles, cleanup, config, dictionary, model_store, paragraphs, transcripts, transforms, vad
from ..config import APP_NAME, CONFIG_PATH, DATA_DIR, MODELS_DIR, STATE_PATH, TAGLINE, load_json, threads
from ..hotkey import ACTIONS, SLOTS, describe, pretty
from ..inserter import copy_to_clipboard, parse_chord
from . import about
from .about import credit_html
from .mics import MicsCard, fill_combo, in_use
from .app import ICONS, icon
from .meter import LevelMeter, verdict
from .glidebar import GlideBar
from .icons import line_icon
from .style import BRAND_GREEN, GOLD, colours, display_font

OVERLAY = [("off", "Off"), ("finishing", "Only while the last words come in"),
           ("active", "While recording"), ("always", "Always (a mic button)")]
# Insert-as-you-go presets (R-2026-10-25-3: Fast 4, Normal 6, Relaxed 10 s; 0.7.1 had 3/5/8, 0.7.0
# 5/7/10). Any other value is Custom; -1 is the Custom entry's own data.
LIVE = [(0, "Off: everything when you stop"), (4, "Fast: every ~4 seconds"),
        (6, "Normal: every ~6 seconds"), (10, "Relaxed: every ~10 seconds"), (-1, "Custom…")]
STREAM = [("phrase", "A phrase at a time"),
          ("sentence", "A sentence at a time"), ("word", "Every word")]
# Outputs (1.000): config switches, any combination; at least one stays on.
OUTPUT = [("out_cursor", "At the cursor"), ("out_clipboard", "Clipboard"), ("out_window", "This window")]
OUTPUT_TIPS = {"out_cursor": "Paste each piece where your cursor is, as you talk",
               "out_clipboard": "Put the whole take on the clipboard when it ends",
               "out_window": "Show takes in the text box above, a blank line between them"}
PASTE_CHORDS = [("ctrl+v", "Paste with Ctrl+V"), ("ctrl+shift+v", "Paste with Ctrl+Shift+V (terminals)")]
FEEDBACK = [("beeps", "Beeps (start and stop)"), ("voice", "Voice (“Recording”, “Paused”, “Transcribing”…)"),
            ("off", "Off")]
QUIET_SOUND = [("off", "no sounds"), ("soft", "soft beeps only")]
# Saved silently, so no toast: moving the overlay
NO_TOAST = {"overlay_pos", "tm_gain_db", "tm_levels", "tm_audio_device", "mics"}


def card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    f = QFrame(objectName="card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 12, 16, 14)
    lay.setSpacing(8)
    if title:
        lay.addWidget(QLabel(title, objectName="cardTitle"))
    return f, lay


def parse_web_origins(text: str) -> list[str]:
    """Settings → Local API, Web pages allowed (B-109): space- or comma-separated origins, each
    scheme://host[:port] with no path; anything else is dropped. Order kept, duplicates removed."""
    out = []
    for tok in text.replace(",", " ").split():
        tok = tok.strip().rstrip("/")
        scheme, sep, rest = tok.partition("://")
        origin = scheme.lower() + "://" + rest.lower()
        if sep and scheme.lower() in ("http", "https") and rest and "/" not in rest and origin not in out:
            out.append(origin)
    return out


def muted(text="") -> QLabel:
    lbl = QLabel(text, objectName="muted")
    lbl.setWordWrap(True)
    return lbl


def dots(n: int, colour: str) -> str:
    n = max(0, min(5, int(n or 0)))
    return f"<span style='color:{colour}'>{'●' * n}</span><span style='color:#bbb'>{'●' * (5 - n)}</span>"


def ago(ts: float) -> str:
    d = time.time() - ts
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return time.strftime("%H:%M", time.localtime(ts))
    return time.strftime("%d %b %H:%M", time.localtime(ts))


def human_size(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def kilo(n: int) -> str:
    """History counts from 1,000 up, to the nearest thousand: 12,345 -> "12K"; from a million,
    to the nearest fifth of a million: 1,234,567 -> "1.2M", 1,300,000 -> "1.4M" (Daniel,
    2026-10-28). Halves round up. The exact figure goes in the tile's tooltip."""
    if n >= 999_500:                       # would round to 1,000K
        fifths = int(n / 200_000 + 0.5)
        return f"{fifths / 5:g}M"
    return f"{int(n / 1000 + 0.5):,}K" if n >= 1000 else f"{n:,}"


def stat_tile(title: str) -> tuple[QFrame, QLabel, QLabel]:
    """A small card: a big number (words) and a muted line under it (dictations, time)."""
    box, b = card(title)
    big = QLabel("0", objectName="statBig")
    small = muted()
    b.addWidget(big)
    b.addWidget(small)
    return box, big, small


HISTORY_PAGE = 100      # rows shown at a time in the History tab; "Show more" adds another page
CHANGELOG_URL = "https://hebrish.app/changelog"


class _BackupDone(QObject):
    """Backup (B-76) runs on a worker thread; this carries its result back to the GUI thread."""
    done = Signal(object, object, str)     # manifest, error, destination


MAIN_TABS = (("dictate", "Voice Typing"), ("file", "Transcription"), ("history", "History"))
# Ticked (formerly Maintainer mode) also on the main window, Ubuntu only for now (1.045, Daniel 2026-11-23).
if sys.platform.startswith("linux"):
    MAIN_TABS += (("ticked", "Ticked"),)
SETTINGS_TABS = (("settings", "Settings"), ("dictionary", "Dictionary"),
                 ("updates", "Updates"), ("diagnostics", "Diagnostics"), ("maintainer", "Ticked"),
                 ("about", "About"))
SETTINGS_KEYS = {k for k, _ in SETTINGS_TABS}


class SettingsWindow(QWidget):
    """Settings, Dictionary, Updates, Diagnostics and About in a window of their own
    (2026-11-12, Daniel), opened from the main window's header and the tray. Closing it hides it.
    The pages are the main window's (MainWindow.pages); only their tab widget lives here."""

    TITLE = f"{APP_NAME} settings"

    def __init__(self, main):
        super().__init__(None, Qt.Window)
        self.main = main
        self.setWindowTitle(self.TITLE)
        self.resize(640, 760)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        lay.addWidget(self.tabs, 1)
        footer = QWidget(objectName="footer")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 4, 12, 8)
        self.status_label = muted()
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fl.addWidget(self.status_label, 1)
        lay.addWidget(footer)
        self.tabs.currentChanged.connect(
            lambda i: self.tabs.widget(i) is getattr(main, "_about", None) and main._about.refresh())

    def add_toast(self):
        self.toast_label = QLabel("", self, objectName="toast")
        self.toast_label.setAlignment(Qt.AlignCenter)
        self.toast_label.hide()
        self._toast_timer = QTimer(self, singleShot=True, interval=1600, timeout=self.toast_label.hide)

    def showEvent(self, ev):
        super().showEvent(ev)
        self.main._refresh_shown()


class ModelsWindow(SettingsWindow):
    """The model manager in a window of its own (1.034, 2026-11-13, Daniel: too important to sit
    inside Settings). Opened from the main window's header ("Models"), the tray and present_tab
    ("model"). Same frame as SettingsWindow; its one page (MainWindow.pages["model"], the Models /
    Utilities sub-tabs) is the whole window, so `tabs` holds just that page with the tab bar hidden."""

    TITLE = f"{APP_NAME} models"

    def __init__(self, main):
        super().__init__(main)
        self.resize(720, 780)
        self.tabs.tabBar().hide()


class MainWindow(QMainWindow):
    _download_text = ""           # "120 / 640 MB · 18%", for the model card's status line

    def __init__(self, ctl):
        super().__init__()
        self.ctl, self.cfg = ctl, ctl.cfg
        self.quitting = False
        self.setWindowTitle(APP_NAME)
        self.resize(900, 760)          # 2026-11-12: Transcription has two panes (was 600 x 720)

        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header())
        outer.addWidget(self._app_update_bar())

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.pages = {}
        self.pages["dictate"] = self._dictate_page()
        from .transcribe import TranscribePage
        self.transcribe = self.pages["file"] = TranscribePage(ctl, card, muted)
        self.pages["history"] = self._history_page()
        self.pages["dictionary"] = self._dictionary_page()
        # Models has two sub-tabs (Daniel, 2026-10-29): the speech models by family, and Utilities
        # (Silero VAD, the paragraph model), which were an "Add-ons" tab at the end of the family
        # tabs, easy to miss to the right of the list.
        self.model_subtabs = QTabWidget()
        self.model_subtabs.setDocumentMode(True)
        self.model_subtabs.addTab(self._scroll(self._model_page()), "Models")
        self.model_subtabs.addTab(self._scroll(self._utilities_page()), "Utilities")
        self.pages["model"] = self.model_subtabs
        self.pages["settings"] = self._scroll(self._settings_page())
        self.pages["settings"].setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)   # labels wrap, never scroll sideways
        from .diagnostics import DiagnosticsPage
        self.pages["diagnostics"] = DiagnosticsPage(ctl, card, muted)
        from .updates import UpdatesPage
        self.pages["updates"] = UpdatesPage(card, muted)
        from .maintainer_page import MaintainerPage
        self.pages["maintainer"] = MaintainerPage(ctl, card, muted)
        self.pages["ticked"] = MaintainerPage(ctl, card, muted)     # main-window copy (Linux, MAIN_TABS)
        self.pages["about"] = self._about_page()
        # The main window holds the modes and History; everything else is in the Settings window
        # (2026-11-12, Daniel: "a clean separation between the main UI, the modes, and then the
        # other ones"). Up to 1.030 Dictionary, Models and Settings were tabs here, and Updates,
        # Diagnostics and About hidden tabs opened from the header.
        for key, label in MAIN_TABS:
            self.tabs.addTab(self.pages[key], label)
        self.tabs.setTabVisible(self.tabs.indexOf(self.pages["history"]), self.cfg["keep_history"])
        self.settings_win = SettingsWindow(self)
        for key, label in SETTINGS_TABS:
            self.settings_win.tabs.addTab(self.pages[key], label)
        self.settings_win.tabs.currentChanged.connect(self._refresh_shown)
        self.models_win = ModelsWindow(self)
        self.models_win.tabs.addTab(self.pages["model"], "Models")
        self.ctl.sig.piece.connect(self._append_piece)
        # The level meter repaints ~16 times a second, so only while the window is shown
        # (showEvent / hideEvent): up to 1.012 it woke the app all day in the tray.
        self._meter_timer = QTimer(self, interval=60, timeout=self._update_meter)
        self._meter_idle = False
        # Models and History are rebuilt only when they can be seen (update_model, show_history):
        # every take's state changes used to re-read the catalogue, each model's manifest and
        # state.json, walk the model folders, and rebuild 100 History rows, all on the GUI thread.
        self._models_dirty = self._history_dirty = False
        self._history_keep = True
        self.tabs.currentChanged.connect(self._refresh_shown)
        outer.addWidget(self.tabs, 1)

        # Footer: status on the left, the app version always visible on the right (0.6.3,
        # Daniel 2026-10-21: "more prominently displayed at the bottom"). It links to the changelog.
        footer = QWidget(objectName="footer")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 4, 12, 8)
        self.status_label = muted()
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fl.addWidget(self.status_label, 1)
        accent = colours()["accent"]
        self.version_label = QLabel(f'<a href="{CHANGELOG_URL}" style="color:{accent}; text-decoration:none">'
                                    f'{APP_NAME} {__version__}</a>',
                                    objectName="version")
        self.version_label.setOpenExternalLinks(True)
        self.version_label.setToolTip("What changed in this version")
        fl.addWidget(self.version_label, 0, Qt.AlignRight | Qt.AlignVCenter)
        outer.addWidget(footer)
        self.setCentralWidget(root)

        self._pulse = QTimer(self, interval=550, timeout=self._do_pulse)
        self.update_state()
        self.show_history()

        # Settings apply as they change; this says so.
        self.toast_label = QLabel("Settings saved", root, objectName="toast")
        self.toast_label.setAlignment(Qt.AlignCenter)
        self.toast_label.hide()
        self._toast_timer = QTimer(self, singleShot=True, interval=1600, timeout=self.toast_label.hide)
        self.settings_win.add_toast()
        self.models_win.add_toast()
        self.cfg.on_set = lambda key: key not in NO_TOAST and self.toast()

    # -- frame ---------------------------------------------------------------------
    def _header(self):
        h = QWidget(objectName="header")
        h.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(h)
        lay.setContentsMargins(18, 14, 18, 14)
        logo = QLabel()
        logo.setPixmap(icon("hebrish").pixmap(48, 48))
        lay.addWidget(logo)
        text = QVBoxLayout()
        text.setSpacing(0)
        title = QLabel(APP_NAME, objectName="title")
        title.setFont(display_font(24))          # Fraunces, as on hebrish.app
        text.addWidget(title)
        text.addWidget(QLabel(TAGLINE, objectName="tagline"))
        lay.addLayout(text, 1)
        self.header_buttons = {}
        # Models first, in its own window (1.034); the rest open the Settings window on that page.
        for key, name, label in (("model", "download", "Models"),
                                 ("settings", "settings", "Settings"), ("updates", "bell", "Updates"),
                                 ("diagnostics", "pulse", "Diagnostics"), ("about", "info", "About")):
            b = QToolButton(objectName="headerButton", text=label)
            b.setIcon(line_icon(name))
            b.setIconSize(QSize(16, 16))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.open_settings(k))
            self.header_buttons[key] = b
            lay.addWidget(b, 0, Qt.AlignVCenter)
        return h

    def open_settings(self, key: str = "settings"):
        """The Settings window on one of its pages (SETTINGS_TABS), or the Models window for "model"."""
        w = self.models_win if key == "model" else self.settings_win
        w.tabs.setCurrentWidget(self.pages[key])
        w.show()
        w.raise_()
        w.activateWindow()

    def _app_update_bar(self):
        """A new Hebrish app (0.6.2, app_update): a strip under the header with one action and
        "Not now". Unlike banner(), it never raises the window or switches tab."""
        bar = QFrame(objectName="updateBar")
        bar.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 8, 12, 8)
        self.app_update_label = QLabel()
        self.app_update_label.setWordWrap(True)
        self.app_update_label.setTextFormat(Qt.RichText)
        lay.addWidget(self.app_update_label, 1)
        self.app_update_btn = QPushButton(objectName="primary")
        self.app_update_btn.clicked.connect(self.ctl.app_update_action)
        later = QPushButton("Not now")
        later.clicked.connect(self.ctl.dismiss_app_update)
        lay.addWidget(self.app_update_btn, 0, Qt.AlignVCenter)
        lay.addWidget(later, 0, Qt.AlignVCenter)
        bar.hide()
        self.app_update_frame = bar
        return bar

    def show_app_update(self, rel, method, busy=False, error=""):
        head = f"<b>{APP_NAME} {rel.version} is available</b> (you have {__version__})."
        if method == "apt":
            text = head + " It installs from the Hebrish repository and asks for your password."
            btn = "Updating…" if busy else ("Try again" if error else "Update now")
        elif method == "deb-manual":
            text = (head + " Get the new .deb from hebrish.app. Installing it also adds the Hebrish "
                    "repository, so later updates install from here.")
            btn = "Download page"
        elif method == "windows":
            text = head + " Download the new zip from hebrish.app and replace this folder with it."
            btn = "Download page"
        elif method == "appimage":
            text = head + " Download the new AppImage from hebrish.app and replace this file with it."
            btn = "Download page"
        else:
            text = head + " You're running from source: pull the repository to update."
            btn = ""
        if error:
            text += f"<br><span style='color:#a12020'>{error}</span>"
        self.app_update_label.setText(text)
        self.app_update_btn.setText(btn)
        self.app_update_btn.setVisible(bool(btn))
        self.app_update_btn.setEnabled(not busy)
        self.app_update_frame.show()

    def hide_app_update(self):
        self.app_update_frame.hide()

    def app_update_status(self, text):
        self.app_status_label.setText(text)
        self.btn_restart.setVisible(bool(self.ctl.app_installed))

    def ask_restart(self, msg) -> bool:
        return QMessageBox.question(
            self, f"{APP_NAME} updated", f"{msg}\n\nRestart {APP_NAME} now to use the new version?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes

    @staticmethod
    def _scroll(w):
        s = QScrollArea()
        s.setWidgetResizable(True)
        s.setFrameShape(QFrame.NoFrame)
        s.setWidget(w)
        return s

    def present_tab(self, name: str = ""):
        if name in SETTINGS_KEYS or name == "model":
            self.open_settings(name)
            return
        if name:
            self.tabs.setCurrentWidget(self.pages[name])
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, ev):
        if not self.quitting:            # close = back to the tray
            ev.ignore()
            self.hide()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._meter_idle = False
        self._meter_timer.start()
        self._refresh_shown()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._meter_timer.stop()

    def _shown(self, page) -> bool:
        win = page.window()
        tabs = win.tabs if win in (self.settings_win, self.models_win) else self.tabs
        return win.isVisible() and tabs.currentWidget() is page

    def _refresh_shown(self, _i=None):
        """A tab came into view: bring Models or History up to date if they changed meanwhile."""
        if self._models_dirty and self._shown(self.pages["model"]):
            self.update_model()
        if self._history_dirty and self._shown(self.pages["history"]):
            self.show_history(keep_limit=self._history_keep)
        if self._shown(self.pages["settings"]):
            self._sync_transcripts()            # Your data: sizes and counts as of now

    # -- dictate -------------------------------------------------------------------
    def _dictate_page(self):
        """Record into the text box (and wherever Output sends it), with the mic, voice
        detection and a level meter on the same screen. 0.5.0 replaced the history list here."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 8)
        lay.setSpacing(10)

        # A banner stays until dismissed (its ✕) or replaced: up to 1.012 it had no way to close,
        # so a fixed problem ("Couldn't load the model") stayed on the tab for the session.
        self.banner_frame = QWidget()
        bl = QHBoxLayout(self.banner_frame)
        bl.setContentsMargins(0, 0, 0, 0)
        self.banner_label = QLabel(objectName="banner")
        self.banner_label.setWordWrap(True)
        self.banner_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bl.addWidget(self.banner_label, 1)
        close = QToolButton(text="✕", toolTip="Dismiss")
        close.setAutoRaise(True)
        close.clicked.connect(self.banner_frame.hide)
        bl.addWidget(close, 0, Qt.AlignTop)
        self.banner_frame.hide()
        lay.addWidget(self.banner_frame)

        top = QHBoxLayout()
        top.setSpacing(16)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.rec = QPushButton("Talk", objectName="record")
        self.rec.setFixedSize(104, 104)
        self.rec.setIconSize(QSize(18, 18))
        self.rec.setCursor(Qt.PointingHandCursor)
        self.rec.clicked.connect(self.ctl.toggle)
        col.addWidget(self.rec, 0, Qt.AlignHCenter)
        self.state_label = QLabel(alignment=Qt.AlignHCenter)
        self.state_label.setStyleSheet("font-size: 14px; font-weight: 600;")
        col.addWidget(self.state_label)
        row = QHBoxLayout()
        self.btn_pause = QPushButton("Pause")
        self.btn_pause.clicked.connect(self.ctl.pause)
        self.btn_discard = QPushButton("Discard")
        self.btn_discard.clicked.connect(lambda: self.ctl.cancel())
        row.addWidget(self.btn_pause)
        row.addWidget(self.btn_discard)
        col.addLayout(row)
        col.addLayout(self._language_toggle())
        col.addStretch(1)
        top.addLayout(col)

        box, b = card("Microphone")
        row = QHBoxLayout()
        self.mic = QComboBox()
        self.mic.setMinimumWidth(120)
        self.mic.setToolTip("The microphone in use. Changing it applies from the next take.")
        row.addWidget(self.mic, 1)
        refresh = QToolButton()
        refresh.setIcon(line_icon("refresh"))
        refresh.setText("↻")
        refresh.setToolTip("Rescan microphones")
        refresh.clicked.connect(self._fill_mics)
        row.addWidget(refresh)
        b.addLayout(row)
        self.mic_in_use = muted()
        self.mic_in_use.setWordWrap(True)
        b.addWidget(self.mic_in_use)
        # ASR Mic hint (2026-12-02): ASR Mic Tuner's processed input is running but dictation uses
        # something else. Shown, with a one-click switch, instead of silently using the raw mic.
        self.asr_hint = QWidget()
        row = QHBoxLayout(self.asr_hint)
        row.setContentsMargins(0, 0, 0, 0)
        self.asr_hint_text = QLabel()
        self.asr_hint_text.setWordWrap(True)
        self.asr_hint_text.setStyleSheet("color:#b26b00; font-size: 12px;")
        row.addWidget(self.asr_hint_text, 1)
        btn = QPushButton("Use ASR Mic")
        btn.setToolTip("Dictate from ASR Mic, the input ASR Mic Tuner cleans up and levels for speech recognition")
        btn.clicked.connect(lambda: self.ctl.use_asr_mic())
        row.addWidget(btn)
        self.asr_hint.hide()
        b.addWidget(self.asr_hint)
        self._found = []
        self._fill_mics()
        self.mic.currentIndexChanged.connect(self._on_mic)
        self.meter = LevelMeter()
        b.addWidget(self.meter)
        row = QHBoxLayout()
        self.meter_label = QLabel()
        self.meter_label.setStyleSheet("font-size: 12px;")
        row.addWidget(self.meter_label, 1)
        self.btn_test = QPushButton("Test mic")
        self.btn_test.setCheckable(True)
        self.btn_test.setToolTip("Watch the level without recording anything")
        self.btn_test.toggled.connect(self._on_test)
        row.addWidget(self.btn_test)
        b.addLayout(row)
        self.chk_vad = self._check("vad", "Voice detection: skip silent takes, trim long pauses",
                                   lambda: self.transcribe.set_vad(self.cfg["vad"]))
        self.chk_vad.setToolTip("One switch for every mode: Transcription has the same box, and it is in the tray menu.")
        b.addWidget(self.chk_vad)
        row = QHBoxLayout()
        row.addWidget(QLabel("Noise filter"))
        noise = self.noise_slider = QSlider(Qt.Horizontal, minimum=0, maximum=100, value=self.cfg["vad_noise_filter"])
        noise_lbl = QLabel(str(self.cfg["vad_noise_filter"]))
        noise_lbl.setMinimumWidth(28)
        noise.valueChanged.connect(lambda v: noise_lbl.setText(str(v)))
        noise.sliderReleased.connect(lambda: (self.cfg.set("vad_noise_filter", noise.value()), self.ctl.apply_vad()))
        row.addWidget(noise, 1)
        row.addWidget(noise_lbl)
        btn_cal = QPushButton("Calibrate…")
        btn_cal.setToolTip("Measure this mic and room, and get a suggested setting")
        btn_cal.clicked.connect(self._calibrate)
        row.addWidget(btn_cal)
        b.addLayout(row)
        b.addWidget(muted("Keeps room noise from turning into stray words. Turn it up if words appear "
                          "when you aren't speaking; turn it down if quiet speech gets missed."))
        top.addWidget(box, 1)
        lay.addLayout(top)

        self.hint_label = muted()
        lay.addWidget(self.hint_label)
        # Hebrew chosen but the Hebrew model isn't downloaded: one line, with Download (2026-11-16)
        self.lang_hint = QLabel()
        self.lang_hint.setTextFormat(Qt.RichText)
        self.lang_hint.setStyleSheet("font-size: 12px;")
        self.lang_hint.linkActivated.connect(lambda _: self._lang_download())
        self.lang_hint.hide()
        lay.addWidget(self.lang_hint)

        box, b = card()
        head = QHBoxLayout()
        head.addWidget(QLabel("Text", objectName="cardTitle"))
        head.addStretch(1)
        self.words = muted()
        head.addWidget(self.words)
        b.addLayout(head)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Takes appear here when Output has \"This window\" on, each "
                                     "after a blank line, and you can edit them. Every take is in "
                                     "History either way.")
        # 16 px since 1.000 (was 14; Daniel, 2026-10-24: "the size of the text in the window just a bit" larger)
        self.text.setStyleSheet("font-size: 16px;")
        b.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.btn_copy_text = QPushButton(line_icon("copy"), "Copy")
        self.btn_copy_text.clicked.connect(lambda: self._copy(self.text.toPlainText(), "Text copied."))
        self.btn_save_text = QPushButton(line_icon("save"), "Save")
        self.btn_save_text.clicked.connect(self._save_text)
        self.btn_clear_text = QPushButton(line_icon("clear"), "Clear")
        self.btn_clear_text.clicked.connect(self.text.clear)
        for w in (self.btn_copy_text, self.btn_save_text, self.btn_clear_text):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(QLabel("Output"))
        self.output_buttons = {}
        for key, label in OUTPUT:
            btn = QPushButton(label, checkable=True, checked=bool(self.cfg[key]), objectName="outputToggle")
            btn.setToolTip(OUTPUT_TIPS[key])
            btn.toggled.connect(lambda on, k=key: self._on_output(k, on))
            self.output_buttons[key] = btn
            row.addWidget(btn)
        b.addLayout(row)
        self.text.textChanged.connect(self._count)
        lay.addWidget(box, 1)
        self._count()
        return page

    # -- input language (Hebrew switching, 2026-11-16) ----------------------------------
    LANGUAGES = (("auto", "Auto", "Follow the keyboard: Hebrew layout, Hebrew model; anything else, English"),
                 ("en", "EN", "English (and code-switching): the main model"),
                 ("he", "עב", "Hebrew: the Hebrew model, whatever the keyboard"))

    def _language_toggle(self) -> QHBoxLayout:
        """Three buttons under the record button: Follow keyboard, EN, עב (config input_language)."""
        row = QHBoxLayout()
        row.setSpacing(2)
        self.lang_buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for val, label, tip in self.LANGUAGES:
            btn = QPushButton(label, checkable=True, objectName="outputToggle")
            btn.setToolTip(tip)
            btn.setChecked(self.cfg["input_language"] == val)
            btn.clicked.connect(lambda _=False, v=val: self.ctl.set_input_language(v))
            group.addButton(btn)
            self.lang_buttons[val] = btn
            row.addWidget(btn)
        self._lang_group = group
        return row

    def sync_language(self):
        """The toggle, the Settings combo and the hint, after a change from anywhere."""
        val = self.cfg["input_language"]
        for v, btn in getattr(self, "lang_buttons", {}).items():
            btn.setChecked(v == val)
        combo = getattr(self, "lang_combo", None)
        if combo is not None and combo.currentData() != val:
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(val)))
            combo.blockSignals(False)
        m, cur = self.ctl.hebrew_install()
        if val == "he" and cur is None and m is not None:
            self._lang_hint_missing()
        else:
            self.lang_hint.hide()
        self.update_model()

    def _lang_hint_missing(self):
        m = model_store.language_model("he")
        busy = m is not None and self.ctl.downloading_id == m.id
        self.lang_hint.setText(
            "Hebrew model not downloaded: dictating with your main model. "
            + ("<i>Downloading…</i>" if busy else f"<a href='#'>Download it ({m.download_mb if m else 72} MB)</a>"))
        self.lang_hint.show()

    def show_language(self, info: dict):
        """A take just started (Controller.take_language)."""
        if info.get("missing"):
            self._lang_hint_missing()
        elif self.cfg["input_language"] != "he" or info.get("lang") == "he":
            self.lang_hint.hide()

    def _lang_download(self):
        self.ctl.download_hebrew()
        self.present_tab("model")

    def _fill_mics(self):
        self._found = fill_combo(self.mic, self.cfg, "audio_device")
        self._show_mic()

    def _show_mic(self):
        from .. import mics as _mics
        self.mic_in_use.setText(f"In use: {in_use(self.cfg, found=self._found)}")
        advice = _mics.asr_mic_advice(self.cfg, self._found)
        self.asr_hint_text.setText(f"{advice} ASR Mic is running and recommended for dictation.")
        self.asr_hint.setVisible(bool(advice))

    def mics_changed(self):
        """Settings → Microphones changed an alias, the order or the Preferred order switch."""
        self._fill_mics()
        self.transcribe._fill_mics()

    def _on_mic(self, _i):
        self.cfg.set("audio_device", self.mic.currentData())
        self._show_mic()
        if hasattr(self, "mics_card"):
            self.mics_card.sync()
        if self.ctl.monitor.active:                 # re-open the test on the new mic
            self.ctl.stop_monitor()
            self._on_test(True)

    def _calibrate(self):
        from .calibrate import CalibrateDialog
        CalibrateDialog(self, self.ctl, self._set_noise_filter).exec()

    def _set_noise_filter(self, level):
        self.cfg.set("vad_noise_filter", level)
        self.noise_slider.setValue(level)
        self.ctl.apply_vad()

    def _on_test(self, on):
        if on:
            try:
                self.ctl.start_monitor()
            except Exception as e:
                self.btn_test.setChecked(False)
                self.banner(f"Couldn't open the microphone: {e}")
        else:
            self.ctl.stop_monitor()

    def _update_meter(self):
        if not self.meter.isVisible():          # another tab is open
            return
        src = self.ctl.meter_source
        if src is None:
            if not self._meter_idle:            # nothing to animate: draw the empty meter once
                self._meter_idle = True
                self.meter.set_source(None)
                self.meter_label.setText("<span style='color:gray'>Level: talk, or press Test mic</span>")
            return
        self._meter_idle = False
        self.meter.set_source(src)
        if src.paused:
            self.meter_label.setText("Paused")
        else:
            text, col = verdict(self.meter.rms_db, self.meter.clipping)
            self.meter_label.setText(f"<b style='color:{col}'>{text}</b> &nbsp;"
                                     f"<span style='color:gray'>{self.meter.rms_db:.0f} dB · peak "
                                     f"{self.meter.peak_db:.0f} dB</span>")

    def new_take(self, clear: bool):
        """A take is starting. With `clear_each_take` the text box starts empty (0.7.0, Daniel
        2026-10-22: it used to collect every take into one long blob); otherwise (the default
        since 1.000) the take starts after a blank line, so takes read as separate blocks
        (Daniel, 2026-10-24: "natural segments between the transcription"). Text is in History."""
        if clear:
            self.text.clear()
        self._take_break = True

    def _on_output(self, key, on):
        """An Output button. The last one on can't be turned off: with none, a take would go
        only to History, which looks like nothing happened."""
        if not on and not any(self.cfg[k] for k, _ in OUTPUT if k != key):
            self.output_buttons[key].blockSignals(True)
            self.output_buttons[key].setChecked(True)
            self.output_buttons[key].blockSignals(False)
            self.status("At least one output stays on.")
            return
        self.cfg.set(key, on)
        self.update_state()

    _take_break = False

    def _append_piece(self, text):
        cur = self.text.toPlainText()
        if self._take_break:
            # A take's first piece: a blank line after whatever earlier takes left in the box.
            self._take_break = False
            # Exactly one blank line, whatever trailing spaces or breaks the box ends with.
            body = cur.rstrip()
            self.text.setPlainText(body + "\n\n" + text.lstrip() if body else text.lstrip())
            self.text.moveCursor(self.text.textCursor().MoveOperation.End)
            self.text.ensureCursorVisible()
            return
        # streaming pieces and held full stops (0.7.1) carry their own leading space or mark
        sep = "" if not cur or cur.endswith((" ", "\n")) or text.startswith((" ", ".", ",", ";", ":", "?", "!")) else " "
        self.text.moveCursor(self.text.textCursor().MoveOperation.End)
        self.text.insertPlainText(sep + text)
        self.text.ensureCursorVisible()

    def _count(self):
        t = self.text.toPlainText()
        n = len(t.split())
        self.words.setText(f"{n} word{'s' if n != 1 else ''}" if n else "")
        for w in (self.btn_copy_text, self.btn_save_text, self.btn_clear_text):
            w.setEnabled(bool(t.strip()))

    def _save_text(self):
        """B-74: straight to the transcripts folder (Settings → Your data), as Markdown."""
        try:
            cur = model_store.active()
            meta = {"generator": f"Hebrish {__version__}", "source": "voice typing"}
            if cur:
                meta["model"] = cur[1].version
            path = transcripts.save(self.text.toPlainText(), str(config.transcripts_folder(self.cfg)),
                                    meta=meta)
        except OSError as e:
            self.banner(f"Couldn't save the text: {e}")
            return
        self.status(f"Saved {path}")

    def _copy(self, text, done="Copied."):
        try:
            copy_to_clipboard(text)
        except Exception as e:
            self.banner(f"Couldn't copy to the clipboard: {e}")
            return
        self.status(done)

    # -- history -----------------------------------------------------------------------
    def _history_page(self):
        """Search box, word counts (today / 7 days / all time), the transcripts, and where they
        are stored. Everything comes from ctl.history (hebrish.history, SQLite + FTS5)."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 8)
        lay.setSpacing(10)

        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self.stat_tiles = {}
        for key, title in (("today", "Today"), ("week", "Last 7 days"), ("all", "All time")):
            box, big, small = stat_tile(title)
            self.stat_tiles[key] = (big, small)
            tiles.addWidget(box, 1)
        lay.addLayout(tiles)

        box, blay = card()
        head = QHBoxLayout()
        self.hist_search = QLineEdit()
        self.hist_search.setPlaceholderText("Search your dictations (all words, beginnings match: “shak” finds Shakshuka)")
        self.hist_search.setClearButtonEnabled(True)
        self._search_timer = QTimer(self, singleShot=True, interval=250, timeout=self.show_history)
        self.hist_search.textChanged.connect(lambda _t: self._search_timer.start())
        head.addWidget(self.hist_search, 1)
        self.btn_clear = QPushButton(line_icon("trash"), "Clear history")
        self.btn_clear.clicked.connect(self._confirm_clear)
        head.addWidget(self.btn_clear)
        blay.addLayout(head)
        self.hist_count = muted()
        blay.addWidget(self.hist_count)
        self.hist_box = QVBoxLayout()
        self.hist_box.setSpacing(6)
        inner = QWidget()
        inner.setLayout(self.hist_box)
        sc = self._scroll(inner)
        sc.setMinimumHeight(180)
        blay.addWidget(sc, 1)
        lay.addWidget(box, 1)

        box, b = card("Stored on this computer")
        self.hist_where = muted()
        self.hist_where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.hist_where.setWordWrap(True)
        b.addWidget(self.hist_where)
        row = QHBoxLayout()
        opn = QPushButton(line_icon("folder"), "Open folder")
        opn.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.ctl.history.path.parent))))
        exp = QPushButton(line_icon("export"), "Export…")
        exp.setToolTip("Every transcript as JSON Lines, oldest first")
        exp.clicked.connect(self._export_history)
        bak = QPushButton(line_icon("export"), "Back up…")
        bak.setToolTip("Settings → Your data: history, saved transcripts, dictionary and settings in one archive")
        bak.clicked.connect(self.back_up)
        row.addWidget(opn)
        row.addWidget(exp)
        row.addWidget(bak)
        row.addStretch(1)
        b.addLayout(row)
        lay.addWidget(box)
        self._hist_limit = HISTORY_PAGE
        return page

    # -- personal dictionary (0.8.0) ---------------------------------------------------------
    def _dictionary_page(self):
        """The personal dictionary (hebrish.dictionary; rules in ../shared/personal-dictionary.md):
        a table of entries, a row to add one, Remove. Every change is saved at once."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 8)
        lay.setSpacing(10)

        box, b = card("Add a word")
        b.addWidget(muted("Words you want written your way: names, brands, Hebrew terms. Hebrish corrects "
                          "the model's text after it is written, from the next take; it can't teach the "
                          "model new sounds. “Heard as” is what the model writes instead (optional; "
                          "separate several with commas)."))
        row = QHBoxLayout()
        self.dict_word = QLineEdit()
        self.dict_word.setPlaceholderText("Word, e.g. Hebrish")
        self.dict_heard = QLineEdit()
        self.dict_heard.setPlaceholderText("Heard as, e.g. hebrew ish")
        add = QPushButton(line_icon("plus"), "Add")
        add.clicked.connect(self._dict_add)
        for e in (self.dict_word, self.dict_heard):
            e.returnPressed.connect(self._dict_add)
        row.addWidget(self.dict_word, 1)
        row.addWidget(self.dict_heard, 1)
        row.addWidget(add)
        b.addLayout(row)
        lay.addWidget(box)

        box, b = card("Your words")
        self.dict_table = t = QTableWidget(0, 2)
        t.setHorizontalHeaderLabels(["Word", "Heard as"])
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        b.addWidget(t, 1)
        row = QHBoxLayout()
        self.dict_count = muted()
        row.addWidget(self.dict_count, 1)
        rm = QPushButton(line_icon("minus"), "Remove")
        rm.clicked.connect(self._dict_remove)
        row.addWidget(rm)
        b.addLayout(row)
        lay.addWidget(box, 1)
        self._dict_show()
        return page

    def _dict_show(self):
        self.dict_entries = dictionary.load()
        t = self.dict_table
        t.setRowCount(len(self.dict_entries))
        for i, e in enumerate(self.dict_entries):
            t.setItem(i, 0, QTableWidgetItem(e["word"]))
            t.setItem(i, 1, QTableWidgetItem(", ".join(e["heard"])))
        n = len(self.dict_entries)
        self.dict_count.setText(f"{n} word{'s' if n != 1 else ''} · {dictionary.PATH}" if n
                                else "No words yet.")

    def _dict_add(self):
        word = self.dict_word.text().strip()
        if not word:
            return
        heard = [h.strip() for h in self.dict_heard.text().split(",") if h.strip()]
        # From the file, not self.dict_entries: the local API may have added words since (B-87)
        entries = [e for e in dictionary.load() if e["word"] != word]   # adding a word again replaces it
        entries.append({"word": word, "heard": heard})
        if not self._dict_save(entries):
            return
        self.dict_word.clear()
        self.dict_heard.clear()
        self._dict_show()
        self.toast("Dictionary saved")

    def _dict_remove(self):
        rows = {i.row() for i in self.dict_table.selectedIndexes()}
        if not rows:
            self.status("Select the words to remove first.")
        else:
            gone = {self.dict_entries[i]["word"] for i in rows}
            if self._dict_save([e for e in dictionary.load() if e["word"] not in gone]):
                self._dict_show()
                self.toast("Dictionary saved")

    def _dict_save(self, entries) -> bool:
        try:
            dictionary.save(entries)
            return True
        except OSError as e:
            self.banner(f"Couldn't save the dictionary ({dictionary.PATH}): {e}")
            return False

    def _on_history_setting(self):
        on = self.cfg["keep_history"]
        self.tabs.setTabVisible(self.tabs.indexOf(self.pages["history"]), on)
        if not on and self.ctl.history.count() and QMessageBox.question(
                self, "History", "Also delete the saved history?") == QMessageBox.Yes:
            self.ctl.clear_history()

    def _confirm_clear(self):
        n = self.ctl.history.count()
        if n and QMessageBox.question(
                self, "Clear history", f"Delete all {n:,} transcript{'s' if n > 1 else ''}"
                "? This can't be undone."
        ) == QMessageBox.Yes:
            self.ctl.clear_history()

    def _export_history(self):
        """CSV (0.7.3: timestamp, transcription, model version and exact weights, for a
        spreadsheet or your own analysis) or JSON Lines (every column)."""
        name = time.strftime("hebrish-history-%Y-%m-%d.csv")
        path, chosen = QFileDialog.getSaveFileName(self, "Export history", str(Path.home() / name),
                                                   "CSV (*.csv);;JSON Lines (*.jsonl);;All files (*)")
        if path:
            jsonl = path.endswith(".jsonl") or (chosen.startswith("JSON") and not path.endswith(".csv"))
            try:
                n = (self.ctl.history.export_jsonl if jsonl else self.ctl.history.export_csv)(Path(path))
            except (OSError, sqlite3.Error) as e:
                self.banner(f"Couldn't export the history to {path}: {e}")
                return
            self.status(f"Exported {n:,} transcripts to {path}")

    def _edit_entry(self, h):
        # From the file, not the row as drawn: the local API may have corrected or deleted it (B-108)
        h = self.ctl.history.get(h["id"])
        if h is None:
            self.status("That transcript has been deleted.")
            self.show_history(keep_limit=True)
            return
        text, ok = QInputDialog.getMultiLineText(
            self, "Correct the transcript",
            "Fix any words the model got wrong. The original is kept alongside, so corrections "
            "can become training data.", h["text"])
        if not (ok and text.strip() and text.strip() != h["text"]):
            return
        now = self.ctl.history.get(h["id"])     # the dialog spins the event loop: the API can run meanwhile
        if now is None:
            self.status("That transcript was deleted while you were correcting it.")
            self.show_history(keep_limit=True)
            return
        if now["text"] != h["text"] and QMessageBox.question(
                self, "Correct the transcript", "This transcript was changed while you were correcting "
                "it (by an agent, through the local API). Save your version over it?") != QMessageBox.Yes:
            self.show_history(keep_limit=True)
            return
        self._history_edit(self.ctl.history.update_text, h["id"], text)
        self.ctl.emit("history", {"action": "edited", "id": h["id"], "source": h["source"]})

    def _delete_entry(self, h):
        self._history_edit(self.ctl.history.delete, h["id"])
        self.ctl.emit("history", {"action": "deleted", "id": h["id"], "source": h["source"]})

    def _history_edit(self, fn, *args):
        try:
            fn(*args)
        except sqlite3.Error as e:
            self.banner(f"Couldn't change the history: {e}")
        self.show_history(keep_limit=True)

    def _more(self):
        self._hist_limit += HISTORY_PAGE
        self.show_history(keep_limit=True)

    def _show_stats(self):
        st = self.ctl.history.stats()
        for key, (big, small) in self.stat_tiles.items():
            a = st[key]
            big.setText(f"{kilo(a['words'])} words")
            mins = a["seconds"] / 60
            spoken = f" · {mins / 60:.1f} h" if mins >= 90 else f" · {mins:.0f} min" if mins >= 1 else ""
            small.setText(f"{kilo(a['dictations'])} dictation{'s' if a['dictations'] != 1 else ''}{spoken}")
            exact = f"{a['words']:,} words, {a['dictations']:,} dictations"
            big.setToolTip(exact)
            small.setToolTip(exact)
        if st["since"]:
            self.stat_tiles["all"][1].setToolTip(
                f"{st['all']['words']:,} words, {st['all']['dictations']:,} dictations "
                f"since {time.strftime('%d %b %Y', time.localtime(st['since']))}, "
                f"on {st['days_active']} day{'s' if st['days_active'] != 1 else ''}")

    def show_history(self, keep_limit=False):
        if not self._shown(self.pages.get("history")):
            # rebuilt when the tab is opened (_refresh_shown); a reset of the page count wins
            self._history_keep = self._history_keep and keep_limit if self._history_dirty else keep_limit
            self._history_dirty = True
            return
        self._history_dirty = False
        hist = self.ctl.history
        while self.hist_box.count():
            w = self.hist_box.takeAt(0).widget()
            if w:
                w.hide()                # deleteLater waits for the event loop; don't paint it meanwhile
                w.deleteLater()
        if not keep_limit:
            self._hist_limit = HISTORY_PAGE
        q = self.hist_search.text().strip()
        rows = hist.search(q, self._hist_limit + 1) if q else hist.recent(self._hist_limit + 1)
        more = len(rows) > self._hist_limit
        rows = rows[:self._hist_limit]
        total = hist.count()
        if q:
            self.hist_count.setText(f"{len(rows)}{'+' if more else ''} match{'es' if len(rows) != 1 else ''} "
                                    f"for “{q}”, best first")
        else:
            self.hist_count.setText(f"{total:,} transcript{'s' if total != 1 else ''}, newest first"
                                    if total else "")
        if not rows:
            empty = muted("No matches." if q else "Nothing yet. Every transcript is added here from now on.")
            empty.setAlignment(Qt.AlignCenter)
            self.hist_box.addWidget(empty)
        for h in rows:
            row = QFrame()
            row.setStyleSheet("QFrame { border-bottom: 1px solid palette(midlight); }"
                              "QLabel, QToolButton { border: none; }")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 6, 4, 6)
            col = QVBoxLayout()
            col.setSpacing(2)
            shown = h.get("snippet") or h["text"]
            t = QLabel(objectName="transcript")
            if h.get("snippet"):
                esc = shown.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                t.setText(esc.replace("[", f"<b style='color:{colours()['accent']}'>").replace("]", "</b>"))
            else:
                t.setTextFormat(Qt.PlainText)
                t.setText(shown)
            t.setWordWrap(True)
            t.setTextInteractionFlags(Qt.TextSelectableByMouse)
            col.addWidget(t)
            bits = [ago(h["at"]), f"{h['words']} words"]
            if h["seconds"]:
                bits.append(f"{h['seconds']:.0f} s")
            if h["source"] != "dictate":
                bits.append({"file": "from a file", "record": "Transcription Mode", "import": "imported"}.get(h["source"], h["source"]))
            if h["original"]:
                bits.append("corrected")
            if h["audio"]:
                bits.append("audio kept")
            col.addWidget(muted(" · ".join(bits)))
            rl.addLayout(col, 1)
            for name, label, fn in (("copy", "Copy", lambda _=False, s=h["text"]: self._copy(s, "Transcript copied.")),
                                    ("edit", "Correct", lambda _=False, e=h: self._edit_entry(e)),
                                    ("trash", "Delete", lambda _=False, e=h: self._delete_entry(e))):
                b = QToolButton()
                b.setIcon(line_icon(name))
                b.setText(label)
                b.setToolTip(label)
                b.setToolButtonStyle(Qt.ToolButtonIconOnly)
                b.setIconSize(QSize(16, 16))
                b.clicked.connect(fn)
                rl.addWidget(b, 0, Qt.AlignTop)
            self.hist_box.addWidget(row)
        if more:
            b = QPushButton("Show more")
            b.clicked.connect(self._more)
            self.hist_box.addWidget(b, 0, Qt.AlignHCenter)
        self.hist_box.addStretch(1)
        self.btn_clear.setEnabled(bool(total))
        self._show_stats()
        self.hist_where.setText(f"History database (SQLite): {hist.path} ({human_size(hist.size_bytes())}). "
                                "Text only, no audio. Nothing leaves this computer. Every place your "
                                "data is kept: Settings → Your data.")

    def history_maintained(self, out, err):
        """History upkeep finished (Controller.maintain_history): new size in both places."""
        self.pages["diagnostics"].show_history_card(out, err)
        if self.cfg["keep_history"]:
            self.show_history(keep_limit=True)

    def _do_pulse(self):
        self.rec.setProperty("pulse", not self.rec.property("pulse"))
        self.rec.style().unpolish(self.rec)
        self.rec.style().polish(self.rec)

    def update_state(self):
        st = self.ctl.state
        self.rec.setProperty("state", st)
        self.rec.setProperty("pulse", False)
        queued = st == "busy" and self.ctl.queued_ok       # earlier takes transcribing: Talk still works
        self.rec.setText({"idle": "Talk", "recording": "Stop", "busy": "Talk" if queued else "…"}[st])
        self.rec.setIcon(line_icon("stop" if st == "recording" else "mic",
                                   "white" if st == "recording" else colours()["on_accent"])
                         if st == "recording" or st == "idle" or queued else QIcon())
        self.rec.setEnabled(st != "busy" or queued)
        rec = st == "recording"
        self.btn_pause.setEnabled(rec)
        self.btn_pause.setText("Resume" if rec and self.ctl.recorder.paused else "Pause")
        self.btn_discard.setEnabled(rec)
        self.mic.setEnabled(not rec)
        if rec and self.btn_test.isChecked():
            self.btn_test.setChecked(False)
        self.btn_test.setEnabled(st == "idle")
        self.rec.style().unpolish(self.rec)
        self.rec.style().polish(self.rec)
        self._pulse.start() if st == "recording" else self._pulse.stop()
        self.state_label.setText("Paused" if st == "recording" and self.ctl.recorder.paused else
                                 "Listening… (last take still transcribing)" if st == "recording" and self.ctl.pending else
                                 "Transcribing… Talk to start the next" if queued else
                                 {"idle": "Ready", "recording": "Listening…", "busy": "Working…"}[st])
        self.hint_label.setText(describe(self.cfg))
        for slot, lbl in getattr(self, "hk_labels", {}).items():
            lbl.setText(pretty(self.cfg[slot]))
        self.update_model()

    # -- models --------------------------------------------------------------------
    def _model_page(self):
        """One tab per line (Sabich, Jachnun, Shakshuka, stock), each listing the versions this app
        runs, each with its own Download / Use / Delete (Daniel, 2026-10-29: "a very long list ...
        easier if we had tabs so you could browse by model family"; before, every line and variant
        was one long list). Versions this app can't run fold into one link under them. Then updates
        and the storage folder."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)
        # Bundles (B-79, Daniel 2026-10-31): a named set of models downloaded with one click,
        # from the catalogue's `bundles` (bundles.py). Rows are refreshed in _update_bundles.
        box, b = card("Bundles")
        b.addWidget(muted("Download a set of models in one go. Anything already downloaded is skipped."))
        self.bundle_rows: dict[str, dict] = {}
        for bd in bundles.bundles():
            row = QHBoxLayout()
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(QLabel(f"<b>{bd['name']}</b>"))
            words = QLabel(bd.get("summary", ""))
            words.setWordWrap(True)
            col.addWidget(words)
            status = QLabel()
            status.setStyleSheet("font-size: 12px;")
            status.setTextFormat(Qt.RichText)
            status.setWordWrap(True)     # the "To download" list is long: unwrapped, it widened the
            col.addWidget(status)        # page past a narrow window and hid the button (2026-10-31)
            row.addLayout(col, 1)
            btn = QPushButton(line_icon("download", "white"), "Download", objectName="primary")
            btn.clicked.connect(lambda _=False, i=bd["id"]: self.ctl.download_bundle(i))
            row.addWidget(btn, 0, Qt.AlignTop)
            b.addLayout(row)
            self.bundle_rows[bd["id"]] = {"status": status, "btn": btn}
        lay.addWidget(box)
        box, b = card("Models")
        top = QHBoxLayout()
        self.models_intro = muted()
        self.models_intro.setTextFormat(Qt.RichText)
        self.models_intro.setOpenExternalLinks(True)
        top.addWidget(self.models_intro, 1)
        helper = QPushButton(line_icon("help"), "Help me choose…")
        helper.clicked.connect(self._help_choose)
        top.addWidget(helper, 0, Qt.AlignTop)
        b.addLayout(top)
        self.family_tabs = QTabWidget()
        self.family_tabs.setDocumentMode(True)
        self.family_tabs.setIconSize(QSize(20, 20))
        b.addWidget(self.family_tabs)
        self.model_rows: dict[str, dict] = {}
        lay.addWidget(box)
        self.hebrew_box, self.hebrew_lay = card("Hebrew")     # filled in update_model (_hebrew_section)
        lay.addWidget(self.hebrew_box)
        box, b = card("Updates")
        self.model_label = QLabel()
        self.model_label.setWordWrap(True)
        self.model_label.setTextFormat(Qt.RichText)
        self.model_label.setOpenExternalLinks(True)
        b.addWidget(self.model_label)
        row = QHBoxLayout()
        self.btn_check = QPushButton("Check for updates")
        self.btn_check.clicked.connect(lambda: self.ctl.check_all_updates(manual=True))   # every model (B-79)
        self.btn_update = QPushButton("Update", objectName="primary")
        self.btn_update.clicked.connect(lambda: self.ctl.latest and self.ctl.download(self.ctl.latest))
        self.btn_update_all = QPushButton("Update all", objectName="primary")      # B-79
        self.btn_update_all.clicked.connect(self.ctl.update_all)
        self.btn_cancel = QPushButton("Cancel download")
        self.btn_cancel.clicked.connect(lambda: self.ctl.downloading and self.ctl.downloading.set())
        for w in (self.btn_check, self.btn_update, self.btn_update_all, self.btn_cancel):
            row.addWidget(w)
        row.addStretch(1)
        b.addLayout(row)
        lay.addWidget(box)

        box, b = card("Where the models are stored")
        self.store_label = QLabel()
        self.store_label.setWordWrap(True)
        self.store_label.setTextFormat(Qt.RichText)
        self.store_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        b.addWidget(self.store_label)
        row = QHBoxLayout()
        change = QPushButton(line_icon("folder"), "Change folder…")
        change.clicked.connect(self._change_store)
        self.btn_store_default = QPushButton("Use the default folder")
        self.btn_store_default.clicked.connect(lambda: self._set_store(""))
        opener = QPushButton("Open folder")
        opener.clicked.connect(self._open_store)
        for w in (change, self.btn_store_default, opener):
            row.addWidget(w)
        row.addStretch(1)
        b.addLayout(row)
        lay.addWidget(box)
        lay.addStretch(1)
        return page

    def _family_page(self, ln) -> QWidget:
        """A line's tab: what it is for, its versions this app runs, then the rest folded away."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 10, 0, 0)
        lay.setSpacing(0)
        text = QLabel()
        text.setWordWrap(True)
        text.setTextFormat(Qt.RichText)
        text.setOpenExternalLinks(True)
        link = f" <a href='{ln.card}'>About {ln.name}</a>" if ln.card else ""
        text.setText(f"<span style='color:gray'>{ln.summary}</span>{link}")
        text.setContentsMargins(4, 0, 4, 8)
        lay.addWidget(text)
        for v in ln.variants:
            if v.available:
                self.model_rows[v.id] = self._model_row(v, lay)
        others = [v for v in ln.variants if not v.available]
        if others:
            self._other_versions(others, lay)
        lay.addStretch(1)
        return page

    def _model_row(self, m, lay) -> dict:
        """One version: name, one line on who it is for, speed/accuracy, its state, and
        Download / Use / Delete. Hardware, base model, licence and files sit under Details."""
        f = QFrame(objectName="modelRow")
        outer = QHBoxLayout(f)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(3)
        head = QHBoxLayout()
        head.addWidget(QLabel(f"<b style='font-size:14px'>{m.name}</b>"))
        chip = QLabel(objectName="chip")
        chip.setStyleSheet(f"background: {BRAND_GREEN}; color: white; border-radius: 9px; padding: 1px 8px;"
                           " font-size: 11px; font-weight: 600;")
        chip.hide()
        head.addWidget(chip)
        is_rec = m.id == model_store.recommended_id()
        rec = QLabel("Recommended")
        rec.setStyleSheet("color: #0f6b5c; border: 1px solid #0f6b5c; border-radius: 9px;"
                          " padding: 0 7px; font-size: 11px;")
        rec.setVisible(is_rec)
        head.addWidget(rec)
        head.addStretch(1)
        col.addLayout(head)
        if m.recommendation:
            words = QLabel(m.recommendation)
            words.setWordWrap(True)
            col.addWidget(words)
        if not m.language:            # a language model isn't on the English speed/accuracy scale
            facts = muted()
            facts.setTextFormat(Qt.RichText)
            facts.setText(f"Speed {dots(m.speed, GOLD)} &nbsp; Accuracy {dots(m.accuracy, BRAND_GREEN)}")
            col.addWidget(facts)
        status = QLabel()
        status.setStyleSheet("font-size: 12px;")
        status.setWordWrap(True)
        status.setTextFormat(Qt.RichText)
        col.addWidget(status)
        self._technical(m, col)
        pbar = GlideBar()
        pbar.hide()
        col.addWidget(pbar)
        outer.addLayout(col, 1)
        btns = QVBoxLayout()
        btns.setSpacing(4)
        dl = QPushButton(line_icon("download", "white"), "Download", objectName="primary")
        dl.clicked.connect(lambda _=False, mid=m.id: self._download_model(mid))
        use = QPushButton("Use this one")
        use.clicked.connect(lambda _=False, mid=m.id: self.ctl.use_model(mid))
        rm = QPushButton("Delete")
        rm.clicked.connect(lambda _=False, mid=m.id: self._delete_model(mid))
        for w in (dl, use, rm):
            btns.addWidget(w)
        btns.addStretch(1)
        outer.addLayout(btns)
        lay.addWidget(f)
        return {"frame": f, "chip": chip, "status": status, "pbar": pbar, "dl": dl, "use": use, "rm": rm,
                "rec": is_rec}

    # Utilities (Daniel, 2026-10-29; first an "Add-ons" tab among the families): small models that
    # help the speech model, each optional, grouped under a heading: (heading, ((id, name, words,
    # size, technical text), ...)).
    UTILITIES = (
        ("Audio components", ((vad.MODEL_ID, "Silero VAD", "Voice detection that tells speech from fans, traffic and café "
         "noise, so silent takes are skipped and long pauses aren't transcribed. Used when Voice "
         "detection is on (Voice Typing tab).", "",
         "Silero VAD by the Silero team (MIT licence), the copy published with sherpa-onnx; included "
         "with the app (0.6 MB). Runs on the processor, about 10 ms per second of audio. Turned off, "
         "voice detection goes by loudness."),)),
        ("Post-processing", ((paragraphs.MODEL_ID, "Paragraph model", "Splits long transcripts into paragraphs where the "
         "topic moves on. Used in Transcription Mode when Paragraphs is set to Paragraph model.",
         "34 MB", "A small MiniLM text model (ONNX, int8). Without it, paragraphs are time-based."),)),
    )
    # After the paragraph model: one row per clean-up model the catalogue offers here
    # (cleanup.entries(), 2026-10-30), then the *Clean up* checkbox they share.
    CLEANUP_HEADING = "Post-processing"

    @staticmethod
    def _cleanup_item(e: dict) -> tuple:
        """(id, name, words, size, technical text) for a clean-up model's Utilities row. The name
        is the catalogue's short_name (licence: "S1-mini" by "Superwhisper")."""
        words = ("Cleans up finished transcripts in Transcription Mode: punctuation and capitals, "
                 "filler and repeated words, numbers and currency, and paragraphs. If it fails, the "
                 "transcript is kept as transcribed.")
        if e.get("experimental"):
            words += " Experimental: a fine-tune for dictation clean-up, still being tested."
        size = f"{e['download_mb']} MB" if e.get("download_mb") else ""
        tech = (f"{e.get('technical', '')} Licence: {e.get('licence', '')}: "
                f"<a href='{e.get('card', '')}'>model card</a>. The llama.cpp runtime (about 23 MB) is "
                "downloaded once, with the first clean-up model, and shared. "
                f"{e.get('hardware', '')}; a few seconds per paragraph. Its paragraphs replace the "
                "Paragraphs setting.")
        return e["id"], cleanup.label(e), words, size, tech

    @staticmethod
    def _title_item(e: dict) -> tuple:
        """(id, name, words, size, technical text) for the title model's Utilities row (B-75)."""
        words = ("Gives each saved transcript a short title: in the file name, the front matter and the "
                 "heading. Without it, transcripts are named by their time.")
        size = f"{e['download_mb']} MB" if e.get("download_mb") else ""
        tech = (f"{e.get('technical', '')} Licence: {e.get('licence', '')}: "
                f"<a href='{e.get('card', '')}'>model card</a>. The llama.cpp runtime (about 23 MB) is "
                f"shared with the clean-up models. {e.get('hardware', '')}; under two seconds a title.")
        return e["id"], cleanup.label(e), words, size, tech

    @staticmethod
    def _transform_item(e: dict) -> tuple:
        """(id, name, words, size, technical text) for the transform model's Utilities row (B-82)."""
        words = ("Runs Transform… on the Transcription tab: rewrites a transcript with a prompt from the "
                 "library (an email, a to-do list, meeting minutes, a post …).")
        size = f"{e['download_mb']} MB" if e.get("download_mb") else ""
        tech = (f"{e.get('technical', '')} Licence: {e.get('licence', '')}: "
                f"<a href='{e.get('card', '')}'>model card</a>. The llama.cpp runtime (about 23 MB) is "
                f"shared with the clean-up models. {e.get('hardware', '')}.")
        return e["id"], cleanup.label(e), words, size, tech

    def _utilities_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)
        lay.addWidget(muted("Small models that work alongside the speech model, offline."))
        self.addon_rows = {}
        self.cleanup_ids = []
        self.cleanup_check = None
        self.title_ids = []
        self.transform_ids = []
        for heading, items in self.UTILITIES:
            box, b = card(heading)
            for item in items:
                b.addWidget(self._utility_row(*item))
            if heading == self.CLEANUP_HEADING:
                for e in cleanup.entries():
                    self.cleanup_ids.append(e["id"])
                    b.addWidget(self._utility_row(*self._cleanup_item(e), experimental=bool(e.get("experimental"))))
                if self.cleanup_ids:
                    self.cleanup_check = self._check("tm_cleanup", "Clean up Transcription Mode transcripts",
                                                     lambda: self.transcribe.sync_cleanup())
                    self.cleanup_check.setContentsMargins(10, 4, 10, 0)
                    b.addWidget(self.cleanup_check)
                for e in cleanup.entries("text_title"):
                    self.title_ids.append(e["id"])
                    b.addWidget(self._utility_row(*self._title_item(e)))
                if self.title_ids:
                    row = QHBoxLayout()
                    row.setContentsMargins(10, 4, 10, 0)
                    row.addWidget(self._check("titles", "Give saved transcripts a title"))
                    row.addSpacing(12)
                    row.addWidget(QLabel("Longest title"))
                    n = QSpinBox(minimum=16, maximum=120, suffix=" characters", value=int(self.cfg["title_max_chars"]))
                    n.setToolTip("Titles are cut at a word end to fit")
                    n.valueChanged.connect(lambda v: self.cfg.set("title_max_chars", v))
                    self.title_max = n
                    row.addWidget(n)
                    row.addStretch(1)
                    b.addLayout(row)
                for e in transforms.entries():
                    self.transform_ids.append(e["id"])
                    b.addWidget(self._utility_row(*self._transform_item(e), experimental=bool(e.get("experimental"))))
            lay.addWidget(box)
        lay.addStretch(1)
        return page

    def _utility_row(self, aid, name, words, size, tech, experimental=False) -> QFrame:
        f = QFrame(objectName="modelRow")
        f.setStyleSheet("#modelRow { border: none; border-bottom: 1px solid palette(midlight); }"
                        " #modelRow QLabel { border: none; background: transparent; }")
        outer = QHBoxLayout(f)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(3)
        head = QHBoxLayout()
        head.addWidget(QLabel(f"<b style='font-size:14px'>{name}</b>"))
        chip = QLabel("✓ Used by Clean up")         # the chosen clean-up model
        chip.setStyleSheet(f"background: {BRAND_GREEN}; color: white; border-radius: 9px; padding: 1px 8px;"
                           " font-size: 11px; font-weight: 600;")
        chip.hide()
        head.addWidget(chip)
        if experimental:
            tag = QLabel("Experimental")
            tag.setStyleSheet("color: #8a5a00; border: 1px solid #8a5a00; border-radius: 9px;"
                              " padding: 0 7px; font-size: 11px;")
            head.addWidget(tag)
        head.addStretch(1)
        col.addLayout(head)
        text = QLabel(words)
        text.setWordWrap(True)
        col.addWidget(text)
        status = QLabel()
        status.setStyleSheet("font-size: 12px;")
        status.setTextFormat(Qt.RichText)
        col.addWidget(status)
        use = None
        if aid == vad.MODEL_ID:
            use = self._check("vad_silero", "Use it for voice detection", self.ctl.apply_vad)
            col.addWidget(use)
            col.addWidget(self._vad_custom_block())
        body = QLabel(tech)
        body.setWordWrap(True)
        body.setOpenExternalLinks(True)
        body.setStyleSheet("color: gray; font-size: 11px;")
        body.hide()
        toggle = QLabel("<a href='#'>Details</a>")
        toggle.setStyleSheet("font-size: 11px;")
        toggle.linkActivated.connect(lambda _, b=body, t=toggle: (
            b.setVisible(b.isHidden()),
            t.setText(f"<a href='#'>{'Details' if b.isHidden() else 'Hide details'}</a>")))
        col.addWidget(toggle)
        col.addWidget(body)
        outer.addLayout(col, 1)
        btns = QVBoxLayout()
        btns.setSpacing(4)
        dl = QPushButton(line_icon("download", "white"), "Download", objectName="primary")
        dl.clicked.connect(lambda _=False, a=aid: self.ctl.download_addon(a))
        pick = QPushButton("Use this one")          # clean-up models: which one Clean up runs
        pick.clicked.connect(lambda _=False, a=aid: self._use_cleanup(a))
        pick.hide()
        rm = QPushButton("Delete")
        rm.clicked.connect(lambda _=False, a=aid, n=name: self._delete_addon(a, n))
        btns.addWidget(dl)
        btns.addWidget(pick)
        btns.addWidget(rm)
        btns.addStretch(1)
        outer.addLayout(btns)
        self.addon_rows[aid] = {"status": status, "dl": dl, "rm": rm, "use": use, "size": size,
                                "pick": pick, "chip": chip}
        return f

    # Custom VAD model (Daniel, 2026-11-19: "just provide the path to your custom VAD"): `vad_custom_path`,
    # checked by vad.check() before it is saved; Controller.apply_vad falls back to the bundled model
    # on a bad file and says why in `ctl.vad_error`.
    def _vad_custom_block(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(3)
        lay.addWidget(QLabel("<b>Custom VAD model (Silero ONNX)</b>"))
        row = QHBoxLayout()
        path = QLabel()
        path.setStyleSheet("font-size: 12px;")
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pick = QPushButton("Choose file…")
        pick.clicked.connect(self._pick_vad_model)
        clear = QPushButton("Clear")
        clear.clicked.connect(self._clear_vad_model)
        row.addWidget(path, 1)
        row.addWidget(pick)
        row.addWidget(clear)
        lay.addLayout(row)
        active = QLabel()
        active.setWordWrap(True)
        active.setTextFormat(Qt.RichText)
        active.setStyleSheet("font-size: 12px;")
        lay.addWidget(active)
        self.vad_custom = {"path": path, "clear": clear, "active": active}
        self.refresh_vad_model()
        return w

    def refresh_vad_model(self):
        """The path row and the 'Active:' line (bundled vs the custom file's name)."""
        r = getattr(self, "vad_custom", None)
        if not r:
            return
        custom = (self.cfg["vad_custom_path"] or "").strip()
        r["path"].setText(custom or "<span style='color:gray'>None: the bundled model is used</span>")
        r["clear"].setEnabled(bool(custom))
        err = getattr(self.ctl, "vad_error", None)
        if err:
            r["active"].setText(f"<span style='color:#b3261e'>Not used: {err}</span><br>"
                                "Active: bundled Silero VAD")
        elif custom and self.cfg["vad_silero"]:
            r["active"].setText(f"Active: custom model <b>{Path(custom).name}</b>")
        else:
            r["active"].setText("Active: bundled Silero VAD" if self.cfg["vad_silero"] else
                                "Not active: voice detection uses loudness (the switch above is off)")

    def _pick_vad_model(self):
        start = (self.cfg["vad_custom_path"] or "") or str(Path.home())
        f, _ = QFileDialog.getOpenFileName(self, "Custom VAD model (Silero ONNX)", start, "ONNX models (*.onnx)")
        if not f:
            return
        err = vad.check(f)
        if err:                                   # not saved: the old setting stays
            QMessageBox.warning(self, "Custom VAD model", f"This file can't be used as a Silero VAD model, so it was "
                                f"not set. The bundled model stays active.\n\n{err}")
            return
        self.cfg.set("vad_custom_path", f)
        self.ctl.apply_vad()

    def _clear_vad_model(self):
        self.cfg.set("vad_custom_path", "")
        self.ctl.apply_vad()

    def _update_addons(self):
        for aid, r in getattr(self, "addon_rows", {}).items():
            if aid == vad.MODEL_ID:                      # bundled: no download, nothing to delete
                ok = vad.installed() is not None
                r["status"].setText("<span style='color:#2e9e5b'>✓ Included with the app</span>" if ok else
                                    "<span style='color:gray'>Missing from this build</span>")
                r["dl"].hide()
                r["rm"].hide()
                r["use"].setEnabled(ok)
                continue
            is_cleanup = aid in getattr(self, "cleanup_ids", ())
            is_llama = (is_cleanup or aid in getattr(self, "title_ids", ())
                        or aid in getattr(self, "transform_ids", ()))
            have = (cleanup.installed(aid) if is_llama else paragraphs.installed()) is not None
            busy = aid in self.ctl.addon_busy
            if is_cleanup:
                ready = cleanup.ready(self.cfg["tm_cleanup_model"])
                used = ready is not None and ready["id"] == aid
                r["chip"].setVisible(used)
                r["pick"].setVisible(have and not used)
            pct = self.ctl.addon_done.get(aid)
            r["status"].setText((f"<b>Downloading… {int(pct * 100)}%</b>" if pct else "<b>Downloading…</b>") if busy else
                                "<span style='color:#2e9e5b'>✓ Downloaded</span>" if have else
                                "<span style='color:gray'>Not downloaded" +
                                (f" · {r['size']}" if r["size"] else "") + "</span>")
            r["dl"].setVisible(not have)
            r["dl"].setEnabled(not busy)
            r["dl"].setText("Downloading…" if busy else "Download")
            r["rm"].setVisible(have)
        if getattr(self, "cleanup_check", None) is not None:
            self.cleanup_check.setVisible(cleanup.ready(self.cfg["tm_cleanup_model"]) is not None)

    def _use_cleanup(self, aid):
        """Make `aid` the model *Clean up* runs (`tm_cleanup_model`). The old model's llama-server
        is stopped now; the next clean-up starts one with the new model (cleanup.server)."""
        old = (cleanup.ready(self.cfg["tm_cleanup_model"]) or {}).get("id")
        self.cfg.set("tm_cleanup_model", aid)
        if old:
            cleanup.stop(old)
        self.transcribe.sync_cleanup()
        self.update_model()

    def _delete_addon(self, aid, name):
        if QMessageBox.question(self, "Delete utility", f"Delete {name}? You can download it "
                                "again later.") != QMessageBox.Yes:
            return
        if aid in getattr(self, "cleanup_ids", ()):
            cleanup.remove(aid)               # stops its llama-server first
            if self.cfg["tm_cleanup_model"] == aid:
                self.cfg.set("tm_cleanup_model", None)   # back to chosen()'s rule
            self.transcribe.sync_cleanup()
        elif aid in getattr(self, "title_ids", ()):
            cleanup.remove(aid)               # Save goes back to naming by time
        elif aid in getattr(self, "transform_ids", ()):
            cleanup.remove(aid)               # Transform… can browse and edit, not run
        else:
            import shutil
            shutil.rmtree(paragraphs.root(), ignore_errors=True)
        self.update_model()

    def addon_progress(self, aid):
        """A download's percentage on its Utilities row."""
        r = getattr(self, "addon_rows", {}).get(aid)
        pct = self.ctl.addon_done.get(aid)
        if r is not None and pct is not None:
            r["status"].setText(f"<b>Downloading… {int(pct * 100)}%</b>")

    @staticmethod
    def _other_versions(others, lay):
        """Versions this app can't run (another engine or platform), folded behind one link."""
        body = QLabel("<br><br>".join(
            f"<b>{v.name}</b>: {v.recommendation or v.summary}"
            + (f"<br><small>Runs on: {v.runs_on}</small>" if v.runs_on else "")
            + (f" <small><a href='{v.card}'>Model card</a></small>" if v.card else "")
            for v in others))
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        body.setOpenExternalLinks(True)
        body.setStyleSheet("color: gray; font-size: 12px;")
        body.setContentsMargins(10, 4, 10, 4)
        body.hide()
        toggle = QLabel()
        toggle.setTextFormat(Qt.RichText)
        toggle.setStyleSheet("font-size: 12px;")
        toggle.setContentsMargins(10, 10, 10, 2)
        n = len(others)
        label = f"{n} more version{'s' if n > 1 else ''}, not in this app yet"

        def show(open_: bool):
            body.setVisible(open_)
            toggle.setText(f"<a href='#'>{'Hide' if open_ else label}</a>")
        toggle.linkActivated.connect(lambda _: show(body.isHidden()))
        show(False)
        lay.addWidget(toggle)
        lay.addWidget(body)

    @staticmethod
    def _technical(m, col):
        """'Details', collapsed: size and hardware, the base model, the licence, the card, and the
        catalogue's `technical` text (format, runtime, memory) with the repo ids (2026-10-25)."""
        size = f"{m.download_mb} MB download" if m.download_mb else ""
        card_link = f"<a href='{m.card}'>Model card</a>" if m.card else ""
        terms = (f"Free for personal and non-commercial use: <a href='{about.TERMS}'>terms</a>"
                 if m.line != "stock" and not m.credit else "")   # third-party weights: their own licence
        lines = [t for t in (" · ".join(x for x in (size, m.hardware) if x),
                             m.base_label and f"Base model: {m.base_label}", terms, card_link,
                             m.technical, m.base_model and f"Base model id: {m.base_model}",
                             m.repo and f"Files: {m.repo}") if t]
        if not lines:
            return
        body = QLabel("<br>".join(lines) + "<br><i>Speed and accuracy are estimates.</i>")
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        body.setOpenExternalLinks(True)
        body.setTextInteractionFlags(Qt.TextBrowserInteraction)
        body.setStyleSheet("color: gray; font-size: 11px;")
        body.hide()
        toggle = QLabel()
        toggle.setTextFormat(Qt.RichText)
        toggle.setStyleSheet("font-size: 11px;")

        def show(open_: bool):
            body.setVisible(open_)
            toggle.setText(f"<a href='#'>{'Hide details' if open_ else 'Details'}</a>")
        toggle.linkActivated.connect(lambda _: show(body.isHidden()))
        show(False)
        col.addWidget(toggle)
        col.addWidget(body)

    def _addon_name(self, aid: str) -> str:
        if aid == paragraphs.MODEL_ID:
            return "Paragraph model"
        try:
            return cleanup.entry(aid).get("short_name") or cleanup.entry(aid)["name"]
        except RuntimeError:
            return aid

    def _update_bundles(self):
        """Each bundle's row: what is still missing, or that it is all downloaded (B-79)."""
        ctl = self.ctl
        for bid, r in getattr(self, "bundle_rows", {}).items():
            bd = bundles.get(bid)
            if bd is None:
                r["btn"].setEnabled(False)
                continue
            models, addons = bundles.missing(bd)
            running = ([m for m in models if m == ctl.downloading_id
                        or m in [q if isinstance(q, str) else q.model for q in ctl.model_queue]]
                       + [a for a in addons if a in ctl.addon_busy])
            if not models and not addons:
                r["status"].setText(f"<span style='color:{BRAND_GREEN}'>✓ All downloaded</span>")
                r["btn"].hide()
            elif running:
                r["status"].setText(f"Downloading {len(running)} of {len(models) + len(addons)}…")
                r["btn"].show()
                r["btn"].setEnabled(False)
                r["btn"].setText("Downloading…")
            else:
                names = [model_store.get_model(m).name for m in models] + [self._addon_name(a) for a in addons]
                mb = bundles.size_mb(bd)
                r["status"].setText(f"To download: {', '.join(names)}" + (f" (about {mb:,} MB)" if mb else ""))
                r["btn"].show()
                r["btn"].setEnabled(True)
                r["btn"].setText("Download")

    def _help_choose(self):
        from .choose import ChooseDialog
        ChooseDialog(self, self.ctl).exec()
        self.update_model()

    def _download_model(self, mid):
        m = model_store.get_model(mid)
        if m and m.available:
            self.ctl.download_model(mid)
            self.update_model()

    def _delete_model(self, mid):
        m = model_store.get_model(mid)
        if mid == model_store.current_id():
            self.banner("That's the model in use. Use another one first.")
            return
        if QMessageBox.question(self, "Delete model", f"Delete {m.name} "
                                f"({model_store.disk_usage(mid) >> 20} MB)? You can download it "
                                "again later.") == QMessageBox.Yes:
            if not self.ctl.remove_model(mid):
                self.banner(f"Couldn't delete all of {m.name} in {model_store.model_dir(mid)}. Close "
                            "anything using it and try again, or delete the folder yourself.")

    def _change_store(self):
        start = str(model_store.ROOT if model_store.ROOT.exists() else Path.home())
        path = QFileDialog.getExistingDirectory(self, "Folder for the model weights", start)
        if path:
            self._set_store(path)

    def _set_store(self, path: str):
        new = Path(path).expanduser() if path else MODELS_DIR
        if new.resolve() == model_store.ROOT.resolve():
            return
        if self.ctl.state != "idle" or self.ctl.downloading:
            self.banner("Wait until dictation or the download has finished, then change the folder.")
            return
        on_disk = model_store.installed_ids()
        move = False
        if on_disk:
            names = ", ".join(model_store.get_model(m).name for m in on_disk)
            ans = QMessageBox.question(
                self, "Model folder", f"Move the downloaded models ({names}) to {new}?\n\n"
                "Yes moves them. No leaves them where they are; the app then looks only in the "
                "new folder, so they would need downloading again.",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if ans == QMessageBox.Cancel:
                return
            move = ans == QMessageBox.Yes
        self.ctl.set_models_dir(path, move)
        self.update_model()

    def _open_store(self):
        try:
            model_store.ROOT.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.banner(f"Couldn't open {model_store.ROOT}: {e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(model_store.ROOT)))

    def update_model(self):
        if not hasattr(self, "model_label"):
            return
        if not self._shown(self.pages.get("model")):
            self._models_dirty = True           # rebuilt when the Models tab is opened
            return
        self._models_dirty = False
        cur, ctl = model_store.active(), self.ctl
        sel = model_store.current()
        lines = model_store.listed_lines()
        shape = [(v.id, v.available, v.supported) for ln in lines for v in ln.variants]
        he_shape = [(m.id, m.available) for m in model_store.language_models()]
        shape.append(tuple(he_shape))
        if getattr(self, "_model_shape", None) != shape:          # catalogue changed: rebuild
            tabs = self.family_tabs
            shown = tabs.tabBar().tabData(tabs.currentIndex()) if tabs.count() else sel.line
            while tabs.count():
                w = tabs.widget(0)
                tabs.removeTab(0)
                w.deleteLater()
            self.model_rows = {}
            for ln in lines:
                name = f"model-{ln.variants[0].id}" if ln.variants else ""
                ic = icon(name if name and (ICONS / f"{name}.svg").exists() else "hebrish")
                i = tabs.addTab(self._family_page(ln), ic, ln.name)
                tabs.tabBar().setTabData(i, ln.id)
                if ln.id == shown:
                    tabs.setCurrentIndex(i)
            self._hebrew_section()
            self._model_shape = shape
        self._update_addons()
        self._update_bundles()
        cat = [m for m in model_store.models() if m.available and m.id in self.model_rows]   # rows: listed_lines()
        busy = bool(ctl.downloading or ctl.downloading_id)
        rec = model_store.get_model(model_store.recommended_id())
        self.models_intro.setText(
            "Pick a family, then a version. " + (f"<b>{rec.name}</b> is the recommended one. " if rec else "")
            + "A model downloads once and then works offline. This app lists the models made for a "
            "computer; the full list, including early experimental builds and small models for other "
            "hardware, is on <a href='https://hebrish.app/models'>hebrish.app/models</a>, where you can "
            "download them (GGUF, ONNX) for other apps.")
        for m in cat:
            r, inst = self.model_rows[m.id], model_store.active(m.id)
            if m.language:                          # the Hebrew section: in use = the one Hebrew takes go to
                he = model_store.language_model(m.language)
                in_use = he is not None and m.id == he.id
            else:
                in_use = m.id == sel.id
            # The row in use is tinted and outlined in brand green, so it reads as "this one" rather
            # than as a row with its buttons missing (Daniel, 2026-10-21: the in-use row looked greyed
            # out next to rows that had Use / Delete buttons).
            active = in_use and inst is not None
            r["chip"].setText("✓ In use")
            r["chip"].setVisible(active)
            r["frame"].setStyleSheet(
                (f"#modelRow {{ border: 2px solid {BRAND_GREEN}; border-radius: 10px;"
                 " background: rgba(15, 107, 92, 0.08); }" if active else
                 "#modelRow { border: none; border-bottom: 1px solid palette(midlight); }")
                + " #modelRow QLabel { border: none; background: transparent; }")
            r["use"].setObjectName("primary" if r["rec"] else "")
            r["use"].style().unpolish(r["use"])
            r["use"].style().polish(r["use"])
            here = ctl.downloading_id == m.id
            if here:
                text = f"<b>Downloading…</b> {self._download_text}"
            elif inst:
                text = (f"<span style='color:#2e9e5b'>✓ Downloaded</span> · {inst[1].label} · "
                        f"{model_store.disk_usage(m.id) >> 20} MB")
            elif m.id in model_store.UNPUBLISHED:     # manifest 404: listed ahead of its first release
                text = "<span style='color:gray'>Coming soon: not published yet. Download checks again.</span>"
            else:
                text = f"<span style='color:gray'>Not downloaded · about {m.download_mb or 660} MB</span>"
            r["status"].setText(text)
            r["pbar"].setVisible(here and ctl.downloading is not None)
            r["dl"].setVisible(inst is None)
            r["dl"].setEnabled(not busy)
            r["dl"].setText("Downloading…" if here else "Download")
            r["dl"].setToolTip("One download at a time: wait for the one running to finish"
                               if busy and not here else "")
            if m.language and inst:
                loaded = ctl.he_engine.loaded_dir == inst[0]
                text += (" · <span style='color:#2e9e5b'>loaded</span>" if loaded else
                         " · loads when Input language isn't English" if self.cfg["input_language"] == "en" else
                         " · loading…")
                r["status"].setText(text)
            r["use"].setText("Use for Hebrew" if m.language else "Use this one")
            r["use"].setVisible(inst is not None and not in_use)
            r["use"].setEnabled(ctl.state == "idle")
            r["use"].setToolTip("" if ctl.state == "idle" else
                                "Available when dictation and model loading have finished")
            r["rm"].setVisible(inst is not None and (not in_use or bool(m.language)))
            r["rm"].setEnabled(not here)

        if cur is None:
            text = (f"<b>{sel.name} isn't downloaded yet.</b> Download it above, or download "
                    "another model and click Use this one.")
        else:
            text = f"In use: <b>{sel.name}</b> {cur[1].label}"
            if ctl.engine.loaded_dir != cur[0]:
                text += " <i>(loading…)</i>"
        if ctl.update_available():
            text += f"<br>New version available: <b style='color:{colours()['accent']}'>{ctl.latest.label}</b>"
        ups = ctl.updates
        if ups:
            names = [m.full_label for m in ups.models] + [self._addon_name(a) for a in ups.addons]
            text += f"<br>Updates for your downloaded models: <b>{', '.join(names)}</b>"
        last = load_json(STATE_PATH).get("last_check")
        if last:
            text += f"<br><small>Last checked {time.strftime('%Y-%m-%d %H:%M', time.localtime(last))}</small>"
        self.model_label.setText(text)
        self.btn_update.setVisible(not busy and ctl.update_available() and not (ups and len(ups) > 1))
        self.btn_update_all.setVisible(bool(ups) and len(ups) > 1)
        if ups:
            self.btn_update_all.setText(f"Update all ({len(ups)})")
        self.btn_update.setText(f"Update to {ctl.latest.version}" if ctl.latest else "Update")
        self.btn_cancel.setVisible(ctl.downloading is not None)
        self.btn_check.setEnabled(not busy)

        custom = model_store.ROOT.resolve() != MODELS_DIR.resolve()
        self.store_label.setText(
            f"<b>{model_store.ROOT}</b><br><small>"
            + ("A folder you chose. " if custom else "The default folder. ")
            + "Each model is a subfolder named by its id (Jachnun's is codeswitch), with the "
            "version in use inside it.</small>")
        self.btn_store_default.setVisible(custom)

    def _hebrew_section(self):
        """The Models tab's Hebrew card (2026-11-16): the language models, each with Download and
        Delete (no Use: the input language decides), and the credit the CC BY 4.0 licence requires."""
        lay = self.hebrew_lay
        while lay.count() > 1:                       # keep the card's title
            item = lay.takeAt(1)
            if item.widget():
                item.widget().deleteLater()
        ms = [m for m in model_store.language_models() if m.available]
        self.hebrew_box.setVisible(bool(ms))
        if not ms:
            return
        lay.addWidget(muted("Hebrew only, for dictating in Hebrew letters. It isn't your main model: "
                            "Hebrish uses it when your keyboard is set to Hebrew, or when the עב switch under "
                            "the record button is on. English stays on your main model. With more than one "
                            "downloaded, click Use for Hebrew on the one you want."))
        for m in ms:
            self.model_rows[m.id] = self._model_row(m, lay)
            credit = credit_html(m)
            if credit:
                c = QLabel(credit)
                c.setWordWrap(True)
                c.setTextFormat(Qt.RichText)
                c.setOpenExternalLinks(True)
                c.setStyleSheet("font-size: 11px; color: gray;")
                lay.addWidget(c)

    def progress(self, frac: float, text: str):
        self._download_text = text
        r = self.model_rows.get(self.ctl.downloading_id or "")
        if r is None:
            return
        if frac < 0:
            r["pbar"].hide()
            return
        r["pbar"].show()
        r["pbar"].set_fraction(frac)
        r["status"].setText(f"<b>Downloading…</b> {text}")

    # -- settings ------------------------------------------------------------------
    def _settings_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 14)

        box, b = card("Voice Typing")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.hk_labels, self.hk_btns = {}, {}
        for slot, label in (("hotkey", "Toggle key"), ("ptt_hotkey", "Push-to-talk key")):
            form.addRow(label, self._hotkey_row(slot))
            if slot == "hotkey":
                form.addRow("", self._check("hold_to_talk", "Holding it is push-to-talk too",
                                            self.update_state))
        form.addRow("", self._check("double_tap_retake", "Double-tap it while recording to start "
                                                         "again (Retake)", self.update_state))
        form.addRow("", muted("Tap the toggle key to start, tap again to stop. Hold the "
                              "push-to-talk key while you talk. Any key on any keyboard or foot "
                              "pedal: pick ones nothing else uses (F13–F24 are ideal). With "
                              "double-tap on, a single tap stops ~0.3 s later, while it waits "
                              "for a second tap."))
        esc = self._check("escape_discards", "Esc discards the take while recording", self.update_state)
        esc.setToolTip("Esc also reaches the app you're in.")
        form.addRow("", esc)
        self.chord_entry = chord = QLineEdit(self.cfg["paste_chord"])
        chord.setToolTip("ctrl+v for most apps; ctrl+shift+v for terminals")
        chord.textChanged.connect(lambda t: self._on_chord(chord, t))
        form.addRow("Paste shortcut", chord)
        self.lang_combo = QComboBox()
        for val, label in (("auto", "Follow the keyboard layout"), ("en", "English"), ("he", "Hebrew")):
            self.lang_combo.addItem(label, val)
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(self.cfg["input_language"])))
        self.lang_combo.setToolTip("Which model writes a take. Hebrew needs the Hebrew model (Models tab); "
                                   "the same switch is under the record button on the Voice Typing tab.")
        self.lang_combo.currentIndexChanged.connect(lambda _i: self.ctl.set_input_language(self.lang_combo.currentData()))
        form.addRow("Input language", self.lang_combo)
        b.addLayout(form)
        b.addWidget(muted("Output (at the cursor, clipboard, this window: any combination) and the "
                          "microphone are on the Voice Typing tab."))
        b.addWidget(self._check("trailing_space", "Add a space after each transcript"))
        nf = self._check("detect_no_field", "Experimental: when a take finds no text field, offer "
                                            "Paste in the overlay", self._on_detect_no_field)
        nf.setToolTip("After each pasted take, Hebrish asks the desktop's accessibility interface "
                      "whether a text field had focus. Turning this on switches that interface on "
                      "for every app. Some apps report no field when there is one. The Paste last "
                      "transcription key (Action keys) works either way.")
        b.addWidget(nf)
        caps = self._check("all_caps", "Type in ALL CAPS (from the next take)")
        caps.setToolTip("Just for fun: everything you say is pasted in capitals. History and the "
                        "Transcription tab keep the normal case.")
        b.addWidget(caps)
        nostop = self._check("no_final_stop", "No full stop at the end of a take (from the next take)")
        nostop.setToolTip("For searches, inventory lookups and titles: the model's final full stop is "
                          "left off. Question and exclamation marks stay, and so do full stops inside "
                          "the take. Also in the tray, under Output.")
        b.addWidget(nostop)
        phantom = self._check("phantom_filter", "Remove invented phrases (from the next take)")
        phantom.setToolTip("The models sometimes write a short sentence nobody said when a piece holds only "
                           "noise or a breath: \"My mother's mother\", \"My name is Mr. Harvard\", "
                           "\"I'm sorry.\" opening a take. On: those are removed. Off: you see the model's own text.")
        b.addWidget(phantom)
        each = self._check("clear_each_take", "Empty the Voice Typing text box for each take")
        each.setToolTip("Otherwise takes collect, a blank line between them. Every take is in History either way.")
        b.addWidget(each)
        b.addWidget(self._check("keep_history", "Keep a history of every transcript (History tab)", self._on_history_setting))
        b.addWidget(muted("Ticked (keep each take's audio for improving Hebrish), its storage "
                          "and capacity: the Ticked tab."))
        lay.addWidget(box)

        self.mics_card = MicsCard(self.cfg, self.mics_changed)
        lay.addWidget(self.mics_card)

        box, b = card("Action keys")
        b.addWidget(muted("Optional keys for a macropad or foot pedals, one per action. Each acts "
                          "when pressed, alongside the toggle and push-to-talk keys. Start also "
                          "resumes a paused take."))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        for a, label in ACTIONS:
            form.addRow(label, self._hotkey_row(f"key_{a}"))
        send = QLineEdit(self.cfg["send_chord"])
        send.setToolTip("enter for most chat boxes; ctrl+enter or shift+enter where Enter "
                        "starts a new line")
        send.textChanged.connect(lambda t: self._on_chord(send, t, "send_chord"))
        form.addRow("Send key", send)
        guard = self._combo("enter_guard", [
            ("late", "Keep the late words for Paste"),
            ("hold", "Hold the send key until they're in"),
            ("off", "Paste them anyway")])
        guard.setToolTip("Keep: words still to come are not pasted into the next message. They go on "
                         "the clipboard, and the overlay offers Paste.\nHold: the send key waits "
                         "(up to 4 seconds) for the last words, then goes through, so the message is sent "
                         "whole. With The send key stops recording on, this also covers Enter pressed "
                         "while still recording. The keyboard is taken over while words are pending; "
                         "everything else you type passes straight through.")
        form.addRow("Send pressed early", guard)
        stops = self._check("enter_stops", "The send key stops recording")
        stops.setToolTip("While Voice Typing with Insert as you go, pressing the send key after text "
                         "was typed stops the recording, so the mic isn't left on after you send. Words "
                         "still coming follow the setting above. Off by default: in an editor, Enter "
                         "while dictating is a new line.")
        form.addRow("", stops)
        form.addRow("", self._auto_enter_row())
        b.addLayout(form)
        b.addWidget(muted("Stop and send stops recording, waits for the last words to be "
                          "inserted, then presses the send key, so nothing is cut off when you "
                          "submit (a chat box, Claude Code, a terminal). Paste output only. If you "
                          "press the send key yourself before the last words are in, Send pressed "
                          "early decides what happens to them. Press Enter after silence presses "
                          "the send key for you when you stop talking (off by default)."))
        lay.addWidget(box)

        box, b = card("Speed")
        b.addWidget(muted("Inserting as you go (on by default, Normal: every ~6 seconds) decodes the take "
                          "while you are still talking, at a pause, so text appears as you speak "
                          "and only the last few seconds are left when you stop. When you stop "
                          "to think for a second, what you said so far goes in straight away. "
                          "Text already inserted stays if you then Discard or Retake. Off: "
                          "everything is inserted at once when you stop.<br><br>With "
                          "<b>Shakshuka</b>, the streaming model, any setting other than Off "
                          "inserts text while you speak, in the pieces chosen below, and the "
                          "interval doesn't apply."))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.addRow("Insert as you go", self._live_row())
        form.addRow("Shakshuka pastes", self._combo("stream_release", STREAM))
        draft = self._check("live_draft", "Live draft in the overlay (experimental)")
        draft.setToolTip("While you speak, the overlay shows the words since the last pause, heard "
                         "again every half second, so an earlier word can change once the next ones "
                         "make it clear. What is pasted doesn't change: each piece still goes in at a "
                         "pause. Uses more CPU while recording. Not with Shakshuka.")
        form.addRow("", draft)
        th = QSpinBox(minimum=0, maximum=os.cpu_count() or 16, value=self.cfg["num_threads"])
        th.setSpecialValueText(f"Auto ({threads({'num_threads': 0})})")
        reload = QTimer(self, singleShot=True, interval=900, timeout=self.ctl.load_model)   # once, after the last click
        th.valueChanged.connect(lambda v: (self.cfg.set("num_threads", v), reload.start()))
        form.addRow("CPU threads", th)
        b.addLayout(form)
        lay.addWidget(box)

        box, b = card("Sounds")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.addRow("Feedback", self._combo("feedback", FEEDBACK, lambda: (
            voice.setEnabled(self.cfg["feedback"] == "voice"),
            style.setEnabled(self.cfg["feedback"] == "beeps"), self.ctl.cue("recording"))))
        style = self._combo("beep_style", audio.BEEP_STYLE_NAMES, lambda: self.ctl.cue("recording"))
        style.setEnabled(self.cfg["feedback"] == "beeps")
        style.setToolTip("Soft is lower and gentler, for the evening or a shared room; Loud is the beep up to 1.007")
        form.addRow("Beep", style)
        voice = self._combo("voice", audio.VOICES, lambda: self.ctl.cue("recording"))
        voice.setEnabled(self.cfg["feedback"] == "voice")
        voice.setToolTip("Herman, Corn and Hilbert are the voices of the My Weird Prompts podcast")
        form.addRow("Voice", voice)
        row = QHBoxLayout()
        vol = QSlider(Qt.Horizontal, minimum=0, maximum=100, value=self.cfg["beep_volume"])
        vol_lbl = QLabel(f"{self.cfg['beep_volume']} %")
        vol_lbl.setMinimumWidth(44)
        vol.valueChanged.connect(lambda v: vol_lbl.setText(f"{v} %"))
        vol.sliderReleased.connect(lambda: (self.cfg.set("beep_volume", vol.value()),
                                            self.ctl.cue("recording")))
        row.addWidget(vol, 1)
        row.addWidget(vol_lbl)
        form.addRow("Volume", row)
        b.addLayout(form)
        b.addWidget(muted("Voice says “Recording”, “Paused”, “Resumed”, “Transcribing”, "
                          "“Discarded”, and “Copied” when Output is the clipboard, in Herman's, "
                          "Corn's or Hilbert's voice. Nothing is said when the text arrives: you "
                          "can see it. The microphone ignores the prompt while it plays, so it "
                          "never ends up in your text."))
        row = QHBoxLayout()
        row.addWidget(self._check("quiet_hours", "Quiet hours:"))
        row.addWidget(self._combo("quiet_sound", QUIET_SOUND))
        row.addWidget(QLabel("between"))
        for key in ("quiet_from", "quiet_to"):
            te = QTimeEdit(QTime.fromString(self.cfg[key], "HH:mm"), displayFormat="HH:mm")
            te.timeChanged.connect(lambda t, k=key: self.cfg.set(k, t.toString("HH:mm")))
            if key == "quiet_to":
                row.addWidget(QLabel("and"))
            row.addWidget(te)
        row.addStretch(1)
        b.addLayout(row)
        lay.addWidget(box)

        box, b = card("Floating overlay")
        b.addWidget(muted("A small bar over every app, like the Android floating mic: the timer, "
                          "a level meter, Pause, Retake and Discard. Drag it anywhere. It never "
                          "takes the keyboard focus, so the text still goes where your cursor is."))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        ov = self._combo("overlay", OVERLAY, self.ctl.overlay_changed)
        form.addRow("Show", ov)
        op = QSpinBox(minimum=25, maximum=100, suffix=" %", value=self.cfg["overlay_opacity"])
        op.valueChanged.connect(lambda v: (self.cfg.set("overlay_opacity", v), self.ctl.overlay_changed()))
        form.addRow("Idle opacity", op)
        b.addLayout(form)
        reset = QPushButton("Reset position")
        reset.clicked.connect(lambda: (self.cfg.set("overlay_pos", None), self.ctl.overlay_changed()))
        b.addWidget(reset, 0, Qt.AlignLeft)
        if not self.ctl.overlay.available:
            ov.setEnabled(False)
            op.setEnabled(False)
            reset.setEnabled(False)
            b.addWidget(muted(self.ctl.overlay.reason))
        lay.addWidget(box)

        box, b = card("Model updates")
        form = QFormLayout()
        spin = QSpinBox(minimum=0, maximum=24 * 7, suffix=" h", value=self.cfg["update_check_hours"])
        spin.setSpecialValueText("Never")
        spin.valueChanged.connect(lambda v: self.cfg.set("update_check_hours", v))
        form.addRow("Check every", spin)
        b.addLayout(form)
        b.addWidget(self._check("auto_update", "Install new model versions automatically"))
        b.addWidget(muted("A new version replaces the old one: the old version is deleted once the "
                          "new one has downloaded and checked out, so each model is on disk once."))
        lay.addWidget(box)

        box, b = card("App updates")
        b.addWidget(self._check("app_update_check", "Check for a new version of Hebrish (at start, then daily)"))
        b.addWidget(muted({
            "apt": "Installed from the Hebrish repository: an update installs from here (it asks "
                   "for your password) or with Software Updater, like any other package.",
            "deb-manual": "Installed from a .deb without the Hebrish repository: you'll get a link "
                          "to the new .deb. Installing it adds the repository, so updates after "
                          "that install from here.",
            "windows": "The portable Windows build: you'll get a link to the new zip.",
            "velopack": "The Windows installer: a new version downloads by itself and is "
                        "installed the next time Hebrish starts.",
            "msix": "Installed from the Microsoft Store: the Store keeps Hebrish up to date.",
            "appimage": "The AppImage: you'll get a link to the new one.",
            "source": "Running from source: you'll be told when there's a new version.",
        }.get(self.ctl.app_method, "")))   # .get: a missing method crashed the Store build at start (1.055)
        row = QHBoxLayout()
        check = QPushButton("Check now")
        check.clicked.connect(lambda: (self.app_status_label.setText("Checking…"),
                                       self.ctl.check_app_update(manual=True)))
        self.btn_restart = QPushButton(f"Restart {APP_NAME}", objectName="primary")
        self.btn_restart.clicked.connect(self.ctl.restart)
        self.btn_restart.hide()
        row.addWidget(check)
        row.addWidget(self.btn_restart)
        row.addStretch(1)
        b.addLayout(row)
        self.app_status_label = muted()
        b.addWidget(self.app_status_label)
        lay.addWidget(box)

        box, b = card("Your data")
        b.addWidget(muted("Everything Hebrish keeps about you is in these places on this computer. "
                          "Nothing leaves it."))
        form = QFormLayout()
        # The Hebrish folder (2026-10-31): saved transcripts and kept recordings go in it, unless one
        # of them is set on its own. Settings, history and models stay in the XDG config/data dirs.
        self.files_root = QComboBox()
        self.files_root.setToolTip("Where your own files go: transcripts/ and recordings/ inside it. "
                                   "Settings, history and models stay in the app's data folders.")
        self.files_root.activated.connect(self._on_files_root)
        form.addRow(QLabel("Hebrish folder"), self.files_root)
        self.data_labels = {}
        for key, title in (("transcripts", "Saved transcripts"), ("recordings", "Saved recordings"),
                           ("history", "History"), ("dictionary", "Dictionary"), ("config", "Settings"),
                           ("models", "Models")):
            lbl = muted()
            lbl.setTextFormat(Qt.PlainText)      # "<year>" is not a tag
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.data_labels[key] = lbl
            form.addRow(QLabel(title), lbl)
        b.addLayout(form)
        row = QHBoxLayout()
        change = QPushButton(line_icon("folder"), "Transcripts folder…")
        change.clicked.connect(self._change_transcripts)
        rec = QPushButton(line_icon("folder"), "Recordings folder…")
        rec.clicked.connect(self._change_recordings)
        self.btn_transcripts_default = QPushButton("Use the Hebrish folder")
        self.btn_transcripts_default.setToolTip("Put transcripts and recordings back inside the Hebrish folder")
        self.btn_transcripts_default.clicked.connect(self._folders_default)
        opener = QPushButton("Open Hebrish folder")
        opener.clicked.connect(lambda: self._open_folder(config.files_root(self.cfg)))
        data = QPushButton("Open data folder")
        data.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA_DIR))))
        for w in (change, rec, self.btn_transcripts_default, opener, data):
            row.addWidget(w)
        row.addStretch(1)
        b.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Back up as"))
        self.backup_format = QComboBox()
        self.backup_format.addItems(list(backup.FORMATS))
        self.backup_format.setCurrentText(self.cfg["backup_format"] if self.cfg["backup_format"] in backup.FORMATS else "tar.gz")
        self.backup_format.currentTextChanged.connect(lambda f: self.cfg.set("backup_format", f))
        row.addWidget(self.backup_format)
        self.btn_backup = QPushButton(line_icon("export"), "Back up…")
        self.btn_backup.setToolTip("One archive of your history (database and JSON Lines), saved transcripts, "
                                   "dictionary and settings, with a manifest. Models and recordings are left out.")
        self.btn_backup.clicked.connect(self.back_up)
        row.addWidget(self.btn_backup)
        row.addStretch(1)
        b.addLayout(row)
        self.backup_status = muted()
        self.backup_status.setTextFormat(Qt.PlainText)
        self.backup_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        b.addWidget(self.backup_status)
        self._backup_sig = _BackupDone(self)
        self._backup_sig.done.connect(self._backed_up)
        self._sync_transcripts()
        lay.addWidget(box)

        box, b = card("Local API")
        b.addWidget(self._local_api_row())
        ctl = self._check("local_api_control", "Let agents read history and control the app",
                          then=lambda: self.ctl.api and not self.cfg["local_api_control"]
                          and self.ctl.api.close_streams("control is off"))
        ctl.setToolTip("Adds history (read, correct, delete), the dictionary, updates, models, microphones, "
                       "dictation, Transcription Mode and change events to the local API. No password: "
                       "anything running on this computer can use it.")
        b.addWidget(ctl)
        b.addWidget(self._web_origins_row())
        skills = QHBoxLayout()
        self.agent_skills_label = muted("Skills teach coding agents to update Hebrish, read history "
                                        "and add dictionary rules.")
        self.agent_skills_label.setWordWrap(True)
        skills.addWidget(self.agent_skills_label, 1)
        inst = QPushButton("Install agent skills")
        inst.clicked.connect(self._install_agent_skills)
        skills.addWidget(inst)
        b.addLayout(skills)
        self.api_status_label = muted()
        self.api_status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.api_status_label.setOpenExternalLinks(True)
        b.addWidget(self.api_status_label)
        self._sync_api_status()
        lay.addWidget(box)

        box, b = card("System")
        self.chk_autostart = QCheckBox("Start at login, in the tray", checked=autostart.enabled())
        self.chk_autostart.toggled.connect(self.ctl.set_autostart)
        b.addWidget(self.chk_autostart)
        path = muted(f"Config file: {CONFIG_PATH}<br>App version {__version__}")
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        b.addWidget(path)
        lay.addWidget(box)
        lay.addStretch(1)
        return page

    # -- transcripts folder (B-74) -------------------------------------------------------
    def _sync_transcripts(self):
        """Settings → Your data (B-76): where each kind of data lives, with sizes."""
        base = config.transcripts_folder(self.cfg)
        self._fill_files_root()
        hist = self.ctl.history
        if hist is not None:
            n = hist.count()
            h = f"{hist.path}  ({human_size(hist.size_bytes())}, {n} dictation{'s' if n != 1 else ''}, SQLite)"
        else:
            h = f"{DATA_DIR / 'history.db'}  (history is off)"
        self.data_labels["history"].setText(h)
        self.data_labels["transcripts"].setText(f"{base}/<year>/<month>/<day>/<time>.md  (Save writes here)")
        self.data_labels["recordings"].setText(f"{config.recordings_folder(self.cfg)}  (with Save audio on)")
        self.data_labels["dictionary"].setText(str(dictionary.PATH))
        self.data_labels["config"].setText(str(CONFIG_PATH))
        self.data_labels["models"].setText(str(model_store.ROOT))
        self.btn_transcripts_default.setEnabled(bool(self.cfg["transcripts_dir"] or self.cfg["tm_audio_dir"]))
        if hasattr(self, "transcribe"):
            self.transcribe.sync_saved_to()

    def _fill_files_root(self):
        """Choices: <Documents>/Hebrish (default), ~/hebrish, the current custom folder, Other…"""
        cur = self.cfg["files_dir"]
        home = str(Path.home() / "hebrish")
        items = [(f"{config.default_files_root()}  (default)", ""), (home, home)]
        if cur and Path(cur).expanduser() not in (Path(home), config.default_files_root()):
            items.append((cur, cur))
        items.append(("Other…", None))
        self.files_root.blockSignals(True)
        self.files_root.clear()
        for label, val in items:
            self.files_root.addItem(label, val)
        sel = 0 if not cur or Path(cur).expanduser() == config.default_files_root() else \
            next(i for i, (_, v) in enumerate(items) if v is not None and v and Path(v) == Path(cur).expanduser())
        self.files_root.setCurrentIndex(sel)
        self.files_root.blockSignals(False)

    def _on_files_root(self, i):
        val = self.files_root.itemData(i)
        if val is None:
            start = config.files_root(self.cfg)
            val = QFileDialog.getExistingDirectory(self, "Hebrish folder", str(start if start.exists() else Path.home()))
            if not val:
                self._fill_files_root()
                return
        self.cfg.set("files_dir", val)
        self._sync_transcripts()

    def _folders_default(self):
        self.cfg.set("transcripts_dir", "")
        self.cfg.set("tm_audio_dir", "")
        self._sync_transcripts()

    def _change_recordings(self):
        base = config.recordings_folder(self.cfg)
        path = QFileDialog.getExistingDirectory(self, "Folder for saved recordings",
                                                str(base if base.exists() else Path.home()))
        if path:
            self.cfg.set("tm_audio_dir", path)
            self._sync_transcripts()

    def back_up(self):
        """B-76: pick where, then write the archive on a worker thread."""
        fmt = self.backup_format.currentText()
        hist_db = self.ctl.history.path if self.ctl.history is not None else DATA_DIR / "history.db"
        name = backup.file_name(fmt, backup.count(hist_db))
        start = Path(self.cfg["backup_dir"]) if self.cfg["backup_dir"] else config.documents_dir()
        filt = "Gzipped tar (*.tar.gz)" if fmt == "tar.gz" else "Zip (*.zip)"
        path, _ = QFileDialog.getSaveFileName(self, "Back up Hebrish data", str(start / name), filt)
        if not path:
            return
        if not path.endswith("." + fmt):
            path += "." + fmt
        self.cfg.set("backup_dir", str(Path(path).parent))
        self.btn_backup.setEnabled(False)
        self.backup_status.setText("Backing up…")
        tdir = config.transcripts_folder(self.cfg)

        def go():
            try:
                m = backup.make(Path(path), history_db=hist_db, transcripts_dir=tdir,
                                dictionary=dictionary.PATH, config=CONFIG_PATH, app_version=__version__)
                self._backup_sig.done.emit(m, None, path)
            except Exception as e:
                self._backup_sig.done.emit(None, e, path)
        threading.Thread(target=go, daemon=True, name="backup").start()

    def _backed_up(self, m, err, path):
        self.btn_backup.setEnabled(True)
        if err:
            self.backup_status.setText("")
            self.banner(f"Couldn't back up to {path}: {err}")
            return
        h, t = m["history"] or {}, m["transcripts"] or {}
        self.backup_status.setText(
            f"Backed up {h.get('dictations', 0)} dictations and {t.get('files', 0)} saved transcripts "
            f"to {path} ({human_size(m['bytes'])}).")
        self.status(f"Backed up to {path}")

    def _change_transcripts(self):
        base = config.transcripts_folder(self.cfg)
        start = str(base if base.exists() else Path.home())
        path = QFileDialog.getExistingDirectory(self, "Folder for saved transcripts", start)
        if path:
            self._set_transcripts(path)

    def _set_transcripts(self, path: str):
        self.cfg.set("transcripts_dir", path)
        self._sync_transcripts()

    def _open_transcripts(self):
        self._open_folder(config.transcripts_folder(self.cfg))

    def _open_folder(self, base: Path):
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.banner(f"Couldn't open {base}: {e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(base)))

    def _local_api_row(self):
        """B-73, hebrish.local_api: a switch and the port."""
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        on = self._check("local_api", "Serve transcription to apps on this computer", self._on_local_api)
        on.setToolTip("An OpenAI-compatible endpoint on 127.0.0.1 for scripts and coding agents. "
                      "No password: anything running on this computer can use it, nothing else can.")
        port = QSpinBox(minimum=1024, maximum=65535, value=int(self.cfg["local_api_port"]))
        port.setPrefix("Port ")
        port.editingFinished.connect(lambda: port.value() != self.cfg["local_api_port"] and (
            self.cfg.set("local_api_port", port.value()), self._on_local_api()))
        row.addWidget(on)
        row.addStretch(1)
        row.addWidget(port)
        return w

    def _web_origins_row(self):
        """B-109, local_api_web_origins: web pages that may check /health and start or stop dictation."""
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Web pages allowed"))
        self.web_origins = edit = QLineEdit(" ".join(self.cfg["local_api_web_origins"]))
        edit.setPlaceholderText("none (e.g. https://label.example.com)")
        edit.setToolTip("Exact origins, separated by spaces or commas. Such a page may only check the app "
                        "and start or stop dictation (with the control switch on); never history, the "
                        "dictionary or settings. Leave empty to refuse every web page.")

        def save():
            origins = parse_web_origins(edit.text())
            edit.setText(" ".join(origins))
            if origins != self.cfg["local_api_web_origins"]:
                self.cfg.set("local_api_web_origins", origins)
        edit.editingFinished.connect(save)
        row.addWidget(edit, 1)
        return w

    def _install_agent_skills(self):
        try:
            self.agent_skills_label.setText(agent_skills.report(agent_skills.install()))
        except OSError as e:
            self.banner(f"Couldn't install the agent skills: {e}")

    def _on_local_api(self):
        err = self.ctl.apply_local_api()
        self._sync_api_status(err)

    def _sync_api_status(self, err: str | None = None):
        api, err = self.ctl.api, err or self.ctl.api_error
        if err:
            text = err
        elif api and api.running:
            text = (f"Listening on {api.url}. Send audio to <code>POST {api.url}/v1/audio/transcriptions</code> "
                    f"(OpenAI-compatible); check it with <code>GET {api.url}/health</code>. "
                    "It answers with the model loaded here.")
        else:
            text = "Off. Scripts and coding agents can send audio files here to be transcribed on this computer."
        self.api_status_label.setText(text)

    def _check(self, key, label, then=None):
        c = QCheckBox(label, checked=self.cfg[key])
        c.toggled.connect(lambda v: (self.cfg.set(key, v), then and then()))
        return c

    def _combo(self, key, options, then=None):
        c = QComboBox()
        for val, label in options:
            c.addItem(label, val)
        c.setCurrentIndex(max(0, c.findData(self.cfg[key])))

        def changed(_i):
            self.cfg.set(key, c.currentData())
            self.update_state()
            if then:
                then()
        c.currentIndexChanged.connect(changed)
        return c

    def _auto_enter_row(self):
        """Press Enter after silence (R-2026-10-31-1, hebrish.auto_enter): a switch and its delay."""
        from .. import auto_enter
        row = QHBoxLayout()
        on = self._check("auto_enter", "Press Enter after silence", self.update_state)
        tip = ("While Voice Typing, once text has been typed and you've been quiet this long, "
               "Hebrish presses the send key once, for chat boxes such as Claude. Once per pause, "
               "never while paused or stopped. Needs Insert as you go (Speed). Off by default: in "
               "other apps an unexpected Enter can send or run something.")
        on.setToolTip(tip)
        spin = QSpinBox(minimum=auto_enter.MIN_S, maximum=auto_enter.MAX_S, suffix=" s",
                        value=self.cfg["auto_enter_s"] or auto_enter.DEFAULT_S)
        spin.setToolTip(tip)
        spin.setEnabled(self.cfg["auto_enter"])
        on.toggled.connect(spin.setEnabled)
        spin.valueChanged.connect(lambda v: self.cfg.set("auto_enter_s", v))
        row.addWidget(on)
        row.addWidget(spin)
        row.addStretch(1)
        return row

    def _live_row(self):
        """Preset combo, plus a seconds box shown for Custom (any value not in LIVE)."""
        row = QHBoxLayout()
        c = QComboBox()
        for val, label in LIVE:
            c.addItem(label, val)
        presets = [v for v, _ in LIVE if v >= 0]
        cur = self.cfg["live_insert_s"]
        spin = QSpinBox(minimum=3, maximum=60, suffix=" s", value=cur if cur not in presets else 5)
        c.setCurrentIndex(c.findData(cur if cur in presets else -1))
        spin.setVisible(cur not in presets)

        def changed(_i):
            custom = c.currentData() == -1
            spin.setVisible(custom)
            self.cfg.set("live_insert_s", spin.value() if custom else c.currentData())
            self.update_state()
        c.currentIndexChanged.connect(changed)
        spin.valueChanged.connect(lambda v: c.currentData() == -1 and self.cfg.set("live_insert_s", v))
        row.addWidget(c)
        row.addWidget(spin)
        row.addStretch(1)
        return row

    def _on_chord(self, entry, text, key="paste_chord"):
        if not hasattr(entry, "hint"):
            entry.hint = entry.toolTip()
        try:
            parse_chord(text)
            entry.setStyleSheet("")
            entry.setToolTip(entry.hint)
            self.cfg.set(key, text.strip().lower())
        except ValueError as e:
            # Not saved: say why, or the red border is all there is (the last good chord stays in use)
            entry.setStyleSheet("border: 1px solid #D62828;")
            entry.setToolTip(f"Not saved: {e or 'not a key combination'}. Still using "
                             f"{self.cfg[key]}.\n{entry.hint}")

    def _hotkey_row(self, slot):
        row = QHBoxLayout()
        lbl = QLabel(pretty(self.cfg[slot]))
        lbl.setStyleSheet("font-weight: 600;")
        change = QPushButton("Change…")
        change.clicked.connect(lambda: self._capture_hotkey(slot))
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: (self.cfg.set(slot, ""), self.update_state()))
        row.addWidget(lbl, 1)
        row.addWidget(change)
        row.addWidget(clear)
        self.hk_labels[slot], self.hk_btns[slot] = lbl, change
        return row

    CAPTURE_S = 15          # "Press the key you want…" gives up after this long

    def _capture_hotkey(self, slot):
        if self.ctl.hotkeys.problem:
            # The key source can't run, so no key would ever arrive (the buttons stayed disabled)
            self.banner(self.ctl.hotkeys.problem)
            return
        for b in self.hk_btns.values():
            b.setEnabled(False)
        self.hk_labels[slot].setText("Press the key you want…")
        self._capture_slot = slot
        self.ctl.sig.captured.connect(self._captured)
        self.ctl.hotkeys.capture_next_key(self.ctl.sig.captured.emit)
        if not hasattr(self, "_capture_timer"):
            self._capture_timer = QTimer(self, singleShot=True, interval=self.CAPTURE_S * 1000,
                                         timeout=self._capture_timeout)
        self._capture_timer.start()

    def _capture_timeout(self):
        """No key came: put the row back as it was."""
        self.ctl.hotkeys.capture_next_key(None)
        self._end_capture()
        self.status("No key was pressed, so the key wasn't changed.")

    def _end_capture(self):
        try:
            self.ctl.sig.captured.disconnect(self._captured)
        except (RuntimeError, TypeError):
            pass                              # already disconnected
        for b in self.hk_btns.values():
            b.setEnabled(True)
        self.update_state()

    def _captured(self, name):
        if hasattr(self, "_capture_timer"):
            self._capture_timer.stop()
        self.ctl.sig.captured.disconnect(self._captured)
        slot = self._capture_slot
        for other in SLOTS:                    # one key, one job: move it
            if other != slot and self.cfg[other] == name:
                self.cfg[other] = ""
        self.cfg.set(slot, name)
        for b in self.hk_btns.values():
            b.setEnabled(True)
        self.update_state()

    # -- about ---------------------------------------------------------------------
    def _about_page(self):
        self._about = about.AboutPage(icon("hebrish"), card, muted,
                                      open_updates=lambda: self.open_settings("updates"))
        return self._about

    # -- misc ----------------------------------------------------------------------
    def toast(self, text="Settings saved"):
        host = next((w for w in (self.settings_win, self.models_win) if w.isVisible() and w.isActiveWindow()), self)
        if not host.isVisible():
            return
        t = host.toast_label
        t.setText(f"✓  {text}")
        t.adjustSize()
        t.resize(t.width() + 28, t.height() + 12)
        root = t.parentWidget()
        t.move((root.width() - t.width()) // 2, root.height() - t.height() - 36)
        t.raise_()
        t.show()
        host._toast_timer.start()

    def status(self, text):
        self.status_label.setText(text)
        self.settings_win.status_label.setText(text)
        self.models_win.status_label.setText(text)

    def _on_detect_no_field(self):
        if self.cfg["detect_no_field"]:
            from .. import focus
            focus.enable_bus(True)

    def sync_output(self):
        """Output and paste shortcut were changed from the tray menu."""
        widgets = [*self.output_buttons.values(), self.chord_entry]
        for w in widgets:
            w.blockSignals(True)
        for key, btn in self.output_buttons.items():
            btn.setChecked(bool(self.cfg[key]))
        self.chord_entry.setText(self.cfg["paste_chord"])
        self.chord_entry.setStyleSheet("")
        for w in widgets:
            w.blockSignals(False)
        self.update_state()

    def sync_autostart(self, on: bool):
        self.chk_autostart.blockSignals(True)
        self.chk_autostart.setChecked(on)
        self.chk_autostart.blockSignals(False)

    def banner(self, text):
        self.banner_label.setText(text)
        self.banner_frame.show()
        self.present_tab("dictate")

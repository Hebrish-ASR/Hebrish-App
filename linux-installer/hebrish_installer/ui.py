"""The Hebrish installer's window (PySide6): welcome -> components -> install -> done.

The window runs as the user. The one privileged step is a single pkexec call of helper.sh with the
chosen package names (core.pkexec_command). See linux-installer/README.md.
"""
from __future__ import annotations

import json
import shutil
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import __version__, core

ACCENT, ACCENT_DARK = "#0f6b5c", "#0b5247"
PAPER, INK, MUTED, GOLD, LINE = "#fbf8f2", "#1d2422", "#5b6662", "#c8901c", "#e3ddd0"
ERROR = "#9b2c2c"

STYLE = f"""
QWidget#root {{ background: {PAPER}; }}
QWidget {{ color: {INK}; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 700; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="warn"] {{ color: {INK}; background: #f6ecd6; border: 1px solid {GOLD}; border-radius: 8px; padding: 8px; }}
QLabel[role="error"] {{ color: {ERROR}; background: #f7e6e3; border: 1px solid #d9a9a2; border-radius: 8px; padding: 8px; }}
QLabel[role="ok"] {{ color: {ACCENT}; }}
QLabel[role="badge"] {{ color: {MUTED}; border: 1px solid {MUTED}; border-radius: 6px; padding: 0 5px; font-size: 11px; }}
QLabel[role="update"] {{ color: {GOLD}; font-weight: 600; }}
QFrame[role="card"] {{ background: #ffffff; border: 1px solid {LINE}; border-radius: 10px; }}
QPushButton {{ background: #ffffff; border: 1px solid {LINE}; border-radius: 8px; padding: 7px 16px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton[role="primary"] {{ background: {ACCENT}; color: {PAPER}; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton[role="primary"]:hover {{ background: {ACCENT_DARK}; }}
QPushButton:disabled, QPushButton[role="primary"]:disabled {{ background: #ece8df; color: #9aa7a2; border-color: {LINE}; }}
QProgressBar {{ border: 1px solid {LINE}; border-radius: 6px; background: #ffffff; height: 14px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QPlainTextEdit {{ background: #ffffff; border: 1px solid {LINE}; border-radius: 8px; }}
QToolButton {{ border: none; color: {MUTED}; }}
QCheckBox::indicator {{ width: 18px; height: 18px; }}
"""


def svg_pixmap(path: Path, height: int, ratio: float = 1.0) -> QPixmap:
    r = QSvgRenderer(str(path))
    size = r.defaultSize()
    w = max(1, round(size.width() * height / max(1, size.height())))
    pm = QPixmap(int(w * ratio), int(height * ratio))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    r.render(p)
    p.end()
    pm.setDevicePixelRatio(ratio)
    return pm


def label(text: str = "", role: str | None = None, wrap: bool = True) -> QLabel:
    lb = QLabel(text)
    lb.setWordWrap(wrap)
    lb.setTextFormat(Qt.RichText if "<" in text else Qt.PlainText)
    if role:
        lb.setProperty("role", role)
    return lb


def restyle(w: QWidget, role: str) -> None:
    w.setProperty("role", role)
    w.style().unpolish(w)
    w.style().polish(w)


class Probe(QObject):
    """Reads the system, the installed versions and the repository in a thread."""
    done = Signal(dict)

    def run(self, names: list[str]) -> None:
        def work():
            res = {"system": core.probe_system(), "installed": core.installed_versions(names),
                   "available": {}, "repo_error": ""}
            try:
                res["available"] = core.fetch_available()
            except OSError as e:
                res["repo_error"] = str(e)
            self.done.emit(res)
        threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- pages

class WelcomePage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(14)
        v.addWidget(label("Welcome", "title"))
        v.addWidget(label("This sets up Hebrish on your computer: dictation that runs on your own "
                          "machine, so what you say stays with you. It speaks English and the Hebrew "
                          "words English speakers in Israel use every day."))
        v.addWidget(label("You choose which apps to install on the next page. They come from Hebrish's "
                          "own signed software source, so afterwards they update with the rest of "
                          "your system."))
        v.addWidget(label("You'll be asked for your password once, to install."))
        self.status = label("Checking your system…", "muted")
        v.addWidget(self.status)
        v.addStretch(1)

    def show_check(self, chk: core.SystemCheck | None) -> None:
        if chk is None:
            self.status.setText("Checking your system…")
            restyle(self.status, "muted")
        elif chk.error:
            self.status.setText(chk.error)
            restyle(self.status, "error")
        elif chk.warning:
            self.status.setText(chk.warning)
            restyle(self.status, "warn")
        else:
            self.status.setText(f"Your system ({chk.pretty}) is ready.")
            restyle(self.status, "ok")


class ComponentRow(QFrame):
    changed = Signal()

    def __init__(self, comp: core.Component) -> None:
        super().__init__()
        self.comp = comp
        self.setProperty("role", "card")
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 10, 12, 10)
        h.setSpacing(12)
        self.check = QCheckBox()
        self.check.setChecked(comp.default)
        self.check.setAccessibleName(f"Install {comp.name}")
        self.check.toggled.connect(self.changed)
        h.addWidget(self.check, 0, Qt.AlignTop)
        icon = QLabel()
        icon.setPixmap(svg_pixmap(comp.icon_path, 40, QGuiApplication.primaryScreen().devicePixelRatio()
                                  if QGuiApplication.primaryScreen() else 1.0))
        icon.setFixedSize(QSize(44, 44))
        h.addWidget(icon, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(2)
        top = QHBoxLayout()
        name = label(comp.name, wrap=False)
        f = name.font()
        f.setBold(True)
        name.setFont(f)
        top.addWidget(name)
        if comp.experimental:
            top.addWidget(label("Experimental", "badge", wrap=False))
        top.addStretch(1)
        text.addLayout(top)
        text.addWidget(label(comp.summary))
        self.status = label("", "muted")
        text.addWidget(self.status)
        h.addLayout(text, 1)
        self.action = QComboBox()
        self.action.setAccessibleName(f"What to do with {comp.name}")
        self.action.currentIndexChanged.connect(self.changed)
        h.addWidget(self.action, 0, Qt.AlignVCenter)
        self.refresh()

    def refresh(self) -> None:
        c = self.comp
        installed = c.installed is not None
        self.check.setVisible(not installed)
        self.action.setVisible(installed)
        if installed:
            self.action.blockSignals(True)
            self.action.clear()
            self.action.addItem("Keep as it is", "keep")
            if c.update_available:
                self.action.addItem(f"Update to {core.display_version(c.available)}", "update")
            self.action.addItem("Remove", "remove")
            self.action.setCurrentIndex(1 if c.update_available else 0)
            self.action.blockSignals(False)
            if c.update_available:
                self.status.setText(f"Installed: {core.display_version(c.installed)} · update available "
                                    f"({core.display_version(c.available)})")
                restyle(self.status, "update")
            else:
                self.status.setText(f"Installed: {core.display_version(c.installed)}"
                                    + (" · up to date" if c.available else ""))
                restyle(self.status, "muted")
        else:
            self.status.setText(f"Latest: {core.display_version(c.available)}" if c.available else "Not installed")
            restyle(self.status, "muted")

    def choice(self) -> str:
        if self.comp.installed is None:
            return "install" if self.check.isChecked() else "none"
        return self.action.currentData() or "keep"


class ComponentsPage(QWidget):
    changed = Signal()
    retry = Signal()

    def __init__(self, comps: list[core.Component]) -> None:
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(10)
        v.addWidget(label("Choose your apps", "title"))
        self.status = label("Checking what's already installed…", "muted")
        v.addWidget(self.status)
        self.rows = [ComponentRow(c) for c in comps]
        for r in self.rows:
            r.changed.connect(self.changed)
            v.addWidget(r)
        self.retry_btn = QPushButton("Try again")
        self.retry_btn.clicked.connect(self.retry)
        self.retry_btn.hide()
        v.addWidget(self.retry_btn, 0, Qt.AlignLeft)
        self.details_btn = QToolButton()
        self.details_btn.setText("Details")
        self.details_btn.setCheckable(True)
        self.details_btn.setArrowType(Qt.RightArrow)
        self.details_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.details_btn.toggled.connect(self._toggle)
        v.addWidget(self.details_btn, 0, Qt.AlignLeft)
        self.details = label("", "muted")
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.details.hide()
        v.addWidget(self.details)
        v.addStretch(1)
        self.set_details(None)

    def _toggle(self, on: bool) -> None:
        self.details_btn.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.details.setVisible(on)

    def set_details(self, chk: core.SystemCheck | None) -> None:
        try:
            info, fpr = core.repo_info(), core.fingerprint()
        except (OSError, KeyError) as e:
            info, fpr = {"uri": f"(unreadable: {e})", "suite": "?", "component": "?", "arch": "?",
                         "signed_by": "?"}, "?"
        sysline = ""
        if chk is not None:
            d = chk.details
            sysline = f"<br>This system: {d.get('os')} ({d.get('arch')})."
        self.details.setText(
            "The apps are Debian packages from the Hebrish APT repository "
            f"<code>{info['uri']}</code> (suite <code>{info['suite']}</code>, component "
            f"<code>{info['component']}</code>, <code>{info['arch']}</code>). To install, the installer "
            "asks for your password once (pkexec) and runs the same setup script as "
            f"<code>{info['uri']}/setup.sh</code>: it checks the signing key's fingerprint "
            f"<code>{fpr}</code>, saves it to <code>{info['signed_by']}</code>, writes "
            "<code>/etc/apt/sources.list.d/hebrish.sources</code>, then runs <code>apt-get update</code> and "
            "<code>apt-get install</code>. Remove uses <code>apt-get remove</code>. Nothing else is "
            "changed. Updates then arrive through your normal system updates." + sysline)
        self.details.setTextFormat(Qt.RichText)

    def show_probe(self, repo_error: str) -> None:
        if repo_error:
            self.status.setText("Couldn't reach Hebrish's server, so the newest versions aren't shown and "
                                "nothing can be installed yet. Check your internet connection.")
            restyle(self.status, "warn")
            self.retry_btn.show()
        else:
            self.status.setText("Hebrish and ASR Mic Tuner work together; Meorav is optional.")
            restyle(self.status, "muted")
            self.retry_btn.hide()
        for r in self.rows:
            r.refresh()

    def plan(self) -> tuple[list[str], list[str]]:
        install, remove = [], []
        for r in self.rows:
            ch = r.choice()
            if ch in ("install", "update"):
                install.append(r.comp.id)
            elif ch == "remove":
                remove.append(r.comp.id)
        return install, remove


class InstallPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(10)
        self.title = label("Installing", "title")
        v.addWidget(self.title)
        self.step = label("Waiting for your password…", "muted")
        v.addWidget(self.step)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        v.addWidget(self.bar)
        self.message = label("", "error")
        self.message.hide()
        v.addWidget(self.message)
        row = QHBoxLayout()
        self.retry_btn = QPushButton("Try again")
        self.retry_btn.setProperty("role", "primary")
        self.retry_btn.hide()
        row.addWidget(self.retry_btn)
        row.addStretch(1)
        v.addLayout(row)
        self.log_btn = QToolButton()
        self.log_btn.setText("Details")
        self.log_btn.setCheckable(True)
        self.log_btn.setArrowType(Qt.RightArrow)
        self.log_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.log_btn.toggled.connect(self._toggle)
        v.addWidget(self.log_btn, 0, Qt.AlignLeft)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("monospace", 9))
        self.log.setMaximumBlockCount(5000)
        self.log.hide()
        self.log.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        v.addWidget(self.log, 1)
        v.addStretch(0)

    def _toggle(self, on: bool) -> None:
        self.log_btn.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.log.setVisible(on)

    def reset(self, install: list[str], remove: list[str]) -> None:
        self.title.setText("Installing" if install else "Removing")
        self.step.setText("Waiting for your password…")
        self.bar.setValue(0)
        self.message.hide()
        self.retry_btn.hide()
        self.log.clear()


class DonePage(QWidget):
    open_hebrish = Signal()
    setup_mic = Signal()

    def __init__(self) -> None:
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(12)
        v.addWidget(label("All set", "title"))
        self.summary = label("")
        v.addWidget(self.summary)
        v.addWidget(label("Find the apps in your app menu. Updates arrive with your normal system updates.",
                          "muted"))
        self.open_btn = QPushButton("Open Hebrish")
        self.open_btn.setProperty("role", "primary")
        self.open_btn.clicked.connect(self.open_hebrish)
        self.mic_btn = QPushButton("Set up the noise-reduced mic")
        self.mic_btn.clicked.connect(self.setup_mic)
        self.mic_hint = label("Turns on \"ASR Mic\", a cleaner microphone input for Hebrish, with light "
                              "noise reduction. You can change it later in ASR Mic Tuner.", "muted")
        row = QHBoxLayout()
        row.addWidget(self.open_btn)
        row.addWidget(self.mic_btn)
        row.addStretch(1)
        v.addLayout(row)
        v.addWidget(self.mic_hint)
        self.mic_result = label("", "muted")
        self.mic_result.hide()
        v.addWidget(self.mic_result)
        v.addStretch(1)

    def show_result(self, lines: list[str], hebrish: bool, mic: bool) -> None:
        self.summary.setText("<br>".join(lines) if lines else "Nothing needed changing.")
        self.summary.setTextFormat(Qt.RichText)
        self.open_btn.setVisible(hebrish)
        self.mic_btn.setVisible(mic)
        self.mic_hint.setVisible(mic)
        self.mic_result.hide()


# ---------------------------------------------------------------- the window

class Installer(QWidget):
    def __init__(self, probe: bool = True) -> None:
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("Hebrish Installer")
        self.setWindowIcon(QIcon(str(core.ASSETS / "hebrish.svg")))
        self.setStyleSheet(STYLE)
        self.resize(660, 600)
        self.comps = core.load_components()
        self.system: core.SystemCheck | None = None
        self.repo_error = ""
        self.proc: QProcess | None = None
        self.helper: Path | None = None
        self.plan: tuple[list[str], list[str]] = ([], [])
        self.before: dict[str, str | None] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 18)
        outer.setSpacing(16)
        ratio = self.devicePixelRatioF()
        brand = QLabel()
        brand.setPixmap(svg_pixmap(core.ASSETS / "wordmark.svg", 44, ratio))
        brand.setAccessibleName("Hebrish")
        outer.addWidget(brand, 0, Qt.AlignLeft)

        self.stack = QStackedWidget()
        self.welcome = WelcomePage()
        self.components = ComponentsPage(self.comps)
        self.install = InstallPage()
        self.done = DonePage()
        for p in (self.welcome, self.components, self.install, self.done):
            self.stack.addWidget(p)
        outer.addWidget(self.stack, 1)

        nav = QHBoxLayout()
        nav.addWidget(label(f"Installer {__version__}", "muted", wrap=False))
        nav.addStretch(1)
        self.back_btn = QPushButton("Back")
        self.next_btn = QPushButton("Next")
        self.next_btn.setProperty("role", "primary")
        self.next_btn.setDefault(True)
        nav.addWidget(self.back_btn)
        nav.addWidget(self.next_btn)
        outer.addLayout(nav)

        self.back_btn.clicked.connect(self.go_back)
        self.next_btn.clicked.connect(self.go_next)
        self.components.changed.connect(self.update_nav)
        self.components.retry.connect(self.start_probe)
        self.install.retry_btn.clicked.connect(self.run_plan)
        self.done.open_hebrish.connect(self.launch_hebrish)
        self.done.setup_mic.connect(self.run_mic_setup)

        self._probe = Probe()
        self._probe.done.connect(self.on_probe)
        if probe:
            self.start_probe()
        self.update_nav()

    # -- state
    def start_probe(self) -> None:
        self.components.status.setText("Checking what's already installed…")
        restyle(self.components.status, "muted")
        self._probe.run([c.id for c in self.comps])

    def on_probe(self, res: dict) -> None:
        self.apply_state(res["system"], res["installed"], res["available"], res["repo_error"])

    def apply_state(self, system: core.SystemCheck, installed: dict, available: dict, repo_error: str) -> None:
        self.system, self.repo_error = system, repo_error
        for c in self.comps:
            c.installed = installed.get(c.id)
            c.available = available.get(c.id)
        self.welcome.show_check(system)
        self.components.set_details(system)
        self.components.show_probe(repo_error)
        self.update_nav()

    def update_nav(self) -> None:
        page = self.stack.currentWidget()
        running = self.proc is not None
        self.back_btn.setVisible(page is self.components or (page is self.install and not running))
        self.back_btn.setEnabled(not running)
        if page is self.welcome:
            self.next_btn.setText("Next")
            self.next_btn.setEnabled(bool(self.system and self.system.ok))
        elif page is self.components:
            install, remove = self.components.plan()
            self.next_btn.setText("Install" if install and not remove else "Apply changes")
            self.next_btn.setEnabled(bool(install or remove) and bool(self.system and self.system.ok)
                                     and not (install and self.repo_error))
        elif page is self.install:
            self.next_btn.setText("Close")
            self.next_btn.setEnabled(not running)
        else:
            self.next_btn.setText("Close")
            self.next_btn.setEnabled(True)

    def show_page(self, page: QWidget) -> None:
        self.stack.setCurrentWidget(page)
        self.update_nav()

    def go_back(self) -> None:
        self.show_page(self.welcome if self.stack.currentWidget() is self.components else self.components)

    def go_next(self) -> None:
        page = self.stack.currentWidget()
        if page is self.welcome:
            self.show_page(self.components)
        elif page is self.components:
            self.plan = self.components.plan()
            self.before = {c.id: c.installed for c in self.comps}
            self.show_page(self.install)
            self.run_plan()
        else:
            self.close()

    # -- the privileged run
    def run_plan(self) -> None:
        install, remove = self.plan
        self.install.reset(install, remove)
        self.progress = core.Progress()
        self.logtext = []
        self._buf = b""
        try:
            self.helper = core.stage_helper()
        except OSError as e:
            self.finish_error(core.Outcome("failed", f"The installer is incomplete: {e}", False))
            return
        cmd = core.pkexec_command(self.helper, install, remove)
        self.append_log("$ " + " ".join(cmd))
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        env = QProcessEnvironment()
        for k, v in core.child_env().items():
            env.insert(k, v)
        self.proc.setProcessEnvironment(env)
        self.proc.readyReadStandardOutput.connect(self.on_output)
        self.proc.finished.connect(self.on_finished)
        self.proc.errorOccurred.connect(self.on_proc_error)
        self.proc.start(cmd[0], cmd[1:])
        self.update_nav()

    def append_log(self, line: str) -> None:
        self.logtext.append(line)
        self.install.log.appendPlainText(line)

    def on_output(self) -> None:
        self._buf += bytes(self.proc.readAllStandardOutput())
        *lines, self._buf = self._buf.split(b"\n")
        for raw in lines:
            line = raw.decode("utf-8", "replace").rstrip("\r")
            hidden = self.progress.feed(line)
            if hidden:
                self.logtext.append(line)
            else:
                self.append_log(line)
        self.install.bar.setValue(self.progress.value)
        self.install.step.setText(self.progress.label + "…" if self.progress.value < 100 else "Finishing…")

    def on_proc_error(self, err) -> None:
        if err == QProcess.FailedToStart:
            self.proc = None
            self.finish_error(core.Outcome("failed", "Couldn't start pkexec to ask for your password.", False))

    def on_finished(self, code: int, _status) -> None:
        if self._buf:
            self.append_log(self._buf.decode("utf-8", "replace"))
            self._buf = b""
        self.proc = None
        if self.helper:
            shutil.rmtree(self.helper.parent, ignore_errors=True)
            self.helper = None
        outcome = core.classify(code, "\n".join(self.logtext))
        self.append_log(f"[exit {code}]")
        if outcome.kind != "ok":
            self.finish_error(outcome)
            return
        self.install.bar.setValue(100)
        installed = core.installed_versions([c.id for c in self.comps])
        for c in self.comps:
            c.installed = installed.get(c.id)
        self.show_done()

    def finish_error(self, outcome: core.Outcome) -> None:
        self.install.title.setText("Nothing was changed" if outcome.kind == "cancelled" else "That didn't work")
        self.install.step.setText("")
        self.install.message.setText(outcome.message)
        self.install.message.show()
        self.install.retry_btn.setVisible(outcome.retry)
        if outcome.kind == "failed" and not self.install.log_btn.isChecked():
            self.install.log_btn.setChecked(True)
        self.update_nav()

    def show_done(self) -> None:
        install, remove = self.plan
        lines = []
        for c in self.comps:
            ver = core.display_version(c.installed)
            if c.id in remove:
                lines.append(f"Removed {c.name}." if c.installed is None else f"{c.name} is still installed.")
            elif c.id in install:
                was = self.before.get(c.id)
                if c.installed is None:
                    lines.append(f"{c.name} didn't install. Run the installer again and open Details to see why.")
                elif was and was != c.installed:
                    lines.append(f"Updated {c.name} to {ver}.")
                elif was:
                    lines.append(f"{c.name} {ver} is up to date.")
                else:
                    lines.append(f"Installed {c.name} {ver}.")
        by = {c.id: c for c in self.comps}
        self.done.show_result(lines, by["hebrish"].installed is not None,
                              "asr-mic-tuner" in install and by["asr-mic-tuner"].installed is not None)
        self.show_page(self.done)

    # -- after installing (as the user, never root)
    def launch_hebrish(self) -> None:
        ok = QProcess.startDetached(self._which("hebrish"), [], str(Path.home()))
        if isinstance(ok, tuple):
            ok = ok[0]
        if not ok:
            QMessageBox.warning(self, "Hebrish", "Couldn't start Hebrish. Open it from your app menu.")

    def _which(self, name: str) -> str:
        return shutil.which(name, path="/usr/bin:/bin:/usr/local/bin") or name

    def run_mic_setup(self) -> None:
        self.done.mic_btn.setEnabled(False)
        self.done.mic_result.setText("Setting up ASR Mic…")
        restyle(self.done.mic_result, "muted")
        self.done.mic_result.show()
        p = QProcess(self)
        env = QProcessEnvironment()
        for k, v in core.child_env().items():
            env.insert(k, v)
        p.setProcessEnvironment(env)
        p.setProcessChannelMode(QProcess.SeparateChannels)

        def finished(code, _status):
            out = bytes(p.readAllStandardOutput()).decode("utf-8", "replace")
            err = bytes(p.readAllStandardError()).decode("utf-8", "replace")
            msg = core.parse_json_message(out)
            ok = bool(msg and msg.get("ok")) and code == 0
            text = (msg or {}).get("message") or err.strip() or out.strip() or f"exit code {code}"
            self.done.mic_result.setText(("ASR Mic is set up. " if ok else "ASR Mic isn't set up: ") + text)
            restyle(self.done.mic_result, "ok" if ok else "error")
            self.done.mic_btn.setEnabled(True)
            if ok:
                self.done.mic_btn.setText("Done")
                self.done.mic_btn.setEnabled(False)

        def failed(e):
            if e == QProcess.FailedToStart:
                self.done.mic_result.setText("Couldn't start ASR Mic Tuner. Open it from your app menu.")
                restyle(self.done.mic_result, "error")
                self.done.mic_btn.setEnabled(True)

        p.finished.connect(finished)
        p.errorOccurred.connect(failed)
        p.start(self._which("asr-mic-tuner"), ["--asr-mic-on", "--noise", "light"])
        QTimer.singleShot(60000, lambda: p.state() != QProcess.NotRunning and p.kill())

    def closeEvent(self, ev) -> None:
        if self.proc is not None:
            QMessageBox.information(self, "Hebrish Installer",
                                    "Please wait: stopping in the middle of an install can leave apps half set up.")
            ev.ignore()
            return
        super().closeEvent(ev)


# ---------------------------------------------------------------- selftest and screenshots

def _demo_state(win: Installer) -> None:
    win.apply_state(core.check_system({"ID": "ubuntu", "VERSION_ID": core.UBUNTU_VERSION,
                                       "PRETTY_NAME": "Ubuntu 26.04 LTS"}, core.ARCH, True, True),
                    {"hebrish": "1.050-1"}, {"hebrish": "1.051-1", "asr-mic-tuner": "3.2", "meorav": "0.2.0-1"}, "")


def selftest() -> int:
    """Offscreen check for CI: builds every page, parses the component list and the apt files,
    renders the icons and runs helper.sh's `check` (validation only). Changes nothing."""
    import subprocess
    report: dict = {"selftest": "hebrish-installer", "version": __version__}
    QApplication.instance() or QApplication(sys.argv[:1])
    comps = core.load_components()
    report["components"] = [{"id": c.id, "default": c.default, "experimental": c.experimental} for c in comps]
    assert [c.id for c in comps if c.default] == ["hebrish", "asr-mic-tuner"], "defaults changed"
    info = core.repo_info()
    report["repo"] = info["uri"]
    report["fingerprint"] = core.fingerprint()
    assert report["fingerprint"], "setup.sh has no FPR"
    report["setup_sh"] = str(core.apt_dir() / "setup.sh")
    ids = {c.id for c in comps}
    assert core.helper_allowed() == ids, "helper allow-list differs from components.json"
    assert core.setup_allowed((core.apt_dir() / "setup.sh").read_text()) == ids, "setup.sh allow-list differs"
    for f in ("setup.sh",):
        subprocess.run(["sh", "-n", str(core.apt_dir() / f)], check=True)
    subprocess.run(["sh", "-n", str(core.HELPER)], check=True)
    good = subprocess.run(["sh", str(core.HELPER), "check", "install", *sorted(ids)], capture_output=True, text=True)
    bad = subprocess.run(["sh", str(core.HELPER), "check", "install", "curl"], capture_output=True, text=True)
    assert good.returncode == 0 and bad.returncode != 0, (good, bad)
    report["helper"] = {"accepts_components": True, "rejects_unknown": True}
    for name in ["wordmark.svg"] + [c.icon for c in comps]:
        assert QSvgRenderer(str(core.ASSETS / name)).isValid(), name
        assert not svg_pixmap(core.ASSETS / name, 40).toImage().isNull(), name
    report["assets"] = "ok"
    win = Installer(probe=False)
    _demo_state(win)
    win.show()
    pages = []
    for page in (win.welcome, win.components):
        win.show_page(page)
        QApplication.processEvents()
        pages.append(type(page).__name__)
    install, remove = win.components.plan()
    assert install == ["hebrish", "asr-mic-tuner"] and remove == [], (install, remove)
    win.install.reset(install, remove)
    win.show_page(win.install)
    win.done.show_result(["Installed Hebrish 1.051."], True, True)
    win.show_page(win.done)
    pages += ["InstallPage", "DonePage"]
    report["pages"] = pages
    report["plan_default"] = core.plan_args(install, remove)
    report["status"] = "ok"
    print(json.dumps(report, indent=1))
    return 0


def screenshots(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    win = Installer(probe=False)
    _demo_state(win)
    win.show()

    def shot(name):
        app.processEvents()
        win.grab().save(str(out / f"{name}.png"))

    shot("1-welcome")
    win.show_page(win.components)
    shot("2-components")
    win.components.details_btn.setChecked(True)
    shot("2b-components-details")
    win.components.details_btn.setChecked(False)
    win.plan = win.components.plan()
    win.install.reset(*win.plan)
    win.show_page(win.install)
    p = core.Progress()
    for ln in ["@@ step install hebrish asr-mic-tuner", "Hit:1 https://ppa.example InRelease",
               "Reading package lists...", "pmstatus:hebrish:30:Unpacking hebrish"]:
        if not p.feed(ln):
            win.install.log.appendPlainText(ln)
    win.install.bar.setValue(p.value)
    win.install.step.setText(p.label + "…")
    win.install.log_btn.setChecked(True)
    shot("3-install")
    win.install.log_btn.setChecked(False)
    win.finish_error(core.classify(100, "@@ step\nE: Could not get lock /var/lib/dpkg/lock-frontend"))
    shot("3b-install-busy")
    win.done.show_result(["Updated Hebrish to 1.051.", "Installed ASR Mic Tuner 3.2."], True, True)
    win.show_page(win.done)
    shot("4-done")
    print(json.dumps({"screenshots": sorted(p.name for p in out.glob("*.png"))}))
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    if "--screenshots" in argv:
        i = argv.index("--screenshots")
        return screenshots(Path(argv[i + 1] if i + 1 < len(argv) else "screenshots"))
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Hebrish Installer")
    app.setDesktopFileName("hebrish-installer")
    win = Installer()
    win.show()
    return app.exec()

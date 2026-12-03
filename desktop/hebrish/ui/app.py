"""Controller: ties hotkey, mic, model and paste together; owns the tray and window.

Threads: the hotkey source and all slow work (model load, decode, HF check, download)
run off the Qt thread. They talk back only through the Signals object, whose
cross-thread emits Qt queues onto the GUI thread.
"""

import argparse
import getpass
import json
import logging
import os
import queue
import sys
from collections import deque
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QActionGroup, QColor, QDesktopServices, QIcon, QPalette
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .. import (__version__, app_update, audio, auto_enter, autostart, dictionary, disfluency, engine, keyboard_layout,
               local_api, maintainer, mics, model_store, vad)
from ..config import (APP_NAME, HISTORY_DB, HISTORY_PATH, LEVELS_PATH, STATE_PATH, Config, in_quiet_hours, load_json,
                      migrate_legacy, import_parlance, models_root, save_json, threads)
from ..engine import REF_S, Engine, draft_text, drop_final_stop, held_mark, live_split, seam_join
from ..history import History, maintain
from ..hotkey import make_listener
from ..inserter import copy_to_clipboard, make_inserter
from . import about, licence
from .overlay import OverlayHost

log = logging.getLogger("hebrish")
ICONS = Path(__file__).resolve().parent.parent / "data" / "icons"
QUICK_MODELS = ("sabich-rolling", "shakshuka")   # the tray's Active model, the model action keys
NO_SPEECH = "no speech"        # _worker -> _done: the take had audio but no speech (engine VAD)
# The beeps mode: start, stop, a falling "doo-doo" for discard, a rising pair for retake
APP_CHECK_S = 24 * 3600       # app update check while running: about daily (at start too)
# Silence guard (2026-11-15): a take that has recorded this long without one block peaking above
# this level gets a warning once. -70 dBFS is below any live mic's noise floor: it means a muted,
# unplugged or wrong input, so nothing usable is reaching the model.
SILENCE_GUARD_S, SILENCE_GUARD_DB = 10.0, -70.0
# Cues play through the speakers while the mic is open (start, resume): the recorder drops
# input for the cue's length plus this, for output latency (0.7.0, Daniel 2026-10-22: spoken
# prompts were ending up in the transcript).
CUE_MARGIN_S = 0.15
# With both the cursor and the clipboard on, the whole take is copied this long after the take's
# last paste chord, so the target app has read the clipboard (the last piece) before it changes.
CLIPBOARD_AFTER_PASTE_MS = 600
# Two pastes are at least this far apart (R-2026-10-25-3: the last piece of a take, pasted soon
# after the one before it, sometimes never showed up). Apps that read the clipboard themselves on
# Ctrl+V (Claude Code runs wl-paste twice) need a moment before the clipboard changes again.
PASTE_GAP_S = 0.4
# How long the overlay offers "No text field · Paste" before it goes back to normal.
NO_FIELD_S = 30
LIVE_DRAFT_MIN_S = 0.6     # I-4: no draft pass on less audio than this
LIVE_DRAFT_MAX_S = 8       # I-4: a draft pass hears at most the newest 8 s (1.5 s a pass at 15 s on a laptop CPU; the overlay shows ~4 s)
# Output menu quick switches: (config key, label, tooltip). The same keys are on the Settings tab.
TRAY_FLAGS = (
    ("no_final_stop", "No full stop at the end",
     "Drop the final full stop of each take: for searches, lookups and titles. ? and ! stay."),
    ("live_draft", "Live draft in the overlay",
     "While you speak, the overlay shows the words so far, re-heard every half second, so earlier "
     "words can change. They are pasted at each pause, as before. Needs insert-as-you-go."),
)
# Enter guard "hold" (1.007): the longest the keyboard is held after Stop. Past it the held Enter
# goes through, and words still to come are kept for Paste, as in "late".
ENTER_HOLD_S = 4.0
# Hold while recording (1.030): the grab is renewed on every live tick (500 ms) with this cap, so it
# lapses soon after the app stops renewing it.
REC_HOLD_S = 3.0
BEEPS = {"recording": 880, "transcribing": 620, "discarded": (660, 440), "retake": (523, 880)}


HE_LOAD_WAIT_S = 30            # a Hebrew take that beats the Hebrew model's load waits this long for it
INPUT_LANGUAGES = ("auto", "en", "he")    # config input_language: Follow keyboard, English, Hebrew


def _take_engine(ctl, job) -> Engine:
    """The engine decoding take `job` (take_language), else the main one. A function, not a
    method, so the worker tests' stand-in controllers need nothing new."""
    info = getattr(ctl, "_take_info", {}).get(job)
    return (info or {}).get("engine") or ctl.engine


def _take_lang(ctl, job) -> str:
    """"he" when take `job` is decoded by the Hebrew model, else "en"."""
    info = getattr(ctl, "_take_info", {}).get(job)
    return (info or {}).get("lang") or "en"


def _target_kw(ctl, take) -> dict:
    """insert()/press() keyword for a take's target (Controller._bind_take); none when unbound,
    so inserters and test fakes without the parameter still work."""
    t = getattr(ctl, "_targets", {}).get(take)
    return {"target": t} if t is not None else {}


def _in_tm_box(win) -> bool:
    """Focus is on the Transcription tab (its Notepad or any of its controls): a bool, safe from
    the decode thread. Voice Typing then writes into the Notepad, not at the system cursor."""
    return getattr(getattr(win, "transcribe", None), "box_focused", False) is True


def icon(name: str) -> QIcon:
    return QIcon(str(ICONS / f"{name}.svg"))


# State flag: the one-time move of pre-0.7.0 installs to the desktop default (Shakshuka).
STREAMING_DEFAULT_FLAG = "streaming_default_0_7"   # set by 0.7.0 once it moved dictation to Shakshuka
PARAKEET_DEFAULT_FLAG = "parakeet_default_0_7_1"   # 0.7.1 moved it back (_parakeet_default)

class Signals(QObject):
    start = Signal()
    stop = Signal()
    cancel = Signal()
    action = Signal(str)
    captured = Signal(str)
    transcribed = Signal(str, object, object)   # text, error, the take's samples (for history)
    take_began = Signal()           # the decoder reached a new take: the Dictate tab's box starts a block
    piece = Signal(str)             # each decoded piece of a take, for the Dictate tab's text box
    no_field = Signal()             # focus.text_target() said False after a take (detect_no_field)
    late = Signal(str)              # words kept out of the next message by the Enter guard
    hint = Signal(str, str)         # title, body: a one-time notice from a worker thread (Konsole sendText refused)
    draft = Signal(object, str, int)    # I-4 live draft: take, text, generation (_on_draft)
    fetched = Signal(object, object)    # manifest or None, error: download_model()
    moved = Signal(object)          # error or None: move_models()
    asr_mic = Signal(bool, str, str)    # ok, device, message: create_asr_mic()
    loaded = Signal(object)
    checked = Signal(object, object, bool)
    progress = Signal(float, str)
    downloaded = Signal(object, object)
    app_checked = Signal(object, object, bool)  # app_update.Release or None, error, manual
    app_updated = Signal(bool, str)             # ok, message: the pkexec apt upgrade
    app_staged = Signal(object, object, bool)   # Velopack: version downloaded or None, error, manual
    maintained = Signal(object, object)         # history upkeep: result dict or None, error
    addon = Signal(str, object)                 # an add-on download finished: add-on id, error or None
    addon_progress = Signal(str, object, object)  # add-on id, bytes done, total
    all_checked = Signal(object, object, bool)    # bundles.Updates or None, error, manual (B-79)
    call = Signal(object)                         # a callable for the GUI thread (ui.api_control)
    he_loaded = Signal(object)                    # the Hebrew model finished loading: error or None


def _before(pieces: list, n: int):
    """The last n samples of a take before its newest piece (engine REF_S), or None."""
    out, have = [], 0
    for p in reversed(pieces[:-1]):
        out.append(p)
        have += len(p)
        if have >= n:
            break
    return np.concatenate(out[::-1])[-n:] if out else None


class Controller(QObject):
    _kept_out_of_tm = False    # a take wasn't pasted: focus was on the Transcription tab (1.012)
    _tm_pieces: list = []      # its pieces, for the Notepad (1.032; set per instance in _insert)

    def __init__(self, hidden: bool, splash=None):
        super().__init__()
        from .window import MainWindow
        self.cfg = Config()
        model_store.set_root(models_root(self.cfg))
        self.engine = Engine()
        # Hebrew switching (2026-11-16, docs/maintaining.md "Hebrew switching"): the Hebrew model is
        # kept loaded beside the main one while it is installed and input_language isn't "en".
        self.he_engine = Engine()
        self._he_loading = False
        self._he_pending = False                  # reload once idle (a take was using it)
        self._he_ready = threading.Event()        # set when no Hebrew load is in flight
        self._he_ready.set()
        self._take_info: dict[int, dict] = {}     # take -> take_language()'s answer
        self._targets: dict = {}                  # take -> inserter.bind(): the pane it started in
        self.last_lang: dict | None = None        # the last take's, for the Dictate tab
        self.addon_busy: dict[str, threading.Event] = {}     # add-on id -> cancel, while downloading
        self.addon_done: dict[str, float] = {}               # add-on id -> fraction downloaded
        self.vad_error: str | None = None         # why vad_custom_path was not used, if it wasn't
        self.apply_vad()
        self.recorder = audio.Recorder()                       # every take: hotkey or Dictate tab
        self.monitor = audio.Recorder(max_s=0)                 # Test mic: level only, keeps nothing
        self.state = "idle"             # idle | recording | busy
        self.latest: model_store.Manifest | None = None
        self.downloading: threading.Event | None = None
        self.downloading_id: str | None = None     # the model being downloaded
        self.download_progress: dict | None = None # its progress, for the local API (B-108)
        self._quiet_download = False               # the download in flight is a background auto-update
        # Speech models waiting to download after the current one (B-79: a bundle, Update all):
        # a model id (download_model) or a Manifest (download). One at a time, as before.
        self.model_queue: list = []
        self.updates = None             # bundles.Updates from the last Check for updates
        self.reload_pending = False
        self.loading = False
        self.latencies: deque[float] = deque(maxlen=200)   # stop -> text inserted, seconds
        self.splash = splash
        self._overlay_done = False
        # The last transcription as it went out (ALL CAPS applied), for Paste last (1.000, Daniel
        # 2026-10-24: pasted into the wrong window, "I'm not going to have a way to retrieve that
        # text"). In memory; after a restart Paste last falls back to History's newest entry.
        self.last_text = ""
        self._no_field = False           # the overlay shows "No text field" with Paste
        self._late_text = ""             # the overlay shows "Late words" with Paste (Enter guard)
        self._late_last = ""             # the same words for Paste last, after the overlay has closed (B-88)
        # Every transcript (0.7.0): SQLite with a full-text index, hebrish.history. The 0.6.x
        # history.json (last 50) is imported once.
        self.history = History(HISTORY_DB)
        if HISTORY_PATH.is_file():
            log.info("imported %d transcripts from history.json", self.history.import_json(HISTORY_PATH))

        self.sig = Signals()
        self.sig.start.connect(self.start)
        self.sig.stop.connect(self.stop)
        self.sig.cancel.connect(self.cancel)
        self.sig.action.connect(self.do_action)
        self.sig.transcribed.connect(self._done)
        self.sig.take_began.connect(lambda: self.win.new_take(self.cfg["clear_each_take"]))
        self.sig.no_field.connect(self._show_no_field)
        self.sig.late.connect(self._show_late)
        self.sig.hint.connect(lambda title, body: self.notify(title, body))
        if sys.platform.startswith("linux"):
            from ..target_linux import SENDER
            SENDER.on_denied = lambda hint: self.sig.hint.emit("Konsole pane", hint)
        self.sig.draft.connect(self._on_draft)
        # I-4 live draft (D-2026-11-13-01): the open phrase re-decoded each live tick, shown dimmed
        # in the overlay. _draft_gen goes up whenever the draft is cleared (a piece cut, the take
        # leaving recording), so a pass that was already running can't put stale words back.
        self._draft, self._draft_gen, self._draft_busy = "", 0, False
        self.sig.loaded.connect(self._loaded)
        self.sig.checked.connect(self._checked)
        self.sig.downloaded.connect(self._downloaded)
        self.sig.fetched.connect(self._fetched)
        self.sig.moved.connect(self._moved)
        self.sig.asr_mic.connect(self._asr_mic_created)
        self.sig.app_checked.connect(self._app_checked)
        self.sig.app_updated.connect(self._app_updated)
        self.sig.app_staged.connect(self._app_staged)
        self.sig.maintained.connect(self._history_maintained)
        self.sig.addon.connect(self._addon_done)
        self.sig.addon_progress.connect(self._addon_progress)
        self.sig.all_checked.connect(self._all_checked)
        self.sig.call.connect(self._call, Qt.QueuedConnection)
        self.sig.he_loaded.connect(self._he_loaded)
        self.maintaining = False
        self.app_release: app_update.Release | None = None    # newer than this app, else None
        self.app_method = app_update.install_method()         # apt | deb-manual | windows | appimage | source
        self.app_updating = False
        self.app_installed = ""          # version apt installed this session: waits for a restart
        self.app_update_error: str | None = None   # why the last apt upgrade failed (local API status)

        self.inserter = make_inserter()
        self.hotkeys = make_listener(self.cfg, self.sig.start.emit, self.sig.stop.emit,
                                     self.sig.cancel.emit, lambda: self.state == "recording",
                                     self.sig.action.emit)
        self.hotkeys.on_send = self._send_pressed
        self.hotkeys.start()
        if self.cfg["detect_no_field"]:
            from .. import focus
            focus.enable_bus(True)        # apps register with AT-SPI only while it is on
        self.api: local_api.LocalApi | None = None
        self.api_error: str | None = None     # why the local API couldn't start (port in use)
        self.apply_local_api()

        # Decoding runs on one worker, in order: (take, samples, final). Live insertion queues
        # pieces of the take while it is still recording; stop() queues the rest as final.
        # A discarded take's id goes in self._dropped, so its queued pieces are skipped.
        # Takes can overlap (1.001, R-2026-10-24-6): a new take may start while earlier ones are
        # still being decoded; self.pending counts those, and their text arrives in order.
        self._take = 0
        self._dropped: set[int] = set()
        self.pending = 0               # stopped takes whose final text hasn't come back yet
        self._stops: deque[float] = deque()   # when each pending take was stopped, oldest first
        self._send_take = 0             # Stop and send: the take whose last text gets send_chord
        # Enter guard (1.007, R-2026-10-22-2). Takes stopped whose last piece isn't decoded yet;
        # the user's send key pressed meanwhile moves them to _diverted, whose remaining pieces
        # are kept in _late (not pasted) and offered with Paste. In "hold" mode the key source
        # swallows that Enter (_enter_held) and it is replayed after the last paste.
        self._guard = threading.Lock()
        self._unfinished: set[int] = set()
        self._diverted: set[int] = set()
        self._late: dict[int, list[str]] = {}
        self._enter_held = False
        self._hold_timer: threading.Timer | None = None
        self._jobs: queue.Queue = queue.Queue()
        self._pasted_at = 0.0           # time.monotonic() of the last paste chord (PASTE_GAP_S)
        # Press Enter after silence (R-2026-10-31-1, auto_enter.py): text of the recording take
        # pasted since the last Enter (ours or the user's send key), and the take's silence so far.
        self._typed = False
        self._silence = auto_enter.SilenceClock()
        self._silence_warned = False    # silence guard: warned for this take already
        # Enter stops recording (R-2026-11-02-3): the stop() the send key asked for (no Enter hold:
        # the Enter has already gone through).
        self._stopped_by_send = False
        # Maintainer mode (R-2026-11-02-2, maintainer.py): per take, its pieces and pastes (decode
        # thread); at the take's end the record is keyed by id() of the samples _done receives.
        self._maint: dict[int, dict] = {}
        self._maint_ready: dict[int, dict] = {}
        threading.Thread(target=self._worker, daemon=True, name="decode").start()
        self._live_timer = QTimer(self, interval=500, timeout=self._live_tick)

        self.overlay = OverlayHost(self)
        self.overlay.action.connect(self.do_action)
        self.overlay.moved.connect(lambda x, y: self.cfg.set("overlay_pos", [x, y]))
        self._level_timer = QTimer(self, interval=66, timeout=self._overlay_push)

        self.win = MainWindow(self)
        self.sig.progress.connect(self.win.progress)
        self._build_tray()
        licence.install(self.win)
        self.pending_download: str | None = None   # model the user asked to download
        # (model, model it replaces): the one-time switch to the streaming default (0.7.0)
        self.switch_after_download: tuple[str, str] | None = None
        if model_store.active() is None:
            self._close_splash()
            self.win.show()                      # first run: straight to the Model tab
        elif not hidden and splash is None:
            self.win.show()
        elif not hidden:
            QTimer.singleShot(15_000, lambda: self._close_splash(show=True))   # if loading hangs
        self.load_model()
        self._overlay_push()
        try:
            freed = model_store.prune_all()       # older versions kept by 0.5.0 and earlier
            if freed:
                log.info("deleted old model versions: %d MB", freed >> 20)
        except OSError:
            log.exception("pruning old model versions failed")
        QTimer.singleShot(10_000, self._first_check)
        self._timer = QTimer(self, interval=600_000, timeout=self._periodic_check)
        self._timer.start()
        QTimer.singleShot(4000, self._startup_warnings)
        try:
            autostart.refresh()                  # follow this copy if the app moved
        except OSError:
            log.exception("refreshing start at login failed")
        # After the model check, so start-up stays quiet; one small GET, off the GUI thread.
        QTimer.singleShot(30_000, lambda: self.cfg["app_update_check"] and self.check_app_update())

    def _startup_warnings(self):
        msg = self.hotkeys.problem or self.inserter.error
        if msg:
            self.win.banner(msg)
        self._asr_mic_notice()

    def _close_splash(self, show=False):
        if self.splash:
            splash, self.splash = self.splash, None
            splash.finish(then=self.win.show if show else None)

    def notify(self, title, body="", warn=False):
        self.tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Warning if warn else icon("hebrish"), 6000)

    # -- dictation -----------------------------------------------------------------
    def toggle(self):
        self.stop() if self.state == "recording" else self.start()

    def start(self, cue="recording"):
        # Busy only because earlier takes are still transcribing: start anyway (R-2026-10-24-6).
        # Up to 1.000 the press was ignored while the last take decoded, so the user believed
        # they were recording, and their next press started a take when they meant to stop one.
        if self.state == "recording" or (self.state == "busy" and not self.queued_ok):
            return
        if self.engine.loaded_dir is None and not model_store.active():
            self.win.present_tab("model")
            self.win.banner("The model isn't downloaded yet. Hold tight, or click Download.")
            return
        if self.win.transcribe.tape.active:
            self.notify("Transcription Mode is recording", "Stop that recording before dictating.")
            return
        self.stop_monitor()
        try:
            dev, label = mics.resolve(self.cfg)
            self.recorder.start(dev)
            self._mic_key = label or dev or "default"     # whose usual speech level (LEVELS_PATH) applies
        except Exception as e:
            self.notify("Microphone error", str(e))
            return
        self._take += 1
        self._take_info[self._take] = self.take_language()
        self._bind_take(self._take)
        self._typed = False
        self._stopped_by_send = False
        self._silence.reset(0)
        self._silence_warned = False
        self.recorder.mute(self.cue(cue) + CUE_MARGIN_S)
        self._late_last = ""
        self.set_state("recording")

    def _bind_take(self, take):
        """Remember where the take started (bind_pane, bind_window): its text and Enters go there,
        even if focus moves to another Konsole pane or window while it is transcribed (target_linux)."""
        targets = self.__dict__.setdefault("_targets", {})
        for old in [t for t in targets if t < take - 8]:     # takes long finished
            targets.pop(old, None)
        try:
            targets[take] = self.inserter.bind(pane=self.cfg.get("bind_pane", False),
                                               window=self.cfg.get("bind_window", False))
        except Exception:
            log.exception("binding the take failed")
            targets[take] = None

    @property
    def queued_ok(self) -> bool:
        """A take can start now: idle, or busy only with earlier takes still transcribing
        (not loading or moving a model)."""
        return self.state == "idle" or (self.state == "busy" and self.pending > 0 and not self.loading)

    def cue(self, event: str) -> float:
        """Audible feedback (config `feedback`): beeps (in `beep_style`) for start and stop, or a
        spoken prompt for each event (audio.VOICE_PROMPTS) in the chosen `voice`. In quiet hours,
        nothing, or soft beeps with `quiet_sound` "soft". Nothing when the text
        arrives: it is visible. Returns how long it plays (seconds), for Recorder.mute."""
        mode, vol, style = self.cfg["feedback"], self.cfg["beep_volume"] / 100, self.cfg.get("beep_style", "soft")
        if mode == "off" or not vol:
            return 0.0
        if in_quiet_hours(self.cfg):
            if self.cfg.get("quiet_sound") != "soft":
                return 0.0
            mode, style = "beeps", "soft"
        if mode == "voice":
            return audio.say(event, self.cfg["voice"], volume=0.5 * vol)
        if event in BEEPS:
            return audio.beep(BEEPS[event], volume=0.5 * vol, style=style)
        return 0.0

    def cancel(self, quiet=False):
        """Discard the take. With live insertion, text already inserted stays."""
        if self.state == "recording":
            self._dropped.add(self._take)
            self._take_info.pop(self._take, None)       # its pieces are skipped; nothing finishes it
            self.recorder.stop()
            if not quiet:
                self.cue("discarded")
            self.set_state("busy" if self.pending else "idle")

    def pause(self):
        if self.state == "recording":
            self.recorder.resume() if self.recorder.paused else self.recorder.pause()
            self.emit("state", {"state": self.state, "paused": bool(self.recorder.paused)})
            played = self.cue("paused" if self.recorder.paused else "resumed")
            if not self.recorder.paused:
                self.recorder.mute(played + CUE_MARGIN_S)
                self._silence.reset(self.recorder.tail()[1])    # the silence timer starts again
            self._overlay_push()
            self.win.update_state()

    def start_monitor(self):
        """Test mic: open the mic for the level meter only (nothing is recorded or decoded)."""
        if self.state == "idle" and not self.monitor.active:
            self.monitor.start(mics.resolve(self.cfg)[0])

    def stop_monitor(self):
        if self.monitor.active:
            self.monitor.stop()

    @property
    def meter_source(self) -> audio.Recorder | None:
        return self.recorder if self.recorder.active else self.monitor if self.monitor.active else None

    # -- actions: overlay buttons and action keys -------------------------------------
    def do_action(self, action):
        if action == "toggle":
            self.toggle()
        elif action == "start":
            self.pause() if self.recorder.paused else self.start()   # a paused take resumes
        elif action == "stop":
            self.stop()
        elif action == "pause":
            self.pause()
        elif action == "discard":
            self.cancel()
        elif action == "retake":
            self.cancel(quiet=True)
            self.start(cue="retake")
        elif action == "paste_last":
            self.paste_last()
        elif action == "model_sabich":
            self.switch_model(QUICK_MODELS[0])
        elif action == "model_shakshuka":
            self.switch_model(QUICK_MODELS[1])
        elif action == "model_toggle":
            self.toggle_model()
        elif action == "paste_late":
            self.paste_last(self._late_text)
        elif action == "dismiss_no_field":
            self._clear_no_field()
            self._clear_late()
        elif action == "send":
            # While recording: stop, and send once the last text is in. Already stopped and
            # still transcribing (pending): send this take when it lands.
            if self.state == "recording" or (self.state == "busy" and self.pending):
                self._send_take = self._take
                self.stop()

    def paste_last(self, text=""):
        """Paste the last transcription at the cursor (action key, tray, the overlay's Paste), or
        `text` (the overlay's Paste for late words). Not during a take: its own pieces are being
        pasted."""
        if self.state != "idle":
            return
        # After an early Enter the rest of the take went in already: only the words kept out (B-88).
        text = text or self._late_last or self.last_text
        if not text and self.cfg["keep_history"]:
            rows = self.history.recent(1)
            text = rows[0]["text"] if rows else ""
        if not text:
            self._said("No transcription to paste yet.")
            return
        if _in_tm_box(getattr(self, "win", None)):     # into the Notepad, as a take would go (1.032)
            self.win.transcribe.insert_dictation(text)
            return
        self._clear_no_field()
        self._clear_late()
        end = " " if self.cfg["trailing_space"] else ""

        def go():
            # Let the action key (or the click on the overlay) finish first: a paste chord
            # pressed while another key is still down can come out as a different shortcut.
            time.sleep(0.25)
            try:
                self.inserter.insert(text + end, "paste", self.cfg["paste_chord"])
            except Exception:
                log.exception("paste last failed")
        threading.Thread(target=go, daemon=True).start()

    def _check_field(self):
        """detect_no_field: after a pasted take, ask AT-SPI (off the GUI thread) whether a text
        field had focus; hebrish.focus says why only a definite "no" prompts."""
        from .. import focus

        def ask():
            if focus.text_target() is False:
                self.sig.no_field.emit()
        threading.Thread(target=ask, daemon=True).start()

    def _show_no_field(self):
        if self.state != "idle" or not self.last_text or self._late_text:
            return
        # The whole take on the clipboard too, so Ctrl+V works wherever the user clicks next.
        self._copy_take(self.last_text)
        self._no_field = True
        self._overlay_push()
        QTimer.singleShot(NO_FIELD_S * 1000, self._clear_no_field)

    def _clear_no_field(self):
        if self._no_field:
            self._no_field = False
            self._overlay_push()

    # -- Enter guard (1.007) ----------------------------------------------------------
    def _send_pressed(self, held: bool) -> bool:
        """The user's send key (key thread). Takes still to finish keep their remaining words
        out of whatever the Enter just sent; held (hold mode), the Enter waits for them. Returns
        False to let a held key through when nothing is waiting for it."""
        typed, self._typed = self._typed, False   # Press Enter after silence: this Enter sent what was typed
        stopping = (self.cfg["enter_stops"] and typed and self.state == "recording" and self.cfg["out_cursor"]
                    and not self.recorder.paused)
        if stopping:
            # Enter stops recording (R-2026-11-02-3): text of this take was pasted and the user sent
            # it, so the take is over. Its words still to come are kept out of the next message now
            # (enter_guard), not only from the stop, which runs on the GUI thread a moment later.
            # Held (hold mode, 1.030): the Enter waits for those words instead, then goes.
            log.info("send key while recording: stopping take %d", self._take)
            with self._guard:
                self._stopped_by_send = True
                if held:
                    self._enter_held = True
                    self._unfinished.add(self._take)    # before stop(): an earlier take finishing can't replay it
                elif self.cfg["enter_guard"] != "off":
                    self._diverted.add(self._take)
            self.sig.stop.emit()
            if held:
                log.info("send key held until the last words of take %d are in", self._take)
                return True
        if self.cfg["enter_guard"] == "off" or not self.cfg["out_cursor"]:
            return False if held else None
        with self._guard:
            if held and self._unfinished:
                self._enter_held = True
                log.info("send key held until the last words are in")
                return True
            if self._unfinished:
                self._diverted |= self._unfinished
                log.info("send key before the last words: keeping take(s) %s", sorted(self._unfinished))
        return False if held else None

    def _rec_hold(self) -> bool:
        """Hold the send key while recording, too (1.030; GUI thread, from set_state and every live
        tick): with Enter stops recording, an Enter pressed mid-take is otherwise sent at once,
        before the words still being decoded. Only while it can matter: hold mode, Paste output,
        Insert as you go, Enter stops recording."""
        if not (self.cfg["enter_guard"] == "hold" and self.cfg["out_cursor"] and self.cfg["enter_stops"]
                and self.cfg["live_insert_s"] and self.state == "recording"):
            return False
        return self.hotkeys.hold_send(True, max_s=REC_HOLD_S)

    def _end_rec_hold(self):
        """The recording ended without a stop that holds on (discard, retake, the hold mode off):
        let go of the keyboard unless a stopped take's words or a held Enter still need it."""
        with self._guard:
            if not self._unfinished and not self._enter_held and not self._hold_timer and self.hotkeys.holding:
                self.hotkeys.hold_send(False)

    def _hold_send(self):
        """After Stop, in hold mode: the key source holds the send key until _finish_take."""
        if self.cfg["enter_guard"] != "hold" or not self.cfg["out_cursor"]:
            return
        if self.hotkeys.hold_send(True) and not self._hold_timer:
            self._hold_timer = threading.Timer(ENTER_HOLD_S, self._hold_timeout)
            self._hold_timer.daemon = True
            self._hold_timer.start()

    def _release_hold(self, replay: bool):
        """End the hold (call with self._guard held); replay a held Enter now if asked."""
        if self._hold_timer:
            self._hold_timer.cancel()
            self._hold_timer = None
        self.hotkeys.hold_send(False)
        held, self._enter_held = self._enter_held, False
        if held and replay:
            threading.Thread(target=self._replay_enter, daemon=True).start()

    def _replay_enter(self):
        time.sleep(0.15)          # let the target app take the paste before the Enter
        try:
            self.inserter.press(self.cfg["send_chord"] or "enter", **_target_kw(self, self._take))   # the key that was held
        except Exception:
            log.exception("replaying the held Enter failed")

    def _hold_timeout(self):
        """ENTER_HOLD_S passed with words still to come: the held Enter goes now, and those
        words are kept for Paste."""
        with self._guard:
            self._hold_timer = None
            if self._enter_held:
                self._diverted |= self._unfinished
                log.info("Enter hold timed out: sending, keeping take(s) %s", sorted(self._unfinished))
            self._release_hold(replay=True)

    def _out(self, job, text):
        """A piece leaving the app (decode thread): kept back if the Enter guard diverted its take."""
        with self._guard:
            late = job in self._diverted
            if self.cfg.get("maintainer_mode") and job in self._maint:
                self._maint[job]["pasted"].append({"text": text, "late": late})
            if late:
                self._late.setdefault(job, []).append(text)
                return
        if self._insert(text, job) and job == self._take and text.strip():
            self._typed = True

    def _auto_enter(self, job, heard):
        """Press Enter after silence (decode thread, after the pieces queued before it are pasted).
        heard: the silence clock's last speech when the Enter was queued; speech since then (or a
        pause, a stop, an Enter already sent) cancels it."""
        with self._guard:
            if (not self.cfg["auto_enter"] or not self._typed or job != self._take
                    or self.state != "recording" or self.recorder.paused or self._silence.heard != heard
                    or job in self._diverted or self._enter_held or _in_tm_box(getattr(self, "win", None))):
                return
            self._typed = False
        time.sleep(0.15)          # let the target app take the paste before the Enter
        try:
            self.inserter.press(self.cfg["send_chord"] or "enter", **_target_kw(self, job))
            log.info("pressed %r after silence", self.cfg["send_chord"] or "enter")
        except Exception:
            log.exception("Enter after silence failed")

    def _auto_enter_tick(self, buf, total) -> bool:
        """Press Enter after silence, from _live_tick (GUI thread). Once the take has been silent
        for auto_enter_s with text to send: hand any speech not yet decoded to the worker, then
        an Enter marker that runs after it. Returns True when it took the unconsumed audio."""
        silence = self._silence.update(buf, total, auto_enter.speech_frames)
        delay = min(auto_enter.MAX_S, max(auto_enter.MIN_S, self.cfg["auto_enter_s"] or auto_enter.DEFAULT_S))
        untyped = self._silence.untyped(buf, total)
        if not self._silence.due(delay, silence, self._typed or untyped):
            return False
        log.info("%.1f s of silence: Enter after the text so far", silence)
        if untyped:
            self._jobs.put((self._take, self.recorder.consume(len(buf)), False, silence))
        self._jobs.put((self._take, None, False, self._silence.heard))
        return untyped

    def _finish_take(self, job):
        """The decoder is done with a stopped take (decode thread)."""
        getattr(self, "_take_info", {}).pop(job, None)
        with self._guard:
            self._unfinished.discard(job)
            late = "".join(self._late.pop(job, [])).strip() if job in self._diverted else ""
            self._diverted.discard(job)
            if not self._unfinished and (self.hotkeys.holding or self._enter_held):
                self._release_hold(replay=True)
        if late:
            self.sig.late.emit(late)

    def _show_late(self, text):
        log.info("kept %d chars after an early Enter", len(text))
        self._clear_no_field()
        self._late_text = self._late_last = text
        self._copy_take(text)
        self.win.status("Enter was pressed before the last words were in, so they weren't pasted. "
                        "They're on the clipboard, and Paste on the overlay puts them where the cursor is.")
        self._overlay_push()
        QTimer.singleShot(NO_FIELD_S * 1000, lambda t=text: self._late_text == t and self._clear_late())

    def _clear_late(self):
        if self._late_text:
            self._late_text = ""
            self._overlay_push()

    def overlay_changed(self):
        self._overlay_push()

    def _overlay_push(self):
        st = "done" if self._overlay_done else ("idle" if self.loading else self.state)
        if self._late_text and st == "idle":
            st = "late"
        elif self._no_field and st == "idle":
            st = "nofield"
        show = self.cfg["overlay"]
        self.overlay.send({
            # "No text field" shows even with the overlay off: it is the only place for Paste
            # that doesn't take the keyboard focus from the field the user clicks into.
            # "finishing" (1.029): only from Stop until the last words are in (the spinner, then the
            # check), so it's clear when Enter would still be too early.
            "visible": (show == "always" or (show == "active" and st != "idle")
                        or (show == "finishing" and st in ("busy", "done")) or st in ("nofield", "late")),
            "state": st, "paused": self.recorder.paused,
            "seconds": round(self.recorder.seconds, 1), "level": round(self.recorder.level, 3),
            "opacity": self.cfg["overlay_opacity"], "pos": self.cfg["overlay_pos"],
            "draft": self._draft if st == "recording" and self.cfg.get("live_draft") else ""})

    def _overlay_clear_done(self):
        self._overlay_done = False
        self._overlay_push()

    def stop(self):
        if self.state != "recording":
            return
        samples = self.recorder.stop()
        self._stops.append((time.monotonic(), self._take_info.get(self._take)))
        self.pending += 1
        with self._guard:
            self._unfinished.add(self._take)
            by_send, self._stopped_by_send = self._stopped_by_send, False
            held = self._enter_held
        if not by_send or held:           # stopped by the send key: that Enter has gone, unless held
            self._hold_send()
        self.cue("transcribing")
        self.set_state("busy")
        self._jobs.put((self._take, samples, True, None))

    def _silence_guard(self):
        """Warn once per take when SILENCE_GUARD_S of recorded input never rose above
        SILENCE_GUARD_DB: the mic is muted or dead and nothing is reaching the model. The take
        keeps recording; the user decides. Paused time doesn't count (recorder.seconds)."""
        r = self.recorder
        if (self._silence_warned or self.state != "recording" or r.paused
                or r.seconds < SILENCE_GUARD_S or audio.db(r.loudest) > SILENCE_GUARD_DB):
            return
        self._silence_warned = True
        log.warning("silence guard: %.1f s recorded, loudest peak %.1f dBFS", r.seconds, audio.db(r.loudest))
        self.notify("No sound from the microphone",
                    f"{int(r.seconds)} seconds recorded and all of it silent: nothing has reached the model. "
                    "Check the microphone isn't muted or unplugged, or choose another in Settings.", warn=True)
        self.win.status("No sound from the microphone: check it isn't muted.")

    def _live_tick(self):
        """Live insertion: hand the take to the decoder in pieces, cut at a pause."""
        if self.state == "recording" and self.recorder.full:
            self.stop()
            self.notify("Dictation stopped", f"Reached the {audio.DICTATION_MAX_S // 60}-minute limit.")
            return
        self._silence_guard()
        self._rec_hold()                  # renew the grab, and take keyboards left out (1.030)
        interval = self.cfg["live_insert_s"]
        if not interval or self.state != "recording" or self.recorder.paused:
            return
        buf, total = self.recorder.tail()
        if self.cfg["auto_enter"] and self.cfg["out_cursor"] and self._auto_enter_tick(buf, total):
            return
        if self._take_streaming(self._take):
            # Shakshuka (and the Hebrew model): everything recorded so far goes to the stream; whole words come back.
            if len(buf):
                self._jobs.put((self._take, self.recorder.consume(len(buf)), False, None))
            return
        cut = live_split(buf, interval, first=len(buf) == total)   # nothing consumed yet: the take's first piece
        if cut:
            self._jobs.put((self._take, self.recorder.consume(cut[0]), False, cut[1]))
            self._clear_draft()
        elif (self.cfg.get("live_draft") and not self._draft_busy and self._jobs.empty()
              and len(buf) >= LIVE_DRAFT_MIN_S * audio.SAMPLE_RATE):
            # I-4: never queue passes up; skip the tick while one is running or a piece is waiting.
            # Past LIVE_DRAFT_MAX_S only the newest audio is redrafted (the cut comes at a pause).
            self._draft_busy = True
            self._jobs.put((self._take, buf[-LIVE_DRAFT_MAX_S * audio.SAMPLE_RATE:], "draft", self._draft_gen))

    def _clear_draft(self):
        self._draft_gen += 1
        if self._draft:
            self._draft = ""
            self._overlay_push()

    def _on_draft(self, job, text, gen):
        if job == self._take and gen == self._draft_gen and self.state == "recording" and text != self._draft:
            self._draft = text
            self._overlay_push()

    def _worker(self):
        take, parts, stream, heard_audio, held, ctx = None, [], None, [], False, None
        fresh = False         # an Enter after silence was just pressed: the next text starts a new message
        out = str             # how text leaves the app: as is, or ALL CAPS (read once per take)
        fix = str             # the personal dictionary (read once per take)
        nostop = False        # B-105: no full stop at the end of the take (read once per take)
        eng = self.engine     # the take's model: the main one, or the Hebrew one (take_language)
        hebrew = False        # the take is decoded by the Hebrew model: English-only steps are skipped
        while True:
            job, samples, final, pause = self._jobs.get()
            if isinstance(final, str):        # "draft" (I-4): a pass over the open phrase, nothing pasted
                try:
                    if job == self._take and job not in self._dropped and pause == self._draft_gen:
                        t0 = time.monotonic()
                        text = draft_text(_take_engine(self, job).transcribe(samples, record=False))
                        log.debug("draft pass: %.1f s of audio in %.2f s", len(samples) / audio.SAMPLE_RATE,
                                  time.monotonic() - t0)
                        self.sig.draft.emit(job, fix(text) if job == take else text, pause)
                except Exception:
                    log.exception("live draft pass failed")
                finally:
                    self._draft_busy = False
                continue
            if samples is None:
                # Press Enter after silence (_auto_enter_tick): the take's pieces before it are in.
                # A full stop held back at the last seam goes out first, and what follows is
                # decoded without that piece as context: it starts the next message.
                if job == take and job not in self._dropped:
                    if nostop and held == ".":    # B-105: the message ends here, without it
                        held = ""
                    if held and parts:
                        parts[-1] += held
                        self._show(out(held))
                        if self._typed:       # not after the user's own Enter: "." alone would be sent
                            self._out(job, out(held))
                    held, gap, ctx, fresh = "", False, None, True
                    self._auto_enter(job, pause)
                continue
            if job != take:
                take, parts, stream, heard_audio, held, ctx = job, [], None, [], "", None
                fresh, gap = False, False
                # 1.047: the usual speech level on this mic, for pieces before the take's first text
                # (engine.faint_level); learnt from every piece that gives text, saved at the take's end
                mic = getattr(self, "_mic_key", "default")
                levels = load_json(LEVELS_PATH, {}) or {}
                usual = levels.get(mic)
                eng, hebrew = _take_engine(self, job), _take_lang(self, job) == "he"
                if hebrew and not self._he_ready.wait(HE_LOAD_WAIT_S):
                    log.warning("Hebrew model still loading after %d s", HE_LOAD_WAIT_S)
                if job not in self._dropped:
                    self.sig.take_began.emit()
                # ALL CAPS (0.7.2, Daniel 2026-10-22, "just for fun"): applied only to what is pasted
                # and shown in the text box, so the seam and release rules still see case, and
                # History (which can become training data) keeps the normal case.
                out = str.upper if self.cfg["all_caps"] else str
                nostop = bool(self.cfg.get("no_final_stop"))
                disfluency.PHANTOMS = bool(self.cfg.get("phantom_filter", True))
                # Personal dictionary (0.8.0; ../shared/personal-dictionary.md): applied to each piece
                # after the seam rules, before ALL CAPS. Unlike ALL CAPS it reaches History, which
                # holds what was meant.
                try:
                    fix = dictionary.compile(dictionary.load())
                except Exception:
                    log.exception("couldn't read the personal dictionary")
                    fix = str
                if self.cfg.get("maintainer_mode") and job not in self._dropped:
                    with self._guard:
                        self._maint[job] = {"pieces": [], "pasted": []}
            start_s = sum(len(a) for a in heard_audio) / audio.SAMPLE_RATE
            heard_audio.append(samples)
            mlog = self._maint.get(job)
            t0, held_in, ctx_used = time.monotonic(), held, ctx is not None
            whole_take = (lambda: np.concatenate(heard_audio)) if final else None
            try:
                live = job not in self._dropped
                if live and eng.streaming and (stream or not final):
                    # Shakshuka with live insertion: pieces are whole words that continue the
                    # text exactly (they carry their own spaces), so nothing is added between them.
                    stream = stream or eng.live(self.cfg["stream_release"])
                    text = stream.finish(samples) if final else stream.feed(samples)
                    if mlog is not None:
                        mlog["pieces"].append({"start_s": round(start_s, 3), "len_s": round(len(samples) / audio.SAMPLE_RATE, 3),
                                               "pause_s": pause, "raw": text, "decode_s": round(time.monotonic() - t0, 3)})
                    space = " " if final and self.cfg["trailing_space"] else ""
                    if text and final and nostop:
                        text = drop_final_stop(text)
                    if text:
                        # Hebrew: no chop (its fillers are English, and its repeat rule would eat
                        # Hebrew doubling, "מאוד מאוד", "לאט לאט"); the dictionary still applies
                        text = fix(text if hebrew else disfluency.chop(text, "".join(parts[-1:])))   # whole words with their own spaces; stream.sent keeps the raw text
                        parts.append(text)
                        typed = text.lstrip() if fresh else text   # no leading space in a new message
                        fresh = False
                        self._show(out(typed))
                        self._out(job, out(typed + space))
                    elif space and parts and not stream.sent.endswith(" ") and self.cfg["out_cursor"]:
                        # the last words went out at a pause, without the space after them
                        self._out(job, out(space))
                    if final and live and parts and job == self._send_take and self._sends(job):
                        self._send(job)
                    if final:
                        whole = "".join(parts).strip()
                        heard = whole or len(samples) < audio.SAMPLE_RATE // 2
                        self.sig.transcribed.emit(whole, None if heard else NO_SPEECH, self._maint_end(job, whole_take()))
                    continue
                # 0.7.6: each piece is decoded after the end of the one before it (engine.CONTEXT_S),
                # unless that one was cut without a pause (a forced cut may split a word)
                ref = _before(heard_audio, REF_S * audio.SAMPLE_RATE)
                text, stop = (eng.transcribe_after(samples, ctx, vad=self.cfg["vad"], ref=ref,
                                                   usual=None if parts else usual)
                              if live else ("", None))
                raw, decode_s = text, time.monotonic() - t0
                if raw and not hebrew:
                    usual = engine.usual_update(usual, samples)
                if final:
                    log.info("last piece: %.1f s of audio, %d words", len(samples) / audio.SAMPLE_RATE,
                             len(text.split()))
                # 1.001: fillers out first, 1.007 repeats too (../shared/disfluencies.md); the piece
                # before (its held full stop back on) catches a repeat across the seam
                if not hebrew:
                    text = disfluency.chop(text, parts[-1] + held if parts else "")
                ctx = samples if pause else None
                end = " " if self.cfg["trailing_space"] else ""
                lead = ""
                if text and parts and (held or gap):
                    # 1.018 (R-2026-11-02-4): the previous piece's sentence mark (held) or the space
                    # after it (gap) was held back; engine.seam_join decides what goes between
                    lead, text, add = seam_join(text, parts[-1], held, stop)
                    if add:
                        parts[-1] += add
                elif held and final:
                    mark = "" if nostop and held == "." else held    # B-105
                    lead, parts[-1] = mark + end, parts[-1] + mark
                    if lead:
                        self._show(out(lead))
                        self._out(job, out(lead))
                elif gap and final and end:
                    self._show(out(end))
                    self._out(job, out(end))
                if text:
                    fresh = False
                    held = "" if final else held_mark(text, pause)
                    text = fix(text[:-1] if held else text)
                    if final and nostop:
                        text = drop_final_stop(text)
                    parts.append(text)
                    self._show(out(lead + text))
                    self._out(job, out(lead + text + (end if final else "")))
                    gap = not final and not held
                if mlog is not None:
                    mlog["pieces"].append({
                        "start_s": round(start_s, 3), "len_s": round(len(samples) / audio.SAMPLE_RATE, 3),
                        "pause_s": None if final else pause, "context": ctx_used, "stop": stop, "raw": raw,
                        "text": text, "lead": lead, "held_in": held_in, "held_out": held, "decode_s": round(decode_s, 3)})
                if final and live and parts and job == self._send_take and self._sends(job):
                    self._send(job)
                if final and usual and usual != levels.get(mic):
                    try:
                        save_json(LEVELS_PATH, {**levels, mic: usual})
                    except OSError:
                        log.exception("couldn't save the usual speech level")
                if final:
                    heard = parts or len(samples) < audio.SAMPLE_RATE // 2 or not live
                    self.sig.transcribed.emit(" ".join(parts), None if heard else NO_SPEECH, self._maint_end(job, whole_take()))
            except Exception as e:
                if final:
                    with self._guard:
                        self._maint.pop(job, None)
                    self.sig.transcribed.emit("".join(parts).strip() if stream else " ".join(parts), e, None)
                else:
                    log.exception("live piece failed")
            finally:
                if final:
                    self._finish_take(job)

    # -- Maintainer mode (R-2026-11-02-2) ---------------------------------------------
    def _maint_end(self, job, samples):
        """The take's last piece is decoded (decode thread): file its seam log under id(samples),
        which _done receives with the text. Returns samples."""
        with self._guard:
            rec = self._maint.pop(job, None)
            if rec is not None and samples is not None:
                self._maint_ready[id(samples)] = rec
        return samples

    def _maint_save(self, rid, samples):
        """After the take's History row exists (GUI thread): audio and seam log to maintainer/."""
        with self._guard:
            rec = self._maint_ready.pop(id(samples), None) if samples is not None else None
        if rec is None or not rid or not self.cfg["maintainer_mode"]:
            return
        try:
            rec["decode"] = self._decode_info("dictate")
            maintainer.save(rid, samples, rec)
            maintainer.prune(self.cfg["maintainer_keep_days"] or maintainer.KEEP_DAYS,
                             self.cfg["maintainer_max_gb"] or maintainer.MAX_GB)
        except Exception:
            log.exception("maintainer mode: couldn't save take %s", rid)

    def _show(self, text):
        """A piece for the Dictate tab's text box, when that output is on (decode thread)."""
        if self.cfg["out_window"]:
            self.sig.piece.emit(text)

    def _insert(self, text, job=None) -> bool:
        """A piece out of the app (decode thread): pasted at the cursor, or, with only the
        clipboard on, copied. The window is [_show]'s; the whole take's copy is [_done]'s.
        True when it was pasted at the cursor."""
        if _in_tm_box(getattr(self, "win", None)):
            # On the Transcription tab, Voice Typing writes into its Notepad (1.032, 2026-11-12,
            # Daniel: "if you're in this mode, then that's where it goes"). 1.012 to 1.031 kept the
            # take out of the box and put it only on the clipboard and in History, so dictating
            # there looked like it did nothing. Never pasted at the system cursor: with the
            # Hebrish window focused, a paste chord would land in whichever widget has focus.
            # The pieces are collected here and _done puts the take in the Notepad in one go.
            self._kept_out_of_tm = True
            if not isinstance(self.__dict__.get("_tm_pieces"), list):
                self._tm_pieces = []
            self._tm_pieces.append(text)
            log.info("piece for the Notepad: focus is on the Transcription tab")
        elif self.cfg["out_cursor"]:
            wait = PASTE_GAP_S - (time.monotonic() - self._pasted_at)
            if wait > 0:
                time.sleep(wait)
            self.inserter.insert(text, "paste", self.cfg["paste_chord"], **_target_kw(self, job))
            self._pasted_at = time.monotonic()
            log.info("pasted %d chars", len(text))
            return True
        elif self.cfg["out_clipboard"]:
            self.inserter.insert(text, "clipboard", self.cfg["paste_chord"])
        return False

    def _copy_whole(self, whole):
        """The whole take to the clipboard (out_clipboard), unless an early Enter kept its last words
        back: _show_late has put those on the clipboard, and the start of the take was already sent.
        The worker emits the late words just after the transcript, so they are set by now; this
        timer used to copy the whole take over them 600 ms later (1.029)."""
        late = self._late_last.strip()
        if late and whole.rstrip().endswith(late):
            return
        self._copy_take(whole)

    def _copy_take(self, text):
        try:
            copy_to_clipboard(text)
        except Exception:
            log.exception("couldn't copy the take")

    def _sends(self, job) -> bool:
        """Stop and send presses send_chord after this take: not if the user already sent."""
        with self._guard:
            return (self.cfg["out_cursor"] and job not in self._diverted and not self._enter_held
                    and not _in_tm_box(getattr(self, "win", None)))

    def _send(self, job=None):
        """Stop and send: press send_chord after the take's last paste (decode thread)."""
        time.sleep(0.15)          # let the target app take the paste before the Enter
        try:
            self.inserter.press(self.cfg["send_chord"], **_target_kw(self, job))
        except Exception:
            log.exception("send chord %r failed", self.cfg["send_chord"])

    def _feedback(self, event):
        """A cue after a take, which may play while the next take records: keep it off that take."""
        played = self.cue(event)
        if self.state == "recording":
            self.recorder.mute(played + CUE_MARGIN_S)

    def _done(self, text, err, samples=None):
        log.info("transcript %r err=%r", text, err)
        stopped_at, tinfo = self._stops.popleft() if self._stops else (0.0, None)
        self.pending = max(0, self.pending - 1)
        if err == NO_SPEECH:
            self._feedback("no_speech")
            self.win.status("No speech heard, so nothing was inserted. (Voice detection is on the Voice Typing tab.)")
            self.emit("take", {"text": None, "error": "no_speech"})
        elif err:
            self._feedback("failed")
            self.notify("Transcription failed", str(err))
            self.emit("take", {"text": None, "error": str(err)})
        elif text:
            if stopped_at:
                self.latencies.append(time.monotonic() - stopped_at)
            if self.state != "recording":          # "Inserted" for a moment, unless the next take is on
                self._overlay_done = True
                QTimer.singleShot(1100, self._overlay_clear_done)
            if self._kept_out_of_tm:
                self._kept_out_of_tm = False
                pieces, self._tm_pieces = self.__dict__.get("_tm_pieces") or [], []
                self.win.transcribe.insert_dictation("".join(pieces) or
                                                     (text.upper() if self.cfg["all_caps"] else text))
            if self.cfg["out_clipboard"]:
                # The whole take, not just its last piece (1.000). After a paste, wait for the
                # target app to read the clipboard first, or it would paste the whole take.
                whole = text.upper() if self.cfg["all_caps"] else text
                QTimer.singleShot(CLIPBOARD_AFTER_PASTE_MS if self.cfg["out_cursor"] else 0,
                                  lambda: self._copy_whole(whole))
                if not self.cfg["out_cursor"]:
                    self._feedback("copied")
            self.last_text = text.upper() if self.cfg["all_caps"] else text
            if self.cfg["out_cursor"] and self.cfg["detect_no_field"]:
                self._check_field()
            rid = self.remember(text, samples, lang=tinfo)
            self._maint_save(rid, samples)
            self.emit("take", {"text": self.last_text, "history_id": rid,
                               "language": tinfo["lang"] if tinfo else None,
                               "seconds": round(len(samples) / audio.SAMPLE_RATE, 2) if samples is not None else None})
        elif samples is not None:
            with self._guard:
                self._maint_ready.pop(id(samples), None)
        if self.state != "recording":
            self.set_state("busy" if self.pending else "idle")
        if self.reload_pending and self.state == "idle":
            self.load_model()
        elif self._he_pending and self.state == "idle":
            self.load_hebrew()

    def _decode_info(self, source: str) -> dict:
        """What produced a transcript, for History's `decode` column (schema 2, 0.7.3): enough to
        tell two takes of the same weights apart when the app's cut and release rules change."""
        m = model_store.current()
        d = {"app": __version__, "engine": m.engine if m else "", "device": getattr(self.engine, "device", "CPU"),
             "threads": self.engine.threads, "vad": self.cfg["vad"], "all_caps": self.cfg["all_caps"]}
        if self.cfg["vad"]:
            d["vad_model"] = "silero" if engine.silero else "energy"
        if source == "dictate":
            d["live_insert_s"] = self.cfg["live_insert_s"]
            if self.engine.streaming:
                d["stream_release"] = self.cfg["stream_release"]
        return d

    def remember(self, text, samples=None, source="dictate", seconds=None, extra=None, lang=None):
        """Add a transcript to the history (when `keep_history`): text only, never audio (0.7.3,
        D-2026-10-22-20); samples only give the take's length. The Transcription tab calls this too, with
        source="file" or "record" (Transcription Mode) and no samples; `extra` is added to the row's
        decode info (the clean-up model, B-40). `lang`: the take's take_language() answer: the row
        names the model that decoded it (the Hebrew one for a Hebrew take) and the decode info
        gets language, wanted, source, method and layout. Returns the row id, or None."""
        if not self.cfg["keep_history"] or not text.strip():
            return None
        cur = model_store.active()
        if lang and lang.get("manifest") is not None:
            cur = (None, lang["manifest"])
        if lang:
            m = lang.get("model")
            extra = {**(extra or {}), "language": lang["lang"], "language_wanted": lang["wanted"],
                     "language_source": lang["source"],
                     **({"layout_method": lang["method"], "layout": lang["layout"]} if lang["source"] == "keyboard" else {}),
                     **({"engine": m.engine, "threads": self.he_engine.threads} if m is not None else {})}
        model = f"{cur[1].model} {cur[1].version}" if cur else ""
        if samples is not None:
            seconds = len(samples) / audio.SAMPLE_RATE
        try:
            rid = self.history.add(text, seconds=seconds, model=model, source=source,
                                   model_rev=cur[1].revision if cur else None,
                                   decode={**self._decode_info(source), **(extra or {})})
        except Exception:
            log.exception("couldn't save the transcript to history")
            return None
        self.win.show_history()
        self.emit("history", {"action": "added", "id": rid, "source": source})
        return rid

    def relayout_history(self, rid: int, text: str):
        """The Transcription tab re-flowed a transcript's paragraphs (B-44): same words, new
        layout, so History shows what the tab shows."""
        try:
            self.history.relayout(rid, text)
        except Exception:
            log.exception("couldn't update the transcript in history")
            return
        self.win.show_history()

    def clear_history(self):
        try:
            self.history.clear()
            maintainer.clear()        # maintainer mode's audio and seam logs go with the history
        except Exception as e:
            log.exception("clearing the history failed")
            self.win.banner(f"Couldn't clear the history: {e}")
        self.win.show_history()
        self.emit("history", {"action": "cleared", "id": None, "source": None})

    def maintain_history(self, manual=False):
        """History upkeep (1.009, B-69: hebrish.history.maintain) in a background thread, about
        daily from the 10-minute check, or from Diagnostics → Tidy now. Only while idle: the first
        run on an older file is a full VACUUM, and a transcript saved meanwhile waits for it."""
        if self.maintaining or (self.state != "idle" or self.pending) and not manual:
            return
        self.maintaining = True

        def go():
            try:
                self.sig.maintained.emit(maintain(self.history.path), None)
            except Exception as e:
                log.exception("history upkeep failed")
                self.sig.maintained.emit(None, e)
        threading.Thread(target=go, daemon=True, name="history-upkeep").start()

    def _history_maintained(self, out, err):
        self.maintaining = False
        if out:
            log.info("history upkeep: %d -> %d bytes in %.2f s%s", out["before"], out["after"],
                     out["seconds"], " (converted to incremental vacuum)" if out["vacuumed"] else "")
        self.win.history_maintained(out, err)

    def emit(self, event: str, data: dict):
        """An event for the local API's GET /v1/app/events streams (B-108); nothing without the API."""
        api = getattr(self, "api", None)      # tests build Controllers without __init__
        if api is not None:
            api.publish(event, data)

    def set_state(self, state):
        log.info("state %s -> %s", self.state, state)
        changed = state != self.state
        self.state = state
        if changed:
            self.emit("state", {"state": state, "paused": False})
        self._update_tray()
        self.win.update_state()
        for t in (self._level_timer, self._live_timer):
            t.start() if state == "recording" else t.stop()
        if state != "recording":
            self._clear_draft()
        if state == "recording":
            self._rec_hold()
        else:
            self._end_rec_hold()
        self._overlay_push()

    # -- input language (Hebrew switching, 2026-11-16) ----------------------------------
    def hebrew_install(self):
        """(Model, (folder, Manifest)) of the installed Hebrew model, or (Model or None, None)."""
        m = model_store.language_model("he")
        return m, (model_store.active(m.id) if m else None)

    def take_language(self, detect=None) -> dict:
        """Decide a take's language once, as it starts. input_language "en" / "he" is the user's
        toggle; "auto" asks keyboard_layout (unknown counts as English). Hebrew is decoded by the
        Hebrew model only when it is installed; otherwise the main model, and a hint says why.
        Returns {lang (what decodes it: he | en), wanted, source (manual | keyboard), method,
        layout, engine (None = the main one), model, manifest, missing}."""
        setting = self.cfg.get("input_language") or "auto"
        if setting in ("en", "he"):
            wanted, source, method, layout = setting, "manual", "", ""
        else:
            d = (detect or keyboard_layout.detect)()
            wanted, source, method, layout = ("he" if d.lang == "he" else "en"), "keyboard", d.method, d.layout
        info = {"lang": "en", "wanted": wanted, "source": source, "method": method, "layout": layout,
                "engine": None, "model": None, "manifest": None, "missing": False, "streaming": None}
        if wanted == "he":
            m, cur = self.hebrew_install()
            if cur is not None:
                if self.he_engine.loaded_dir != cur[0] and not self._he_loading:
                    self.load_hebrew()          # not preloaded (just downloaded, or a failed load): now
            if cur is not None and (self._he_loading or self.he_engine.loaded_dir == cur[0]):
                info.update(lang="he", engine=self.he_engine, model=m, manifest=cur[1],
                            streaming=m.engine == "sherpa_online_transducer")
            elif cur is None:
                info["missing"] = m is not None
            else:
                log.warning("Hebrew model installed but not loaded (deferred or failed): main model")
        log.info("take language: %s (wanted %s, %s%s)", info["lang"], wanted, source,
                 f" via {method}: {layout or 'unknown'}" if source == "keyboard" else "")
        self.last_lang = info
        win = getattr(self, "win", None)
        if win is not None and hasattr(win, "show_language"):
            win.show_language(info)
        return info

    def _take_streaming(self, job) -> bool:
        info = self._take_info.get(job) or {}
        if info.get("streaming") is not None:
            return info["streaming"]
        return _take_engine(self, job).streaming

    def set_input_language(self, value: str):
        """Settings, the Dictate tab's toggle and the local API: auto | en | he."""
        if value not in INPUT_LANGUAGES:
            raise ValueError(f"input_language must be one of {', '.join(INPUT_LANGUAGES)}")
        if value != self.cfg["input_language"]:
            self.cfg.set("input_language", value)
            self.load_hebrew()
        win = getattr(self, "win", None)
        if win is not None and hasattr(win, "sync_language"):
            win.sync_language()

    def load_hebrew(self):
        """Load the Hebrew model beside the main one when it is installed and input_language isn't
        "en"; unload it otherwise (about 300 MB of memory). Deferred while a take is in flight: a
        Hebrew take's stream belongs to the loaded recognizer."""
        if self.state != "idle" and (self._take_info or self.state == "recording"):
            self._he_pending = True
            return
        self._he_pending = False
        m, cur = self.hebrew_install()
        if cur is None or self.cfg["input_language"] == "en":
            if self.he_engine.loaded_dir is not None:
                self.he_engine.unload()
                log.info("Hebrew model unloaded")
            return
        if self._he_loading or self.he_engine.loaded_dir == cur[0]:
            return
        self._he_loading = True
        self._he_ready.clear()
        opts = m.engine_options or {}

        def work():
            try:
                self.he_engine.load(cur[0], threads(self.cfg), int(opts.get("feature_dim") or m.feature_dim),
                                    streaming=m.engine == "sherpa_online_transducer",
                                    model_type=opts.get("model_type", ""))
                log.info("Hebrew model %s loaded in %.1f s", cur[1].full_label, self.he_engine.load_s)
                self.sig.he_loaded.emit(None)
            except Exception as e:
                log.exception("couldn't load the Hebrew model")
                self.sig.he_loaded.emit(e)
            finally:
                self._he_loading = False
                self._he_ready.set()
        threading.Thread(target=work, daemon=True, name="hebrew-load").start()

    def _reload_hebrew(self):
        """A new Hebrew version is on disk: load it (when idle)."""
        if self.state != "idle":
            self._he_pending = True
            return
        self.he_engine.unload()
        self.load_hebrew()

    def _he_loaded(self, err):
        if err:
            self.win.status(f"Couldn't load the Hebrew model: {err}")
        if hasattr(self.win, "sync_language"):
            self.win.sync_language()

    def download_hebrew(self):
        """The Dictate tab's hint and the Models tab's Hebrew section: download it."""
        m = model_store.language_model("he")
        if m and m.available and not self.downloading:
            self.download_model(m.id)

    # -- model ---------------------------------------------------------------------
    def load_model(self):
        """(Re)load the active install. Deferred while a take is in flight."""
        if self.state != "idle":
            self.reload_pending = True
            return
        self.reload_pending = False
        cur = model_store.active()
        if cur is None:
            self.engine.unload()
            self.win.update_model()
            self._update_tray()
            self._redownload_damaged()
            self.load_hebrew()          # no main model yet: the Hebrew one still loads
            return
        self.loading = True
        self.set_state("busy")
        self.win.status(f"Loading {cur[1].full_label}…")
        if self.splash:
            self.splash.set_message(f"Loading {cur[1].full_label}…")

        def work():
            try:
                m = model_store.current()
                self.engine.load(cur[0], threads(self.cfg), m.feature_dim,
                                 streaming=m.engine == "sherpa_online_transducer")
                self.sig.loaded.emit(None)
            except Exception as e:
                self.sig.loaded.emit(e)
        threading.Thread(target=work, daemon=True).start()

    def _redownload_damaged(self):
        """The selected model has an install whose files don't match its manifest (a power cut
        right after a download, 2026-11-26): download it again instead of failing every take."""
        mid = model_store.current_id()
        bad = model_store.damaged(mid)
        if not bad or self.downloading:
            return
        d, m, files = bad[0]
        log.warning("damaged install %s (%s): downloading again", d, ", ".join(files))
        self.win.status(f"{m.full_label} is damaged on disk ({', '.join(files)}); downloading it again…")
        self.notify("Model damaged, downloading again",
                    f"{m.full_label}: {', '.join(files)} is incomplete, probably from a shutdown during the last update.")
        self.pending_download = mid
        self.check_updates(manual=True)

    def _loaded(self, err):
        self.loading = False
        self._close_splash(show=True)
        if err:
            self.notify("Couldn't load the model", str(err))
            self.win.banner(f"Couldn't load the model: {err}")
        else:
            cur = model_store.active()
            self.win.status(f"Loaded {cur[1].full_label}." if cur else "")
        self.set_state("idle")
        self.load_hebrew()

    def select_model(self, mid: str):
        """Switch to another catalogue model. One that isn't on disk yet is downloaded."""
        if self.downloading or mid == model_store.current_id():
            return
        model_store.select(mid)
        self.latest = None
        self.load_model()
        if model_store.active() is None:
            self.pending_download = mid
        self.check_updates(manual=True)
        self.win.update_model()

    def check_updates(self, manual=False):
        self.win.status("Checking for a newer model…")
        mid = model_store.current_id()

        def work():
            try:
                model_store.refresh_catalogue()
                self.sig.checked.emit(model_store.fetch_latest(mid), None, manual)
            except Exception as e:
                self.sig.checked.emit(None, e, manual)
        threading.Thread(target=work, daemon=True).start()

    def _checked(self, latest, err, manual):
        log.info("update check: latest=%s err=%r", latest and latest.debug_label, err)
        if isinstance(err, model_store.NotPublished):     # listed before its first release: not a failure
            self.win.status(f"{err}: coming soon.")
            self.win.update_model()
            return
        if err:
            self.win.status(f"Update check failed: {err}")
            if manual:
                self.notify("Update check failed", str(err))
            return
        state = load_json(STATE_PATH)
        state["last_check"] = time.time()
        save_json(STATE_PATH, state)
        if latest.model != model_store.current_id():     # the user switched model meanwhile
            return
        self.latest = latest
        missing = model_store.active() is None
        if not model_store.needs_update(latest):
            self._said(f"Up to date ({latest.full_label}).", manual)
        elif self.pending_download == latest.model or (self.cfg["auto_update"] and not missing):
            auto = self.pending_download != latest.model      # not asked for: install it quietly
            self.pending_download = None
            self.download(latest, quiet=auto)
        elif missing:
            self._said(f"Ready to download {latest.full_label} ({latest.total_size >> 20} MB).", manual)
        else:
            self.win.status(f"Update available: {latest.full_label}")
            if not manual or not self.win.isVisible():
                self.notify("Model update available", f"{latest.full_label}. Open {APP_NAME} to install it.")
        self.win.update_model()
        self._update_tray()

    def _first_check(self):
        if model_store.active() is None:
            self.win.present_tab("model")      # first run: pick a model, then Download
            self.check_updates(manual=True)
        else:
            self._parakeet_default()
            self._periodic_check()

    def _parakeet_default(self):
        """Once: undo 0.7.0's move of dictation to Shakshuka. Daniel, 2026-10-22, after a day of
        use: Parakeet "gave better performance for the dictation use case" and the default
        "should remain parakeet". Only an install that 0.7.0 ran on (its flag is set) and that
        dictates with a streaming model is moved, to the recommended model (Sabich): downloaded
        in the background first if needed, the current model dictating meanwhile. 0.7.0 didn't
        record whether Shakshuka was its switch or the user's pick, so both move; the
        notification says how to go back. A failed download leaves the flag unset (retried)."""
        state = load_json(STATE_PATH)
        if state.get(PARAKEET_DEFAULT_FLAG):
            return
        rec, cur = model_store.recommended_id(), model_store.current_id()
        m, now = model_store.get_model(rec), model_store.get_model(cur)
        streaming = now is not None and now.engine == "sherpa_online_transducer"
        if not state.get(STREAMING_DEFAULT_FLAG) or not streaming or rec == cur or not m or not m.available:
            state[PARAKEET_DEFAULT_FLAG] = True
            save_json(STATE_PATH, state)
            return
        if model_store.active(rec):
            self._switch_to_default(rec)
        elif not self.downloading:
            self.switch_after_download = (rec, cur)
            self.download_model(rec)

    def _switch_to_default(self, mid: str):
        was = model_store.get_model(model_store.current_id())
        self.use_model(mid)
        state = load_json(STATE_PATH)
        state[PARAKEET_DEFAULT_FLAG] = True
        save_json(STATE_PATH, state)
        name = model_store.get_model(mid).name
        self.notify(f"Dictation is back on {name}",
                    f"{name} is the default for dictation again. {was.name if was else 'The streaming model'} "
                    "stays downloaded: switch back to it in Models if you prefer it.")

    def _periodic_check(self):
        hours, state = self.cfg["update_check_hours"], load_json(STATE_PATH)
        if hours and not self.downloading and time.time() - state.get("last_check", 0) >= hours * 3600:
            self.check_updates()
        if self.cfg["app_update_check"] and time.time() - state.get("app_last_check", 0) >= APP_CHECK_S:
            self.check_app_update()
        if self.history.due():
            self.maintain_history()

    def download(self, manifest, quiet=False):
        """quiet: a background auto-update (Daniel, 2026-11-15: "very quietly and without any
        notification"): no tray message when it finishes or fails, the status line only. A failed
        one is retried at the next check."""
        if self.downloading:
            return
        self._quiet_download = quiet
        self.downloading = cancel = threading.Event()
        self.downloading_id = manifest.model
        self.win.update_model()
        self.emit("model", {"id": manifest.model, "status": "downloading", "error": None})

        def progress(done, total, name):
            state = ("verifying · " if name.startswith("verifying") else
                     "connection lost, retrying · " if name.startswith(model_store.RETRYING) else "")
            self.download_progress = {        # one assignment: the API's HTTP thread reads it whole
                "id": manifest.model, "version": manifest.version, "fraction": round(done / max(1, total), 4),
                "done_mb": done >> 20, "total_mb": total >> 20,
                "phase": "verifying" if name.startswith("verifying") else
                         "retrying" if name.startswith(model_store.RETRYING) else "downloading"}
            self.sig.progress.emit(done / total, f"{state}{done >> 20} / {total >> 20} MB · {done * 100 // total}%")

        def work():
            try:
                model_store.download(manifest, progress, cancel, keep_old=False)
                self.sig.downloaded.emit(manifest, None)
            except Exception as e:
                self.sig.downloaded.emit(manifest, e)
        threading.Thread(target=work, daemon=True).start()

    def _downloaded(self, manifest, err):
        self.downloading = self.downloading_id = self.download_progress = None
        self.emit("model", {"id": manifest.model, "error": str(err) if err else None, "status":
                            "cancelled" if isinstance(err, model_store.Cancelled) else "failed" if err else "installed"})
        quiet, self._quiet_download = self._quiet_download, False
        if err:
            self.switch_after_download = None      # retried at the next start (flag still unset)
        if isinstance(err, model_store.Cancelled):
            self.win.status("Download cancelled. It resumes where it stopped next time.")
        elif err:
            self.win.status(f"Download failed: {err}")
            if not quiet:
                self.notify("Model download failed", str(err))
        else:
            if not quiet:
                self.notify("Model ready", f"{manifest.full_label}. Ready to dictate.")
            self.win.status(f"Installed {manifest.full_label}.")
            if manifest.model == model_store.current_id():
                self.load_model()
            elif any(m.id == manifest.model for m in model_store.language_models()):
                self.load_hebrew() if self.he_engine.loaded_dir is None else self._reload_hebrew()
            elif self.switch_after_download and self.switch_after_download[0] == manifest.model:
                mid, was = self.switch_after_download
                self.switch_after_download = None
                if model_store.current_id() == was:     # the user hasn't picked another meanwhile
                    self._switch_to_default(mid)
        self.win.progress(-1, "")
        if isinstance(err, model_store.Cancelled):
            self.model_queue.clear()             # Cancel download stops the whole bundle
        self._next_queued()
        self.win.update_model()
        self._update_tray()

    def remove_model(self, mid: str) -> bool:
        """Delete every version of a downloaded model: the Models tab's Delete (after it asked)
        and the local API (B-108). Callers refuse the model in use. The Hebrew model is unloaded
        first: Windows can't delete files a loaded model holds. False when files were left."""
        m = model_store.get_model(mid)
        if m.language:
            self.he_engine.unload()
        model_store.remove_model(mid)
        if m.language:
            self.load_hebrew()
        self.win.update_model()
        return not model_store.installed(mid)    # rmtree ignores errors: a file was locked or read-only

    def download_model(self, mid: str):
        """Download a catalogue model without switching to it (the Models tab's buttons)."""
        if self.downloading:
            return
        self.downloading_id = mid
        self.win.status(f"Looking up {model_store.get_model(mid).name}…")

        def work():
            try:
                self.sig.fetched.emit(model_store.fetch_latest(mid), None)
            except Exception as e:
                self.sig.fetched.emit(None, e)
        threading.Thread(target=work, daemon=True).start()

    def _fetched(self, manifest, err):
        if isinstance(err, model_store.NotPublished):     # coming soon (2026-11-10): no error notice
            self.downloading_id = None
            self.win.status(f"{err}: coming soon. Download checks again.")
            self._next_queued()
            self.win.update_model()
        elif err:
            self.downloading_id = None
            self.win.status(f"Couldn't look up the model: {err}")
            self.notify("Model download failed", str(err))
            self._next_queued()
            self.win.update_model()
        elif model_store.needs_update(manifest):
            self.download(manifest)
        else:
            self.downloading_id = None
            self.win.status(f"{manifest.full_label} is already downloaded.")
            self._next_queued()
            self.win.update_model()

    # -- bundles and Update all (B-79, bundles.py) ------------------------------------
    def _next_queued(self):
        """Start the next queued speech model, if nothing is downloading."""
        while self.model_queue and not self.downloading and not self.downloading_id:
            item = self.model_queue.pop(0)
            if isinstance(item, str):
                if model_store.installed(item):
                    continue
                self.download_model(item)
            else:
                self.download(item)

    def _queue_models(self, items):
        for it in items:
            key = it if isinstance(it, str) else it.model
            if key != self.downloading_id and key not in [
                    q if isinstance(q, str) else q.model for q in self.model_queue]:
                self.model_queue.append(it)
        self._next_queued()

    def download_bundle(self, bid: str):
        """Download what bundle `bid` is missing: its add-ons at once (each on its own thread, as
        their Download buttons do), its speech models one after another."""
        from .. import bundles
        b = bundles.get(bid)
        if b is None:
            return
        models, addons = bundles.missing(b)
        if not models and not addons:
            self.win.status(f"{b['name']}: everything is already downloaded.")
            return
        self.win.status(f"Downloading {b['name']}…")
        for a in addons:
            self.download_addon(a)
        self._queue_models(models)
        self.win.update_model()

    def check_all_updates(self, manual=True):
        """Check every downloaded speech model and add-on (bundles.check), not only the one in use."""
        from .. import bundles
        self.win.status("Checking every downloaded model for updates…")

        def work():
            try:
                model_store.refresh_catalogue()
                self.sig.all_checked.emit(bundles.check(), None, manual)
            except Exception as e:
                self.sig.all_checked.emit(None, e, manual)
        threading.Thread(target=work, daemon=True).start()

    def _all_checked(self, ups, err, manual):
        log.info("update check (all): %s err=%r", ups and (len(ups.models), ups.addons, ups.errors), err)
        if err:
            self.updates = None
            self.win.status(f"Update check failed: {err}")
            if manual:
                self.notify("Update check failed", str(err))
            self.win.update_model()
            return
        state = load_json(STATE_PATH)
        state["last_check"] = time.time()
        save_json(STATE_PATH, state)
        self.updates = ups
        cur = model_store.current_id()
        self.latest = next((m for m in ups.models if m.model == cur), self.latest)
        failed = f" Couldn't check {', '.join(i for i, _ in ups.errors)}." if ups.errors else ""
        if not len(ups):
            self._said(f"Everything is up to date.{failed}", manual)
        else:
            self.win.status(f"{len(ups)} update{'s' if len(ups) > 1 else ''} available.{failed}")
        self.win.update_model()
        self._update_tray()

    def update_all(self):
        """Install every update the last check found."""
        ups, self.updates = self.updates, None
        if not ups:
            return
        for a in ups.addons:
            self.download_addon(a)
        self._queue_models(ups.models)
        self.win.update_model()

    def use_model(self, mid: str):
        """Switch to a model that is already downloaded. A language model (the Hebrew line) becomes
        the one its language uses, beside the main model (2026-11-17)."""
        m = model_store.get_model(mid)
        if m is not None and m.language:
            if model_store.active(mid):
                model_store.select_language_model(mid)
                self.load_hebrew()
                self.win.update_model()
            return
        if mid != model_store.current_id() and model_store.active(mid):
            model_store.select(mid)
            self.latest = None
            self.load_model()
            self.win.update_model()

    def switch_model(self, mid: str):
        """The tray's Active model and the model action keys (Daniel, 2026-11-05). Says what
        happened in a notification, because the window is usually hidden. During a take the new
        model loads when the take ends (load_model)."""
        m = model_store.get_model(mid)
        name = m.name if m else mid
        if mid == model_store.current_id():
            self.notify(f"Already using {name}")
        elif not model_store.active(mid):
            self.notify(f"{name} isn't downloaded", "Download it on the Models tab first.")
        else:
            self.use_model(mid)
            self.notify(f"Now using {name}")

    def toggle_model(self):
        a, b = QUICK_MODELS
        self.switch_model(a if model_store.current_id() == b else b)

    def set_models_dir(self, path: str, move: bool):
        """Point the app at another model folder ("" = default), moving the models there first
        when asked. The move runs off the GUI thread: across disks it copies ~660 MB per model."""
        old, new = model_store.ROOT, models_root({"models_dir": path})
        if move and old.is_dir() and old.resolve() != new.resolve():
            self.engine.unload()
            self.he_engine.unload()
            self.set_state("busy")
            self.win.status(f"Moving models to {new}…")

            def work():
                import shutil
                try:
                    new.mkdir(parents=True, exist_ok=True)
                    for d in old.iterdir():
                        if d.is_dir() and not (new / d.name).exists():
                            shutil.move(str(d), new / d.name)
                    self.sig.moved.emit(None)
                except Exception as e:
                    self.sig.moved.emit(e)
            self._moving_to = path
            threading.Thread(target=work, daemon=True).start()
            return
        self.cfg.set("models_dir", path)
        model_store.set_root(new)
        self.apply_vad()
        self.latest = None
        self.load_model()
        self.win.update_model()

    def _moved(self, err):
        self.set_state("idle")
        if err:
            self.win.banner(f"Couldn't move the models: {err}. Still using {model_store.ROOT}.")
            self.load_model()
            return
        self.set_models_dir(self._moving_to, move=False)
        self.win.status(f"Models moved to {model_store.ROOT}.")

    # -- add-ons (Models > Utilities, 2026-10-29) --------------------------------------
    def apply_vad(self):
        """Voice detection uses Silero unless `vad_silero` is off (vad.py): the user's
        `vad_custom_path` when it loads, else the bundled one. A custom file that fails is reported
        (log + status line, `vad_error`) and dictation carries on with the bundled model."""
        sel = vad.select(self.cfg["vad_custom_path"]) if self.cfg["vad_silero"] else vad.Selection(None, False, None)
        self.vad_error = sel.error
        win = getattr(self, "win", None)            # apply_vad also runs before the window exists
        if sel.error and win:
            win.status(f"Custom VAD model not used (bundled one is active): {sel.error}")
        path = sel.path
        if path is None:
            engine.silero = None
        elif engine.silero is None or engine.silero.path != path:
            engine.silero = vad.Silero(path)
        if engine.silero:
            engine.silero.set_level(self.cfg["vad_noise_filter"])
        log.info("voice detection: %s (%s), noise filter %s", "silero" if engine.silero else "energy",
                 "custom " + path.name if sel.custom else "bundled", self.cfg["vad_noise_filter"])
        if win and hasattr(win, "refresh_vad_model"):
            win.refresh_vad_model()

    @staticmethod
    def addon_fetchers() -> dict:
        """Add-on id -> download(on_progress, cancel). Silero VAD is bundled, so it has none; each
        offered clean-up model has its own (they share one llama.cpp runtime)."""
        from .. import cleanup, paragraphs
        out = {paragraphs.MODEL_ID: paragraphs.download}
        for e in cleanup.entries(None):          # clean-up and title models (B-75)
            out[e["id"]] = lambda p, c, a=e["id"]: cleanup.download(a, p, c)
        return out

    def download_addon(self, aid: str):
        """Fetch an add-on (the paragraph model, the clean-up model) off the GUI thread."""
        if aid in self.addon_busy:
            return
        fetch = self.addon_fetchers()[aid]
        cancel = self.addon_busy[aid] = threading.Event()
        self.addon_done[aid] = 0.0

        def work():
            try:
                fetch(lambda d, t, _n: self.sig.addon_progress.emit(aid, d, t), cancel)
                self.sig.addon.emit(aid, None)
            except Exception as e:
                self.sig.addon.emit(aid, e)
        threading.Thread(target=work, daemon=True).start()
        self.win.update_model()

    def _addon_progress(self, aid: str, done, total):
        if aid in self.addon_busy:
            self.addon_done[aid] = done / max(1, total)
            self.win.addon_progress(aid)

    def _addon_done(self, aid: str, err):
        cancelled = self.addon_busy.pop(aid, threading.Event()).is_set()
        self.addon_done.pop(aid, None)
        if err and not cancelled:
            self.win.banner(f"Couldn't download the utility: {err}")
        elif not err:
            self.win.status("Utility downloaded.")
        self.win.transcribe.sync_cleanup()
        self.win.update_model()

    # -- app updates (0.6.2, app_update) ---------------------------------------------
    def check_app_update(self, manual=False):
        if self.app_method == "msix":
            self._app_said(f"The Microsoft Store keeps {APP_NAME} up to date.", manual)
            return
        if self.app_method == "velopack":
            def stage():
                try:
                    self.sig.app_staged.emit(app_update.velopack_stage(), None, manual)
                except Exception as e:
                    self.sig.app_staged.emit(None, e, manual)
            threading.Thread(target=stage, daemon=True, name="app-update").start()
            return

        def work():
            try:
                self.sig.app_checked.emit(app_update.fetch(), None, manual)
            except Exception as e:
                self.sig.app_checked.emit(None, e, manual)
        threading.Thread(target=work, daemon=True, name="app-update").start()

    def _app_checked(self, rel, err, manual):
        log.info("app update check: latest=%s method=%s err=%r", rel and rel.version, self.app_method, err)
        state = load_json(STATE_PATH)
        if err:
            if manual:
                self._app_said(f"Couldn't check for a new {APP_NAME}: {err}")
            return
        state["app_last_check"] = time.time()
        if not app_update.is_newer(rel.version):
            self.app_release = None
            self.win.hide_app_update()
            save_json(STATE_PATH, state)
            self._app_said(f"Up to date: {APP_NAME} {__version__} is the latest.", manual)
            return
        if self.app_installed and not app_update.is_newer(rel.version, self.app_installed):
            save_json(STATE_PATH, state)       # already installed by apt, this copy is the old one
            self._app_said(f"{APP_NAME} {self.app_installed} is installed. Restart {APP_NAME} to use it.", manual)
            return
        self.app_release = rel
        self.win.app_update_status(f"{APP_NAME} {rel.version} is available (you have {__version__}).")
        # Not nagging: a version the user dismissed stays hidden until a newer one (or a manual
        # check), and the tray notification comes once per version.
        if manual or state.get("app_dismissed") != rel.version:
            self.win.show_app_update(rel, self.app_method)
        if manual:
            self.win.present_tab()
        if not manual and state.get("app_notified") != rel.version and state.get("app_dismissed") != rel.version:
            state["app_notified"] = rel.version
            self.notify(f"{APP_NAME} {rel.version} is available", "Open the window to update."
                        if self.app_method == "apt" else f"See the {APP_NAME} window for how to get it.")
        save_json(STATE_PATH, state)

    def _app_staged(self, version, err, manual):
        """Velopack (Windows installer, 1.041): a newer version is downloaded and installs itself at
        the next start, so there is nothing for the user to do. One quiet notification per version;
        a check from the menu also offers to restart now."""
        log.info("app update (velopack): staged=%s err=%r", version, err)
        if err:
            if manual:
                self._app_said(f"Couldn't check for a new {APP_NAME}: {err}")
            return
        state = load_json(STATE_PATH)
        state["app_last_check"] = time.time()
        save_json(STATE_PATH, state)
        if not version or not app_update.is_newer(version):
            self._app_said(f"Up to date: {APP_NAME} {__version__} is the latest.", manual)
            return
        self.app_installed = version
        msg = f"{APP_NAME} {version} is downloaded and installs itself the next time {APP_NAME} starts."
        self.win.app_update_status(msg)
        self._update_tray()
        if manual and self.state == "idle":
            if self.win.ask_restart(msg):
                self.restart()
            return
        if state.get("app_notified") != version:
            state["app_notified"] = version
            save_json(STATE_PATH, state)
            self.notify(f"{APP_NAME} {version} is ready", f"It installs itself the next time {APP_NAME} starts.")

    def _said(self, text, manual=True):
        """A result the user asked for: in the window's status line, and as a notification when
        the window is hidden (asked from the tray or an action key), where the status can't be seen."""
        self.win.status(text)
        if manual and not self.win.isVisible():
            self.notify(APP_NAME, text)

    def _app_said(self, text, manual=True):
        """A check's result: in Settings → App updates, and as a notification when the check was
        asked for from the tray (window hidden)."""
        self.win.app_update_status(text)
        if manual and not self.win.isVisible():
            self.notify(APP_NAME, text)

    def dismiss_app_update(self):
        if self.app_release:
            state = load_json(STATE_PATH)
            state["app_dismissed"] = self.app_release.version
            save_json(STATE_PATH, state)
        self.win.hide_app_update()

    def app_update_action(self):
        """The update bar's button: apt upgrades in place, else the download page."""
        rel = self.app_release
        if rel is None or self.app_updating:
            return
        if self.app_method != "apt":
            QDesktopServices.openUrl(QUrl(app_update.download_page(self.app_method)))
            return
        self.app_updating = True
        self.win.show_app_update(rel, self.app_method, busy=True)

        def work():
            try:
                self.sig.app_updated.emit(*app_update.run_apt_upgrade(rel.version))
            except Exception as e:
                self.sig.app_updated.emit(False, str(e))
        threading.Thread(target=work, daemon=True, name="apt-upgrade").start()

    def _app_updated(self, ok, msg):
        log.info("app update: ok=%s %s", ok, msg)
        self.app_updating = False
        self.app_update_error = None if ok else msg
        if not ok:
            self.win.show_app_update(self.app_release, self.app_method, error=msg)
            return
        self.app_installed = self.app_release.version if self.app_release else __version__
        self.app_release = None
        self.win.hide_app_update()
        self.win.app_update_status(msg + f" Restart {APP_NAME} to use it.")
        self._update_tray()
        if self.state != "idle":
            self.notify(f"{APP_NAME} updated", msg + " Restart it from the tray menu when you've finished.")
            self._update_tray()
            return
        if self.win.ask_restart(msg):
            self.restart()

    def restart(self):
        if self.app_method == "velopack":
            app_update.velopack_restart()   # applies a downloaded update after we exit, then starts it
        else:
            app_update.relaunch()
        self.quit()

    def update_available(self) -> bool:
        return bool(self.latest and model_store.active() and model_store.needs_update(self.latest))

    # -- tray ----------------------------------------------------------------------
    def _add_version_item(self, menu):
        """The running version, greyed out. It is this process's, not the package's: after an
        upgrade it stays old until the restart, which is what you want to see."""
        menu.addAction(f"{APP_NAME} {__version__}").setEnabled(False)

    def _build_tray(self):
        self.tray = QSystemTrayIcon(icon("tray-idle"), self)
        self.tray.setToolTip(APP_NAME)
        m = QMenu()
        # Checkable actions connect triggered() themselves: PySide's addAction(text, slot) calls
        # the slot without the checked state, so a slot that takes it raised TypeError.
        self.act_toggle = m.addAction("Start dictation", self.toggle)
        m.addAction("Paste last transcription", self.paste_last)
        self.act_overlay = m.addAction("Show overlay")
        self.act_overlay.setCheckable(True)
        self.act_overlay.triggered.connect(self._tray_overlay)
        m.addAction("Show window", self.win.present_tab)
        m.addAction("Models…", lambda: self.win.open_settings("model"))
        m.addAction("Settings…", lambda: self.win.open_settings("settings"))
        self._build_output_menu(m.addMenu("Output"))
        self._build_mic_menu(m.addMenu("Microphone"))
        self._build_model_menu(m.addMenu("Active model"))
        self.act_vad = m.addAction("Voice detection")
        self.act_vad.setCheckable(True)
        self.act_vad.setToolTip("Voice detection in every mode: skip silence and trim long pauses")
        self.act_vad.triggered.connect(lambda on: self.win.transcribe.set_vad(on))
        self.act_autostart = m.addAction("Start at login")
        self.act_autostart.setCheckable(True)
        self.act_autostart.triggered.connect(self.set_autostart)
        self.act_autostart.setChecked(autostart.enabled())
        if self.app_method == "msix":   # a packaged app's Run key is private: the manifest's StartupTask
            self.act_autostart.setText("Start at login: Windows Settings → Apps → Startup")
            self.act_autostart.setEnabled(False)
        m.addSeparator()
        self.act_update = m.addAction("Install update", lambda: self.latest and self.download(self.latest))
        m.addAction("Check for model update", lambda: self.check_updates(manual=True))
        m.addAction("Check for app update", lambda: self.check_app_update(manual=True))
        self.act_restart = m.addAction(f"Restart {APP_NAME} to finish updating", self.restart)
        m.addSeparator()
        hebrish = m.addMenu("Hebrish")
        for label, url in about.HEBRISH_LINKS:
            hebrish.addAction(label, lambda u=url: QDesktopServices.openUrl(QUrl(u)))
        m.addSeparator()
        self._add_version_item(m)
        m.addAction("Quit", self.quit)
        self._menu = m
        self.tray.setContextMenu(m)
        self.tray.activated.connect(self._tray_click)
        self.tray.show()
        self._update_tray()

    def _build_mic_menu(self, menu):
        """Dictation's mic (2026-11-28, Daniel: a mic selector in the tray, plus blocking a mic and
        setting a default one). Rebuilt each time it opens, so a mic plugged in since shows up:
        System default, Preferred order (naming the mic it would use), each connected unblocked
        mic, then "Default microphone" and "Block" over every known mic. Same config as the
        Dictate tab's mic box and Settings → Microphones (hebrish.mics)."""
        subs = []                                 # last build's submenus: clear() leaves them as children

        def build():
            menu.clear()
            while subs:
                subs.pop().deleteLater()
            try:
                found = mics.list_mics()
            except Exception as e:               # PortAudio gone: say so rather than an empty menu
                menu.addAction(f"Microphones unavailable: {e}").setEnabled(False)
                return
            known = self.cfg["mics"]
            if mics.remember(known, found):
                self.cfg.set("mics", known)
            cur, order = self.cfg["audio_device"], mics.ordered(known, self.cfg["mic_order"])
            group = QActionGroup(menu)
            group.setExclusive(True)

            def choice(text, value):
                a = menu.addAction(text)
                a.setCheckable(True)
                a.setChecked(cur == value)
                a.triggered.connect(lambda _on, v=value: self.set_mic(v))
                group.addAction(a)
            first = mics.pick(order, found, known)
            # What dictation uses now, and ASR Mic first when it is running (2026-12-02)
            from .mics import in_use
            menu.addAction(f"In use: {in_use(self.cfg, found=found)}").setEnabled(False)
            asr = mics.asr_mic(found)
            if asr and mics.asr_mic_advice(self.cfg, found):
                menu.addAction("Use ASR Mic (recommended for dictation)", self.use_asr_mic)
            menu.addSeparator()
            choice("System default", "")
            choice("Preferred order" + (f": {mics.name(known[first.key])}" if first else ""), mics.PREFERRED)
            menu.addSeparator()
            for m in sorted(found, key=lambda m: m is not asr):        # ASR Mic first
                if m.device and not mics.blocked(known, m.key):
                    label = mics.name(known.get(m.key, {"label": m.label}))
                    choice(label + (" (recommended for dictation)" if m is asr else ""), m.device)
            self._asr_mic_items(menu, found)
            menu.addSeparator()
            dflt, blk = QMenu("Default microphone", menu), QMenu("Block", menu)
            subs.extend((dflt, blk))
            menu.addMenu(dflt)
            menu.addMenu(blk)
            here = {m.key for m in found}
            for i, key in enumerate(order):
                label = mics.name(known[key]) + ("" if key in here else " (not connected)")
                if not mics.blocked(known, key):
                    a = dflt.addAction(label)
                    a.setCheckable(True)
                    a.setChecked(i == 0 and cur == mics.PREFERRED)
                    a.triggered.connect(lambda _on, k=key: self.set_default_mic(k))
                b = blk.addAction(label)
                b.setCheckable(True)
                b.setChecked(mics.blocked(known, key))
                b.triggered.connect(lambda on, k=key: self.block_mic(k, on))
            dflt.setEnabled(not dflt.isEmpty())
            blk.setEnabled(not blk.isEmpty())
            menu.addAction("Manage microphones…", lambda: self.win.open_settings("settings"))
        menu.aboutToShow.connect(build)
        menu.addAction("…")                      # a submenu with no items never emits aboutToShow on some styles

    def _asr_mic_items(self, menu, found):
        """ASR Mic, the companion app's noise-reduced input (2026-11-29): a way to create it when the
        Tuner is installed but ASR Mic isn't running, a link to the Tuner when it isn't installed.
        When ASR Mic exists it is listed above like any mic."""
        menu.addSeparator()
        if mics.asr_mic(found):
            menu.addAction("Noise reduction settings (ASR Mic Tuner)…",
                           lambda: self._run_detached([mics.TUNER]))
        elif mics.tuner_installed():
            menu.addAction("Create ASR Mic (noise-reduced input)", self.create_asr_mic)
        elif sys.platform.startswith("linux"):
            menu.addAction("Get ASR Mic Tuner (noise-reduced input)…",
                           lambda: QDesktopServices.openUrl(QUrl(mics.TUNER_URL)))

    def use_asr_mic(self) -> dict:
        """Dictate from ASR Mic (tray, Dictate tab, `hebrish --use-asr-mic`). If it isn't running but
        the Tuner is installed, create it (create_asr_mic selects it once it appears)."""
        res = mics.use_asr_mic(self.cfg)
        if res["ok"]:
            self._mics_changed(True)
            self.notify("Dictating from ASR Mic", "Change it under the tray icon → Microphone.")
        elif mics.tuner_installed():
            self.create_asr_mic()
            res = {"ok": True, "device": "", "state": "starting", "message": "Creating ASR Mic; Hebrish switches to it when it appears."}
        else:
            self.notify("ASR Mic isn't available", res["message"], warn=True)
        return res

    def _asr_mic_notice(self):
        """Once per launch: say so when ASR Mic is running but dictation uses another input."""
        try:
            advice = mics.asr_mic_advice(self.cfg, mics.list_mics())
        except Exception:
            return
        if advice:
            self.notify("Not dictating from ASR Mic", f"{advice} Tray icon → Microphone → Use ASR Mic.", warn=True)

    def _run_detached(self, cmd):
        import subprocess
        try:
            subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self.notify("Couldn't start ASR Mic Tuner", str(e), warn=True)

    def create_asr_mic(self):
        """Ask the Tuner to create ASR Mic (light noise reduction), wait for the source, then use it."""
        import json as _json
        import subprocess

        def work():
            try:
                r = subprocess.run(mics.asr_mic_on_cmd(), capture_output=True, text=True, timeout=30)
                out = _json.loads(r.stdout or "{}")
                ok, msg = bool(out.get("ok")), out.get("message") or r.stderr.strip()
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                ok, msg = False, str(e)
            dev = ""
            for _ in range(20) if ok else ():
                m = mics.asr_mic(mics.list_mics())
                if m:
                    dev = m.device
                    break
                time.sleep(0.5)
            self.sig.asr_mic.emit(ok, dev, msg)
        threading.Thread(target=work, daemon=True).start()

    def _asr_mic_created(self, ok, dev, msg):
        if ok and dev:
            self.set_mic(dev)
            self.notify("Dictating from ASR Mic", "Noise reduction: light. Change it in ASR Mic Tuner.")
        else:
            self.notify("ASR Mic wasn't created", msg or "ASR Mic Tuner gave no answer.", warn=True)

    def _mics_changed(self, restart_test: bool):
        self.win.mics_changed()                  # both mic boxes and the "In use" line
        if hasattr(self.win, "mics_card"):
            self.win.mics_card.sync()
            self.win.mics_card.refresh()
        if restart_test and self.monitor.active:   # Test mic follows, as in the tab
            self.stop_monitor()
            self.win._on_test(True)

    def set_mic(self, value: str):
        """Tray Microphone menu: "" (system default), PREFERRED, or a device name."""
        if self.cfg["audio_device"] != value:
            self.cfg.set("audio_device", value)
            self._mics_changed(True)

    def set_default_mic(self, key: str):
        mics.set_default(self.cfg, key)
        self._mics_changed(True)

    def block_mic(self, key: str, on: bool):
        mics.set_blocked(self.cfg, key, on)
        self._mics_changed(True)

    def _build_model_menu(self, menu):
        """Sabich or Shakshuka, one tick. Re-read each time the menu opens, so a switch or a
        download made elsewhere shows here. A model that isn't downloaded can't be picked."""
        group = QActionGroup(menu)
        group.setExclusive(True)
        acts = {}
        for mid in QUICK_MODELS:
            a = menu.addAction(mid)
            a.setCheckable(True)
            a.triggered.connect(lambda _on, mid=mid: self.switch_model(mid))
            group.addAction(a)
            acts[mid] = a

        def sync():
            cur = model_store.current_id()
            for mid, a in acts.items():
                m, ready = model_store.get_model(mid), bool(model_store.active(mid))
                name = m.name if m else mid
                a.setText(name if ready else f"{name} (not downloaded)")
                a.setEnabled(ready)
                a.setChecked(mid == cur)
        menu.aboutToShow.connect(sync)
        sync()

    def _build_output_menu(self, menu):
        """Output switches and paste shortcut, so switching to a terminal (ctrl+shift+v) or to
        clipboard-only doesn't mean opening Settings. The outputs (1.000) are independent checks,
        the shortcuts a radio group. Checks are re-read from the config each time the menu opens,
        so changes made in the window show here too."""
        from .window import OUTPUT, PASTE_CHORDS
        self._output_acts, self._chord_acts = {}, {}
        for acts, options, slot in ((self._output_acts, OUTPUT, self._tray_output),
                                    (self._chord_acts, PASTE_CHORDS, self._tray_chord)):
            group = QActionGroup(menu) if acts is self._chord_acts else None
            for val, label in options:
                a = menu.addAction(label)
                a.setCheckable(True)
                if group:
                    group.addAction(a)
                a.triggered.connect(lambda _on, v=val, f=slot: f(v))
                acts[val] = a
            if acts is self._output_acts:
                menu.addSeparator()
        menu.addSeparator()
        # Quick switches (B-105, I-4), saved like the Settings checkboxes; from the next take.
        self._flag_acts = {}
        for key, label, tip in TRAY_FLAGS:
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setToolTip(tip)
            a.triggered.connect(lambda on, k=key: self.cfg.set(k, bool(on)))
            self._flag_acts[key] = a
        menu.aboutToShow.connect(self._sync_output_menu)

    def _sync_output_menu(self):
        for key, a in getattr(self, "_flag_acts", {}).items():
            a.setChecked(bool(self.cfg.get(key)))
        for val, a in self._output_acts.items():
            a.setChecked(bool(self.cfg[val]))
        for val, a in self._chord_acts.items():   # a custom chord leaves both unchecked
            a.setChecked(self.cfg["paste_chord"] == val)
            a.setEnabled(bool(self.cfg["out_cursor"]))

    def _tray_output(self, key):
        """Flip one output; the last one on stays on (nothing would go anywhere but History)."""
        from .window import OUTPUT
        on = not self.cfg[key]
        if on or any(self.cfg[k] for k, _ in OUTPUT if k != key):
            self.cfg.set(key, on)
        self.win.sync_output()

    def _tray_chord(self, value):
        self.cfg.set("paste_chord", value)
        self.win.sync_output()

    def sync_tray_vad(self):
        """One switch, three places: the tray, the Voice Typing box and Transcription's box."""
        on = bool(self.cfg["vad"])
        if hasattr(self, "act_vad"):
            self.act_vad.setChecked(on)
        box = getattr(self.win, "chk_vad", None)
        if box is not None and box.isChecked() != on:
            box.setChecked(on)

    def sync_tray_tape(self):
        """The Transcription recorder started, paused or stopped: the tray shows it too, so a long
        session is visible with the window hidden."""
        if hasattr(self, "tray"):
            self._update_tray()

    def _tray_overlay(self, on):
        self.cfg.set("overlay", "always" if on else "off")
        self._overlay_push()
        self._update_tray()

    def set_autostart(self, on: bool):
        """Tray menu and Settings both land here, so the two stay in step."""
        try:
            autostart.set_enabled(on)
        except OSError as e:
            log.exception("start at login")
            self.win.banner(f"Couldn't change start at login: {e}")
        on = autostart.enabled()
        self.act_autostart.setChecked(on)
        self.win.sync_autostart(on)

    def _tray_click(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.win.hide() if self.win.isVisible() and self.win.isActiveWindow() else self.win.present_tab()
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self.toggle()

    def _update_tray(self):
        # "finishing" (R-2026-10-25-3): Stop was pressed and the take's last words are still being
        # decoded and pasted. Amber with three dots, so it doesn't read as done.
        state = "finishing" if self.state == "busy" and self.pending and not self.loading else self.state
        name = "nomodel" if model_store.active() is None else state
        tip = dict(idle="ready", recording="listening", busy="working",
                   finishing="finishing, the last words are on the way")[state]
        tape = getattr(getattr(self.win, "transcribe", None), "tape", None)
        if tape is not None and tape.active and state == "idle":
            # Transcription Mode recording (2026-10-29): the listening icon, unless paused
            name = name if tape.paused or name == "nomodel" else "recording"
            tip = "Transcription Mode " + ("paused" if tape.paused else "recording") + \
                  (", voice detection on" if self.cfg["vad"] else ", voice detection off")
        self.tray.setIcon(icon(f"tray-{name}"))
        self.tray.setToolTip(f"{APP_NAME}: {tip}")
        self.act_toggle.setText("Stop dictation" if self.state == "recording" else "Start dictation")
        self.act_toggle.setEnabled(self.state != "busy" or self.queued_ok)
        self.act_overlay.setVisible(self.overlay.available)
        self.act_overlay.setChecked(self.cfg["overlay"] in ("active", "always"))
        self.act_vad.setChecked(bool(self.cfg["vad"]))
        self.act_update.setVisible(self.update_available() and not self.downloading)
        self.act_restart.setVisible(bool(self.app_installed))
        if self.latest:
            self.act_update.setText(f"Install update ({self.latest.version})")

    def _call(self, fn):
        """Signals.call: a bound method, not a lambda, so it is sure to run on the GUI thread."""
        fn()

    def api_info(self) -> dict | None:
        """The loaded model, for the local API; None while nothing is loaded."""
        if self.engine.loaded_dir is None:
            return None
        cur, m = model_store.active(), model_store.current()
        return {"id": m.id if m else model_store.current_id(),
                "name": cur[1].full_label if cur else (m.name if m else ""),
                "version": cur[1].version if cur else None,
                "streaming": self.engine.streaming}

    def api_transcribe(self, samples, language=None) -> str:
        """A file sent to the local API (HTTP thread): Transcription Mode's text before paragraphs.
        language "he" (OpenAI's `language` field): the Hebrew model, without the disfluency chop;
        the keyboard layout never decides for a file."""
        fix = dictionary.compile(dictionary.load())
        if language == "he":
            m, cur = self.hebrew_install()
            if cur is None:
                raise local_api.ApiError(409, "the Hebrew model isn't downloaded: Models tab, Hebrew")
            if self.he_engine.loaded_dir != cur[0]:
                raise local_api.ApiError(503, "the Hebrew model isn't loaded (input language is English only, "
                                              "or it is still loading)")
            return " ".join(fix(t) for t in self.he_engine.transcribe_chunks(samples, vad=self.cfg["vad"])).strip()
        disfluency.PHANTOMS = bool(self.cfg.get("phantom_filter", True))
        return " ".join(fix(disfluency.chop(t))
                        for t in self.engine.transcribe_chunks(samples, vad=self.cfg["vad"])).strip()

    def apply_local_api(self) -> str | None:
        """Start, stop or move the local API to match the config; returns why it couldn't start."""
        want, port = self.cfg["local_api"], int(self.cfg["local_api_port"])
        if self.api and (not want or self.api.port != port):
            self.api.stop()
            self.api = None
        if want and self.api is None:
            from .api_control import Control
            api = local_api.LocalApi(self.api_transcribe, self.api_info, port, Control(self),
                                     lambda: self.cfg["local_api_web_origins"])
            if not api.start():
                self.api_error = api.error
                return api.error
            self.api = api
        self.api_error = None
        return None

    def quit(self):
        from .. import cleanup
        if self.api:
            self.api.stop()
        cleanup.stop()                       # the clean-up model's llama-server, if it runs
        self.hotkeys.hold_send(False)
        self.win.transcribe.tape.stop()      # closed cleanly; offered again on the next start
        self.stop_monitor()
        if self.recorder.active:             # the take is lost either way; close the stream
            self.recorder.stop()
        self.overlay.close()
        self.history.close()                 # last WAL checkpoint, so no -wal file is left
        self.win.quitting = True
        self.tray.hide()
        QApplication.quit()


def _selftest() -> int:
    """Used by the Windows CI build: prove the frozen bundle has every native piece.
    A --windowed exe has no stdout, so results go to $HEBRISH_SELFTEST_OUT when set."""
    import os
    out = open(os.environ["HEBRISH_SELFTEST_OUT"], "w") if os.environ.get("HEBRISH_SELFTEST_OUT") else sys.stdout
    try:
        import sherpa_onnx
        import sounddevice
        from .. import hotkey, inserter  # noqa: F401
        if sys.platform == "win32":
            from .. import hotkey_win, inserter_win  # noqa: F401
            import soundfile  # noqa: F401
        from PySide6.QtGui import QGuiApplication
        QGuiApplication([sys.argv[0]])
        sizes = {p.name: icon(p.stem).pixmap(32, 32).isNull() for p in ICONS.glob("*.svg")}
        print("sherpa-onnx", sherpa_onnx.__version__, "| portaudio",
              sounddevice.get_portaudio_version()[1], file=out)
        print("icons (name: failed to render):", sizes, file=out)
        print("latest model:", model_store.fetch_latest().debug_label, file=out)
        try:
            latest = app_update.fetch().version
        except ValueError as e:              # a channel with nothing published yet (first AppImage)
            latest = f"none ({e})"
        print("latest app:", latest, "| install:", app_update.install_method(), file=out)
        if not sizes or any(sizes.values()):
            from PySide6.QtCore import QCoreApplication
            from PySide6.QtGui import QImageReader
            print("diagnostics: executable", sys.executable, "| argv0", sys.argv[0], "| meipass",
                  getattr(sys, "_MEIPASS", None), "| icons dir", ICONS, ICONS.is_dir(), "| QT_PLUGIN_PATH",
                  os.environ.get("QT_PLUGIN_PATH"), "| library paths", QCoreApplication.libraryPaths(),
                  "| formats", [bytes(f).decode() for f in QImageReader.supportedImageFormats()], file=out)
            raise RuntimeError("an icon failed to load (missing Qt SVG plugin?)")
        voice = [f"{v}/{k}" for v, _ in audio.VOICES for k in audio.VOICE_PROMPTS
                 if not (audio.VOICE_DIR / v / f"{k}.wav").is_file()]
        print("voice prompts missing:", voice, file=out)
        if voice:
            raise RuntimeError("voice prompts not bundled (package-data data/voice/*.wav)")
        # Paragraph model (B-44): the onnxruntime package beside sherpa-onnx's own onnxruntime
        # library, in one process. Downloaded into a temp folder, not the user's models.
        import tempfile
        import onnxruntime
        from .. import paragraphs
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            old = model_store.ROOT
            model_store.set_root(Path(tmp))
            try:
                got = paragraphs.Breaker(paragraphs.download()).apply("Call me back when you can. Thanks.")
            finally:
                model_store.set_root(old)
        print("onnxruntime", onnxruntime.__version__, "| paragraph model:", repr(got), file=out)
        if got != "Call me back when you can.\n\nThanks.":
            raise RuntimeError("the paragraph model gave the wrong breaks")
        print("SELFTEST OK", file=out)
        return 0
    except Exception as e:
        import traceback
        traceback.print_exc(file=out)
        print("SELFTEST FAILED:", e, file=out)
        return 1
    finally:
        if out is not sys.stdout:
            out.close()


def _use_asr_mic_cli() -> int:
    """`hebrish --use-asr-mic`: ask the running app to switch (it answers JSON on the single-instance
    socket), or, with no app running, write the choice to the saved settings. ASR Mic Tuner's "Use in
    Hebrish" runs this, so the switching logic lives only here."""
    from PySide6.QtCore import QCoreApplication
    QCoreApplication([sys.argv[0]])
    sock = QLocalSocket()
    sock.connectToServer(f"hebrish-{getpass.getuser()}")
    if sock.waitForConnected(500):
        sock.write(b"use-asr-mic")
        sock.waitForBytesWritten(1000)
        out = b""
        while sock.waitForReadyRead(5000):
            out += bytes(sock.readAll())
        try:
            res = json.loads(out.decode() or "{}")
        except ValueError:
            res = {}
        res = res or {"ok": False, "message": "The running Hebrish gave no answer (older version?)."}
        res["running"] = True
    else:
        res = mics.use_asr_mic(Config())
        res["running"] = False
    print(json.dumps(res))
    return 0 if res.get("ok") else 1


def main():
    # Before anything touches the config/data dirs (the Windows log below creates DATA_DIR).
    import_parlance()
    p = argparse.ArgumentParser(prog="hebrish")
    p.add_argument("--toggle", action="store_true", help="start or stop dictation in the running app")
    p.add_argument("--hidden", action="store_true", help="start in the tray")
    p.add_argument("--use-asr-mic", action="store_true",
                   help="dictate from ASR Mic (ASR Mic Tuner's processed input), in the running app or the "
                        "saved settings; prints JSON")
    p.add_argument("--install-agent-skills", action="store_true",
                   help="copy the bundled agent skills into each coding agent found, then exit")
    p.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--velopack-update", action="store_true", help=argparse.SUPPRESS)   # CI update test
    args, qt_args = p.parse_known_args()
    if sys.platform == "win32" and not args.hidden and app_update.install_method() == "msix":
        from .. import winstore              # the Store build's StartupTask can't pass --hidden
        args.hidden = winstore.started_at_login()
    if args.install_agent_skills:
        from .. import agent_skills
        print(agent_skills.report(agent_skills.install()))
        return
    if sys.stderr is None:                    # Windows --windowed build: log to a file
        from ..config import DATA_DIR
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=DATA_DIR / "hebrish.log", level=logging.INFO,
                            format="%(asctime)s %(message)s")
    else:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.selftest:
        sys.exit(_selftest())
    if args.velopack_update:
        out = os.environ.get("HEBRISH_SELFTEST_OUT")
        if out:                                  # --windowed exe: no console, so write to a file
            sys.stdout = sys.stderr = open(out, "w", encoding="utf-8")
        sys.exit(app_update.velopack_update_test())

    migrate_legacy()
    if args.use_asr_mic:
        sys.exit(_use_asr_mic_cli())
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("hebrish")
    app.setWindowIcon(icon("hebrish"))
    app.setQuitOnLastWindowClosed(False)
    from .style import colours
    pal = app.palette()                    # links (About, Models) in the brand accent, not Qt's blue
    pal.setColor(QPalette.Link, QColor(colours()["accent"]))
    app.setPalette(pal)

    # single instance: a second launch hands its command to the first and exits
    name = f"hebrish-{getpass.getuser()}"
    sock = QLocalSocket()
    sock.connectToServer(name)
    if sock.waitForConnected(500):
        # On Wayland only a fresh xdg-activation token lets the first instance raise its
        # window; the launcher hands one to this process, so pass it along.
        token = os.environ.get("XDG_ACTIVATION_TOKEN", "")
        sock.write(b"toggle" if args.toggle else f"show {token}".strip().encode())
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
        return
    if args.toggle:
        print("Hebrish isn't running.", file=sys.stderr)
        sys.exit(1)
    QLocalServer.removeServer(name)            # stale socket from a crash
    server = QLocalServer()
    server.listen(name)

    from .style import QSS
    app.setStyleSheet(QSS)
    splash = None
    if not args.hidden:
        from .splash import Splash
        splash = Splash(icon("hebrish"))
        splash.show()
        splash.set_message("Starting…")
    ctl = Controller(hidden=args.hidden, splash=splash)

    def on_conn():
        conn = server.nextPendingConnection()
        conn.waitForReadyRead(1000)
        cmd, _, token = bytes(conn.readAll()).decode().partition(" ")
        if token:
            os.environ["XDG_ACTIVATION_TOKEN"] = token   # Qt's Wayland plugin uses it once
        if cmd == "use-asr-mic":                 # hebrish --use-asr-mic: answer with the JSON result
            conn.write(json.dumps(ctl.use_asr_mic()).encode())
            conn.waitForBytesWritten(1000)
        elif cmd == "toggle":
            ctl.toggle()
        else:
            ctl.win.present_tab()
        conn.disconnectFromServer()
    server.newConnection.connect(on_conn)
    sys.exit(app.exec())

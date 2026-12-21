# Maintaining

Written 2026-10-18. (V) = verified on daniellaptop (KDE Plasma Wayland, Python 3.14.4,
sherpa-onnx 1.13.8); (I) = inferred / not yet tested.

## Layout

| Module | Role |
| --- | --- |
| `model_store.py` | HF check, download/verify, installed versions. No Qt import, so it is testable and also a CLI |
| `app_update.py` | newer-app check against `latest.json`, how this copy updates (apt / deb-manual / windows / appimage / source), the pkexec apt upgrade, relaunch (0.6.2; "App updates in the app") |
| `engine.py` | sherpa-onnx `OfflineRecognizer` (nemo_transducer) or, for Shakshuka, `OnlineRecognizer` (0.7.0): normalise, cut at pauses (`live_cut`, `split_points`), pad, `transcribe_chunks` generator; `LiveStream` for streaming takes |
| `paragraphs.py` | Transcription Mode's Paragraphs setting (B-44): `Pieces` layout, the paragraph model (`Breaker`: pure-Python WordPiece + onnxruntime), its CDN download. See "Paragraphs" |
| `cleanup.py` | the clean-up add-on (B-40): a choice of clean-up models (stock S1-mini by Superwhisper, default; the fine-tune S1-ASR-Cleanup, experimental) on a downloaded, shared `llama-server`; the choice rule, prompt, chunks, guard and fallback, download. See "Clean-up model" |
| `audio.py` | sounddevice capture (pause/resume, level meter, `peek`/`consume` for live insertion), file decoding (ffmpeg, else soundfile + soxr), WAV save, beeps |
| `hotkey.py` | the shared state machine for the two keys (toggle, push-to-talk) and the action keys, on evdev-style key names |
| `hotkey_evdev.py` / `hotkey_win.py` | per-OS key sources: `/dev/input` on Linux, a pynput low-level hook on Windows |
| `inserter.py` + `inserter_linux.py` / `inserter_win.py` | clipboard, then a paste chord (uinput / SendInput) |
| `keyboard_layout.py` | Hebrew switching (2026-11-16): is the active keyboard layout Hebrew? Windows, KDE, GNOME and X11 probes and their parsers; asked once per take. See "Hebrew switching" |
| `autostart.py` | XDG autostart entry / HKCU `Run` key, toggled from Settings → System or the tray's *Start at login* (both go through `Controller.set_autostart`). `refresh()` rewrites the stored command at every start, because it is the path at the time it was turned on: a portable Windows zip unzipped to a new folder for a new version left the Run key starting the old exe (I, from the code; not seen on Windows hardware). Checkable tray actions connect `triggered` themselves: PySide's `addAction(text, slot)` calls the slot with no `checked` argument, so up to 0.6.3 the tray's *Show overlay* raised `TypeError` and did nothing (V, off-screen, 2026-10-21) |
| `ui/app.py` | `Controller`, tray, single instance + `--toggle` over `QLocalServer`, `--selftest`, `main()`. The tray's *Output* submenu (0.7.5) toggles the outputs (`out_cursor` / `out_clipboard` / `out_window` since 1.000, independent checks, from `window.OUTPUT`; up to 0.8.0 one radio choice, `insert`) and `paste_chord` (Ctrl+V or Ctrl+Shift+V, `window.PASTE_CHORDS`); its checks are re-read from the config on `aboutToShow`, and a pick calls `MainWindow.sync_output()`, so tray and Settings stay in step. A custom chord typed in Settings leaves both chord items unchecked |
| `ui/overlay.py` | the floating overlay widget, `OverlayHost` (in-process or an XWayland child), and the child's `__main__` |
| `ui/splash.py` | the start-up screen |
| `ui/meter.py` | the Dictate tab's level meter (zones, peak tick, clip lamp) |
| `ui/window.py`, `ui/transcribe.py`, `ui/about.py`, `ui/style.py` | window, tabs, About copy and numbers, QSS. `about.HEBRISH_LINKS` is the one list of hebrish.app URLs (site, `contact?topic=word/samples/involved`, and `mailto:feedback@hebrish.app` links for bug / feature / feedback with app and OS version in the body; since 0.1.1). The app icon `data/icons/hebrish.svg` is the Hebrish mark, copied from `Hebrish-Mgmt/brand/logo/mark.svg`, read by the About tab, the Model tab and the tray submenu |

Threads: the hotkey source, decoding, the HF check and downloads run off the GUI thread.
They report back only through `Signal`s, whose cross-thread emits Qt queues onto the GUI
thread.

**Why Qt (PySide6), from 0.2.0:** 0.1.0 was GTK 3 + AyatanaAppIndicator, which is Linux-only.
Qt gives one UI for Linux and Windows. It is in Ubuntu 26.04's apt (6.10.2), so the .deb
depends on it rather than bundling 200 MB. It is also native on KDE, the main target.

## Model updates

The protocol is shared with Android and documented once, in
[`../../shared/update-protocol.md`](../../shared/update-protocol.md). On the desktop, the
implementation details are these:
- `manifest.json` is written last and marks a version folder as complete.
- `state.json`'s `active` and the optional `prune_except` only run after that.
- The engine reloads when idle. While a take is in flight, the reload is deferred
  (`reload_pending`).
- With `auto_update` on (the default since 0.5.1), a newer version found by the periodic check
  downloads and installs **silently** (Daniel, 2026-11-15, 1.035: "very quietly and without any
  notification"): `download(..., quiet=True)` skips the "Model ready" and "Model download failed"
  tray messages and only writes the status line; a failed one is retried at the next check. Up to
  1.034 every finished auto-update popped "Model ready". Downloads the user asked for (Download,
  a model switch, Update all) still notify.

Verified live 2026-10-18 (V):
- The first-run download of v4 (main `edbc85c1ce89`, encoder sha `a6b068a3…`) succeeded.
- After it, a check reports "up to date".

The update branch (old version installed, new weights published) is covered only by
`tests/test_model_store.py` (I for the live path; v5 will be the first real one).

### A 404 manifest is "Coming soon" (1.028, 2026-11-10)

For Falafel, listed before its first release (`shared/update-protocol.md`, 2026-11-10). `model_store.fetch_latest`
turns an HTTP 404 from a `manifest_url` into `NotPublished` and adds the id to `UNPUBLISHED` (removed on the next
successful fetch); other HTTP errors are unchanged. `ui/app.py` `_fetched` and `_checked` show it in the status bar
with no "Model download failed" notice and move on to the next queued model; the Models row reads "Coming soon: not
published yet. Download checks again." Tests: `test_a_404_manifest_is_coming_soon_not_an_error`,
`test_other_http_errors_stay_errors`.

### Downloads survive connectivity blips (1.040, 2026-11-17)

The desktop port of Android's fix (1.036, debug log `docs/debug-log/2026-11-16-model-downloads-time-out.md`).
Before, `model_store.fetch_files` made one `urlopen` per file: a timeout or reset mid-file failed the download, and
only the next click resumed from the `.part`. Now each file loops on `_fetch_once` (a Range GET from the `.part`'s
length): an error `transient()` accepts backs off `BACKOFF_S` (2, 4, 8, 15, then 30 s) and resumes; any new byte
resets the backoff and the give-up clock; it gives up after `NO_PROGRESS_S` (600 s) with no new byte.
Retried: `URLError` (DNS, refused, TLS), timeouts, resets, `http.client.HTTPException` (`IncompleteRead`,
`RemoteDisconnected`), a body shorter than the file (`ClosedEarly`), HTTP 408, 429 and 5xx. Not retried: other 4xx
(a 404 stays an error), `LocalFileError` (opening or writing the `.part`), a SHA-256 mismatch (the `.part` is
deleted), `Cancelled`. A `.part` already at full size is verified without a request (a Range past the end is 416).
Unlike Android there is no "waiting for a network" state: the desktop has no cheap reliable online check, so offline
time is just retries within the 10-minute budget. Cancel is checked every 0.25 s during a backoff.
Because speech models, the paragraph model and the clean-up add-on all download through `fetch_files`, all three get
it. While waiting, `on_progress`'s name is `"retrying <n> in <s> s: <error>"` (`RETRYING` prefix); `ui/app.py`
`download.progress` shows "connection lost, retrying ·" on the model card. `sleep` and `clock` are injectable.
Tests: `tests/test_download_retry.py` (a local server that cuts the body or answers 5xx/429/408/404; fake clock).

### Downloads are flushed to disk; damaged installs are downloaded again (1.047, 2026-11-26)

Debug log `docs/debug-log/2026-11-26-truncated-encoder-after-power-loss.md`. A power cut one second after a verified
download left the 652 MB Sabich v5.7 encoder at 180 MiB under a valid `manifest.json`, and every take then failed with
"Model not loaded". Two rules since:

- `fetch_files` fsyncs each verified `.part` before `part.replace(final)` and fsyncs the folder after; `download`
  writes `manifest.json` through `manifest.json.tmp` + fsync + replace. `_fsync` skips a folder it can't open (Windows).
- `installed()` lists only installs whose files all match their manifest sizes (`damaged_files`, one stat per file).
  `damaged(mid)` returns the rest. `Controller.load_model`, finding no complete install, calls `_redownload_damaged`:
  status line, a notification, `pending_download`, then a manual update check that downloads it. `fetch_files`
  refetches the wrong-size file and keeps the good ones. `hebrish-model status` lists damaged installs, and
  `hebrish-model download` repairs one. Sizes only: a same-size file with bad contents still shows the load error banner.
Tests: `tests/test_model_store.py` `test_truncated_install_is_damaged_not_installed`, `test_download_repairs_a_truncated_file`.

## Silence guard (1.035, 2026-11-15)

Daniel, 2026-11-15: a take had been recording for more than 10 s with the input at nothing, so
nothing reached the model, and the app gave no sign. `Recorder.loudest` keeps the highest block
peak of the take's *recorded* blocks (the muted start cue doesn't count; reset at `start()`).
`Controller._silence_guard`, called from `_live_tick` (every 500 ms while recording, whatever
the insert-as-you-go setting), warns once per take when `recorder.seconds >= SILENCE_GUARD_S`
(10) and `db(loudest) <= SILENCE_GUARD_DB` (-70 dBFS): a tray message with the Warning icon
("No sound from the microphone") and the status line, and a log line. The take keeps recording.
Paused time doesn't count. -70 dBFS sits below a working mic's noise floor in a quiet room
(about -60 or higher, assumed, not measured here), so a user who is merely quiet isn't warned.
Tests: `tests/test_silence_guard.py`. Not verified live with a muted mic (I). Android has no
equivalent yet (`docs/feature-parity.json`, `silence-guard`).

## Two hotkeys (0.3.0, 2026-10-20)

Daniel asked for separate shortcuts for tap-tap and push-to-talk. Config: `hotkey` (toggle;
`hold_to_talk` keeps the old hybrid behaviour, on by default), `ptt_hotkey` (hold only), either
`""` = off. The old `mode` key is mapped by `config.upgrade()` (hold → the key moves to
`ptt_hotkey`; toggle → `hold_to_talk: false`; hybrid → nothing), applied when loading the config
and in both imports. Rules in `HotkeyMachine.key`: while one hotkey is down the other is ignored;
the PTT key never stops a take the toggle key started; Settings won't let one key be both (the
other slot is cleared). The Parlance import skips both key fields. Tests: `tests/test_hotkey.py`.

## Action keys, live insertion, beeps (0.4.0, 2026-10-21)

Daniel asked (2026-10-21) for one key per action for a macropad, for text to appear during long
takes on CPU-only machines, for quiet hours and a beep volume, and for a sign that a setting was
saved.

- **Action keys:** config `key_start`, `key_stop`, `key_pause`, `key_retake`, `key_discard`
  (`""` = off; list in `hotkey.ACTIONS`, every key slot in `hotkey.SLOTS`). `HotkeyMachine.key`
  handles them first, on press only, and returns. So they never count as a chord and never
  cancel a modifier take. They go through `Signals.action` to `Controller.do_action`, which the
  overlay buttons also use. *Start* while paused resumes. Assigning a key to a slot clears it
  from every other slot. The Parlance import skips them like the other keys.
- **Decode worker:** every decode is a job `(take, samples, final)` on one queue, handled in
  order by one thread (`Controller._worker`). `start()` and `cancel()` bump `_take`; jobs from an
  older take are decoded as empty (dropped). The final job emits `transcribed` with all of the
  take's pieces joined, for the history. Pieces before the final one are inserted with a
  trailing space whatever `trailing_space` says.
- **Live insertion** (`live_insert_s`, 0 = off; 10 by default from 0.5.0, 7 from 0.7.0): a 500 ms timer while recording
  calls `engine.live_cut(recorder.peek(), interval)`. Once the unconsumed audio is at least
  `interval` long, it looks in the last 6 s (not the newest 0.3 s) for the longest quiet run. If
  that run is at least 0.6 s, it cuts in its middle. With no such pause by interval + 15 s, it
  cuts at the quietest 100 ms. `Recorder.consume(cut)` removes the piece and queues it. Discard
  and Retake can't take back text already inserted (said in Settings).
- **Pause cuts for whole takes too:** `split_points` now runs the same `live_cut` over a
  finished take (grow by 0.5 s until it cuts, pieces ≥10 s; a remainder ≤25 s is one piece).
  The Transcribe tab still starts a paragraph about every 30 s of audio (`PARAGRAPH_S`).
- **Threads:** `num_threads` 0 = auto = `os.cpu_count() // 2`, between 1 and 8 (`config.threads`).
  0.3.x configs all hold the old default 4, which had no UI. `upgrade()` turns a 4 into 0 in a file
  without `live_insert_s`.
- **Beeps:** `beep_volume` % (50 = the old amplitude 0.25), `quiet_hours` with `quiet_from` /
  `quiet_to` "HH:MM", which may cross midnight (`config.in_quiet_hours`). Only
  `Controller.cue` plays dictation sounds (0.4.0: `_beep`; see 0.5.0 below). The volume slider plays a test beep on release.
- **Beep styles (1.008, Daniel 2026-10-28):** `beep_style` soft (default) | classic, shown as
  Loud (`audio.BEEP_STYLES`: pitch factor, length, fades, octave, gain; the event pitches in
  `ui/app.py` `BEEPS` are shared). Soft is a fifth lower, a pure sine with slow fades at half the
  level. Loud is the 0.5.0 to 1.007 pip; a config without `beep_style` gets Soft. A Chime style
  and the installed sound themes (Freedesktop, KDE Ocean/Oxygen, Yaru) were auditioned the same
  day and dropped. `quiet_sound` decides quiet hours: "off" (silent, as up to 1.007) or "soft"
  (soft beeps, even when `feedback` is voice). Changing the Beep combo plays a test beep.
- **Toast:** `Config.on_set` is called after every `Config.set`. The window shows "Settings
  saved" for 1.6 s, only while it is visible, and not for `overlay_pos` (dragging the overlay).

Measured 2026-10-21 (V) on daniellaptop (Ryzen 7 5700U, 8 cores / 16 threads), Jachnun v1.0
int8, with the six clips in `Parakeet-blends-wt/spaces/parakeet-demo/examples/` (references in
`examples.json`) concatenated into ~50 s takes, in six random orders, with 0.25, 0.4 or 0.7 s
gaps. Total: 786 reference words; the WER normalisation is lowercase with punctuation stripped:

| Decode | Errors | WER |
| --- | --- | --- |
| 0.3.x: 30 s pieces, quietest-100 ms cut | 126 | 16.0% |
| live, 10 s, pause ≥0.3 s | 10 | 1.3% |
| live, 15 s, pause ≥0.3 s | 24 | 3.1% |
| live, 10 s, pause ≥0.6 s | 9 | 1.1% |
| live, 15 s, pause ≥0.6 s | 10 | 1.3% |
| 0.4.0 whole take (pause-cut `split_points`) | 8 | 1.0% |

The 0.3.x losses were whole sentences: a piece ending mid-sentence dropped that unfinished
sentence (the same failure as "Tail padding" above, from the other side). With 0.3 s pauses,
the cuts landed inside sentences and lost words the same way, hence 0.6 s. Speed is unchanged
(4.75 s for a ~50 s take, whole). Threads, on 51 s of speech: 2 → 7.26 s, 4 → 4.94, 6 → 4.73,
8 → 4.41, 12 → 5.29, 16 → 5.79.

Live, end to end through the real `Controller`, with a fake recorder playing a 52 s take in
real time and live insertion at 10 s: pieces were inserted at 11.6, 20.6, 29.3, 37.5 and 45.9 s.
The last one landed 1.09 s after stop, where decoding the whole take took ~5 s. The history got
one entry of 131 words. (I) Real speech has longer pauses between sentences than these
back-to-back clips, so cuts should land at sentence ends more often. Not yet tried with a live mic.

**VAD (not added; decided 2026-10-21).** `live_cut` and `stretch_pauses` already work as an
energy VAD: quiet is relative to the take's own 10th/90th-percentile frame RMS. Silero VAD
through `sherpa_onnx.VoiceActivityDetector` (~2 MB model) would be sturdier in steady noise
(fans, cafés), but it would be one more download and the cut points above already measure at
1% WER. Revisit if cuts misfire in noisy rooms. Trimming silence to save decode time isn't
worth it: dictation is mostly speech, and the pauses have to stay (see "Short pauses").

**Silero VAD, on by default (1.010, 2026-10-29; D-2026-10-29-01, D-2026-10-29-02, reverses
the above).** Daniel: "Can't hurt to have it as an option", then "VAD should be enabled by default".
`hebrish/vad.py`: sherpa-onnx's `silero_vad.onnx` (643,854 bytes, SHA-256 `9e2449e1…1fd6`, from
the `asr-models` GitHub release; MIT, licence in `data/vad/`) is bundled as package data, so the
.deb and Windows zip carry it and nothing is downloaded. `Controller.apply_vad` sets
`engine.silero` unless `vad_silero` is off (Models > Utilities > Audio components, "Use it for voice detection"; default
on); then `engine._speech_frames` returns Silero's segments as 20 ms frames (threshold 0.5, min
speech 0.1 s, min silence 0.25 s), so `has_speech`, `shorten_silences` and the live break check use
it. Any exception falls back to the energy rule (logged). The take is scaled so its 99.9th-percentile
sample is 0.5 before Silero sees it (a quiet headset still counts, B-46), and under -70 dBFS is no
speech. `live_cut` and `stretch_pauses` stay on energy: those cut points are the measured ones.

**Version in the tray (after 1.020, 2026-11-05).** Daniel couldn't tell which build he was running without opening the window, so the tray menu has a greyed-out `Hebrish <version>` line above Quit (`Controller._add_version_item`). It is the running process's `__version__`, so after an upgrade it shows the old number until the restart. Not in any release yet: add it to the changelog and the manual with the next desktop release.

**Active model (1.020, 2026-11-05, R-2026-11-05-1).** The tray's Active model submenu and the action keys `model_sabich`, `model_shakshuka` and `model_toggle` all go through `Controller.switch_model` (`QUICK_MODELS` in `ui/app.py`), which notifies, because the window is usually hidden. A model that isn't downloaded is greyed out in the menu and refused with a notification, never downloaded from a key press. During a take `load_model` defers the load to the end of the take. Toggle from any other model goes to Shakshuka.

**1.019 was never published (2026-11-05).** Its GitHub beta release exists, but the release was stopped before the CDN and APT steps to add Active model, and tags aren't rewritten, so 1.020 is the first public build with the changes below.

**One Voice detection switch (2026-11-04, R-2026-11-04-2).** Daniel: "if it's on, it should be on for
all the modes, including the text output at the cursor modes". The tray's item only drove `tm_vad`
(Transcription Mode), so `vad` (Voice Typing) stayed off on his machine while the tray showed on.
`tm_vad` is gone: `vad` drives Voice Typing, Transcription Mode and the local API, and the tray item,
the Voice Typing box and Transcription's box all go through `TranscribePage.set_vad` and stay in step
(`Controller.sync_tray_vad`). `config.upgrade` folds an old `tm_vad` in: either one on means on.
**Exception:** Shakshuka with insert as you go feeds audio straight to the streaming decoder
(`Controller._worker`, `engine.live`), so voice detection has no effect on that path.
History's `decode` records `vad_model` (`silero` | `energy`). The .deb bundles sherpa-onnx 2.0.1 (the
venv has 1.13.8); `VoiceActivityDetector` was checked in the installed package (V).

Measured 2026-10-29 (V, this laptop's CPU, one thread), 20 benchmark test clips each padded with 3 s
of silence, then again with Gaussian noise at -40 dBFS: Silero 8.5 ms per second of audio, 41 of
5,600 padding frames called speech when clean, 68 with noise, 85% of the speech part covered both
times. **TEN VAD** (`ten-vad.onnx`, 332,211 bytes, also in sherpa-onnx, window 256) for comparison:
9.4 ms/s, 0 padding frames clean but 653 with noise, and coverage fell from 91% to 59% with noise.
Also, its licence is Apache 2.0 with added terms (no deployment that competes with Agora's
offerings), so it is not offered (D-2026-10-29-02). Gaussian noise is a stand-in, not a recorded
room. Not measured: WER on the benchmark with Silero on; Android timing. Tests: `tests/test_vad.py`.

**Custom VAD model (unreleased, 2026-11-19; B-110, D-2026-11-19-02).** Daniel: "just provide the path to
your custom VAD ... it's Silero, so point it to your custom Silero" (he is fine-tuning Silero on his own
mics and non-speech sounds). Config `vad_custom_path` (default `""`): a Silero-format ONNX file.
`vad.select(path)` returns the model to run: the custom file when `vad.check()` passes, else the bundled
one plus the error. `check()` builds a `sherpa_onnx.VoiceActivityDetector` from the file and feeds 1 s of
zeros; any exception means "not usable". No SHA pin on the custom file. `Controller.apply_vad` (start-up,
the Use-it switch, the Noise filter, a new path) calls `select`, so the live detector uses the custom file;
on failure it logs a warning, sets `Controller.vad_error` and writes the status line, and the bundled model
runs. `calibrate.run(..., custom)` uses the same selection. UI: Models > Utilities > Silero VAD, "Custom VAD
model (Silero ONNX)": path, *Choose file…* (a bad pick is refused with the reason and not saved), *Clear*, and
an "Active:" line (bundled, or the custom file's name). The threshold dial and window size are Silero's
(512 samples at 16 kHz) whatever the file, so a fine-tune must keep that interface. Deliberately not in
`/v1/app/settings` (it leaves paths out, `ui/api_control.py`). Android has none (no Silero there, B-71a).
Tests: `tests/test_vad.py` (a tmp copy of the bundled file loads and is used; a garbage file, a missing
file and an empty path fall back). Verified (V): those tests and the row's labels off-screen; not seen in
the running app, and not tried with a real fine-tune (I).

## Floating overlay (0.3.0, 2026-10-20)

Daniel: "an optional overlay to match the android app". `ui/overlay.py`. Config `overlay`
(`off` | `finishing` = only from Stop until the last words are in, then the check; the default for new
installs since 1.029, B-102 | `active` = while a take is open, busy or just inserted | `always` = also an idle
mic button; the tray's Show overlay toggles `always`/`off` and is ticked only for `active`/`always`), `overlay_pos` (the mic square's top-left in screen coordinates; `None` = bottom
centre, 72 px above the work area), `overlay_opacity` (idle only). The Controller pushes one dict
(`_overlay_push`) on every state change and at 15 Hz while recording (level, seconds). Model
loading counts as idle for the overlay, so start-up doesn't show "Transcribing…". Overlay
actions: `toggle`, `pause` (`Recorder.pause/resume`, which closes the mic stream), `retake`
(cancel + start), `discard` (cancel). It is painted by hand (no child widgets), so nothing in
it can take focus.

**Why a child process on Wayland.** The overlay must never take keyboard focus: the paste goes to
the focused window. xdg-shell lets a client neither position a toplevel, nor keep it above other
windows, nor map it without focus (Mutter focuses new windows; Qt's
`WindowDoesNotAcceptFocus` has no Wayland equivalent). wlr-layer-shell would do it but GNOME
doesn't implement it and PySide6 has no LayerShellQt binding. So on a Wayland session
`OverlayHost` starts `python -m hebrish.ui.overlay` with `QT_QPA_PLATFORM=xcb` and
`PYTHONPATH` = the parent's `sys.path` (the .deb's `/usr/lib/hebrish` is only on the path via
the launcher script). There the window has `X11BypassWindowManagerHint`, i.e. override-redirect:
XWayland compositors map those where they ask, above managed windows, and never focus them. The
main window stays native Wayland. Protocol: JSON lines; the parent sends only changed keys (the
full state on a (re)start), the child sends `{"action": …}` and `{"pos": [x, y]}`; EOF on stdin
quits it; it is restarted up to 3 times. On Windows and X11 sessions it runs in-process
(Windows: `WindowDoesNotAcceptFocus` = `WS_EX_NOACTIVATE`). With Wayland and no `$DISPLAY` the
overlay is unavailable and Settings says why.

Verified 2026-10-20 (V): all states render off-screen (`QT_QPA_PLATFORM=offscreen`); clicks and
drags map to actions and positions, and the child protocol round-trips (`tests/test_overlay.py`,
skipped on Linux CI, which has no PySide6); the child starts on xcb under KDE Plasma Wayland
with the bypass flag set (no window mapped). **Not yet verified live (I):** placement, stacking
and no-focus on KWin and Mutter, and how it scales under GNOME fractional scaling (XWayland
windows may be blurry or sized at 1x there). Run it once on each before relying on it.

## Wayland (0.3.0, 2026-10-20)

Ubuntu 26.04 defaults to GNOME on Wayland; Daniel's machine is KDE Plasma on Wayland. How
each part works there:

| Part | Wayland route | Status |
| --- | --- | --- |
| Main window | native Wayland (Qt `wayland` plugin). The .deb now Depends on `qt6-wayland`: without it Qt silently falls back to XWayland | (V) KDE |
| Window icon / grouping | `app.setDesktopFileName("hebrish")` = the xdg app_id, matching `hebrish.desktop` | (V) KDE |
| Raising the window from a second launch | the second instance forwards its `XDG_ACTIVATION_TOKEN` over the local socket (`show <token>`); the first puts it in its environment, where Qt's Wayland plugin uses it once for xdg-activation. Without a token, compositors refuse to raise and may only flash the taskbar entry | (I) |
| Hotkeys | evdev from `/dev/input` (needs the `input` group): compositor-independent, reports release | (V) KDE; (I) GNOME, same kernel path |
| Paste | Ctrl+V through a uinput device | (V) KWin; (I) Mutter, same kernel path |
| Clipboard while unfocused | `inserter_linux.clipboard_command()`: first `refresh_session_env()` (an autostarted app can lack the display variables: `docs/debug-log/2026-11-25-autostart-before-display.md`), then `wl-copy` only where the compositor advertises `zwlr_data_control_manager_v1` (wlroots, Hyprland), checked by `wayland_globals()`; everywhere else `xclip` first (KWin 6.6, Mutter), because Ubuntu's wl-copy 2.2.1 can't use `ext_data_control_manager_v1` and its fallback grabs focus with a temporary toplevel. See "Paste flicker on KDE (0.7.4)" and `docs/debug-log/`. The .deb Depends on both. A paste (not the Clipboard output) runs the tool in the foreground and ends it 1.5 s after the chord (`copy_for_paste`, `release_later`), so it doesn't keep owning the X11 clipboard (`docs/debug-log/2026-10-24-xclip-holds-clipboard.md`) | (V) KDE 6.6; (I) GNOME; release (I) live |
| Overlay | XWayland override-redirect child, above | (I) live |
| Splash | a normal toplevel; the compositor places it (usually centred) | (V) KDE |
| Tray | StatusNotifierItem over D-Bus. Ubuntu's GNOME shows it through its default-enabled AppIndicator extension; stock GNOME without that extension has no tray (close leaves the app running: start it again or use `hebrish --toggle`) | (V) KDE; (I) Ubuntu GNOME |

## Findings

(0.1.0, still valid.) Since 0.2.0 the venv and `.deb` use apt's PySide6, not GTK; the `/usr/bin/python3` requirement below stands.


- **Tail padding is required (V).** With less than 0.6 s of silence after the last word,
  Parakeet (v4, sherpa-onnx int8) dropped the *whole final sentence* of a chunk, not just
  the last word. Measured on an 8-sentence, 56 s concatenation: the chunk ending 0.1 s after
  sentence 4 lost it entirely. 0.3 s of padding was not enough, 0.6 s and 1.0 s were.
  `TAIL_PAD_S = 1.0`. This matters beyond chunking: releasing push-to-talk right as you
  finish speaking produces exactly that audio.
- **Short pauses between sentences swallow speech (V, 2026-10-18, 0.2.0).** In one decode,
  sentence A + 0.3 s + sentence B lost the first half of B ("Hi Dana, I wanted to thank you
  for recommending the mehanechet"), though B decodes perfectly alone. Gaps of 0.6, 1.0
  and 2.0 s lost nothing. It isn't the chunker or MP3: it reproduced with WAV and no
  chunk boundary. `engine.stretch_pauses` pads every inner quiet run of 0.12–0.6 s to
  0.6 s. Sentences recovered, out of 8 hard words in an 8-sentence, 53 s file:

  | Input | Plain | min_run 0.12 | 0.2 | 0.25 |
  | --- | --- | --- | --- | --- |
  | 0.3 s gaps | 6 | **8** | 8 | 7 |
  | 0.2 s gaps | – | **7** | 7 | 7 |
  | no gaps | 6 | **7** | 6 | 6 |
  | MP3 of the above | 7 | **7** | 6 | 6 |

  With 0.12, the only single-sentence clip whose transcript changed got better
  ("Bokartov" → "Boker Tov"). The audio decoded grows by ~1.2×. "Quiet" is adaptive:
  below 15% of the way from the 10th to the 90th percentile frame RMS. The test clips are
  trimmed training recordings joined back to back, which is harsher than natural speech
  (I: real pauses are usually longer, so the gain may be smaller in practice).
- **Identical repeated audio collapses (V, harmless).** Six back-to-back copies of the same
  waveform decode as about two sentences even without chunking. It is a test-input artifact
  and has nothing to do with the splitter. Test long takes with *distinct* sentences.
- Long takes were decoded in ≤30 s pieces, cut at the quietest 100 ms window in the last
  5 s of each piece. The 56 s test decoded in 4.4 s on the laptop CPU (V). **Replaced in 0.4.0**
  by pause cuts every ~10–25 s: see "Live insertion and pause cuts".
- **Inference speed review (V, 2026-10-21, Sabich v1.0, sherpa-onnx 1.13.8, Ryzen 7 5700U).**
  Nothing changed; recorded so it isn't re-measured. (1) `decode_stream` releases the GIL:
  a Python thread ticking every 5 ms during a 20 s decode saw at most a 24 ms gap, so a
  live-insertion decode doesn't starve the sounddevice callback. (2) Batching pieces with
  `decode_streams` is no faster and changes output (six 7–10 s clips: 4 threads 3.65 s
  sequential vs 5.02 s batched, 8 threads 4.66 vs 4.30; 1 of 6 transcripts differed, from the
  padding). Keep one piece at a time. (3) Threads on 48 s of speech, min of 3: 2 → 7.22 s,
  4 → 4.91, 6 → 4.69, 8 → 4.43, which confirms the auto default (`config.threads`). Single
  runs vary by ±0.5 s, so compare minima of several runs.
- **The venv must use `/usr/bin/python3` (V).** `uv venv --system-site-packages` without
  `--python` picked a uv-managed 3.13, and then `gi` and `evdev` (distro packages built
  for 3.14) didn't import. `install.sh` pins the interpreter.
- **`install.sh` and `pipefail` (V):** `ldconfig -p | grep -q` reported libportaudio as
  missing when it was installed. `grep -q` exits on the first match, `ldconfig` gets
  SIGPIPE, and the pipeline fails. Use a here-string instead.
- **Paste, not typing (V).** Typed keycodes are turned into characters by the active
  layout, so with Hebrew selected "pensia" would come out in Hebrew letters. A Ctrl+V
  keycode works on any layout. The uinput paste reached a focused GTK window on KWin
  Wayland (V). Terminals need `ctrl+shift+v` (set *Paste shortcut*); per-app detection
  is deliberately left out.
- `/dev/uinput` on this machine is `root:input 0660` plus a logind uaccess ACL for the
  seat user, so it is writable without udev rules (V). Other distros may need a rule (I).
- evdev reading is non-exclusive: the hotkey also reaches other apps and other dictation
  tools. Voxtype on the same machine and Parlance both use F13, so Hebrish's default is F14
  (since 0.2.0). Pick a different key if another tool uses it.
- The hotkey listener ignores its own uinput device by name (`OWN_DEVICE_NAME`,
  `hebrish-keyboard`), and Parlance's (`parlance-keyboard`), via `IGNORED_DEVICES`.
  Otherwise it would hear its own, or the other app's, paste chord.
- With a modifier as the hotkey (e.g. Right Ctrl), pressing another key while holding it
  cancels the take, so Right-Ctrl+C stays a shortcut.
- `libayatana-appindicator is deprecated` is printed at startup. It is harmless: the GIR
  binding for the -glib replacement isn't packaged on Ubuntu yet (I).

## File pieces (1.050, 2026-11-29)

Whole files and whole takes (`split_points`: the Transcription tab, the local API, Benchmarks and the Hebrish
server, which runs this package) are cut at a pause into pieces of about 60 s (`FILE_PIECE_S`), forced at
75 s. Live insertion keeps `PIECE_S` = 10 s, because there the text has to arrive while you talk. Android's
file transcription follows the same rule (`Recorder.FilePieces`).

Why (V, measured). One 40-minute spontaneous voice note, Sabich v6.0 int8, sherpa-onnx on 4 CPU cores, 3
threads, through `tm.run` with Silero VAD at 60. No reference transcript, so this counts sentence ends that
fall on a function word ("but.", "the.", "that."): each one is a full stop the model put at a mid-sentence
pause because the piece ended there.

| File pieces | Pieces | Function-word stops | Sentences | Realtime | Peak RSS |
|---|---|---|---|---|---|
| 10 s (up to 1.049) | 325 | 90 | 379 | 9.9x | 2.6 GB |
| 30 s | 83 | 28 | 227 | 10.8x | 2.1 GB |
| **60 s** | 40 | **14** | 183 | 10.4x | 2.6 GB |
| 120 s | 20 | 13 | 171 | 7.6x | 2.7 GB |
| 170 s | 14 | 13 | 173 | 8.4x | 3.7 GB |
| 120 s, fp32 export | 20 | 14 | 195 | 8.4x | 4.4 GB |

Word choice moved too: 60 s pieces agree better with a full-attention GPU decode of 600 s chunks (4.3% of
words differ vs 6.1% for 10 s pieces). Beyond 60 s nothing improves and decoding slows. fp32 is no better
than int8 once pieces are long, so the int8 build stays. The int8 export cannot decode more than about
200 s at once (an Add-node broadcast error at 2,513 encoder frames), so the 75 s maximum is safe. The cut
is still live_cut's (longest quiet run in the last 6 s, never in the lead-in, a forced cut only after 15 s
with no pause), so the 0.4.0 lesson (pause cuts, not quietest-100-ms cuts every 30 s) still holds.

## Releasing

1. Write `../.github/desktop-release-notes.md` (first line `**<ver>: …**`).
2. `scripts/release-tag.sh desktop <ver> --push` (repo root). It sets `__version__`, commits
   only that file and the notes, makes the annotated tag `desktop-v<ver>` and pushes both.
   **The tag is the version's source of truth** (Daniel, 2026-10-21: "using tags to have
   consistent versioning"): the script refuses a version that isn't newer than the last tag,
   and CI's first step, "Tag matches version", fails a tag that differs from `__version__`; the
   Windows job `needs` it, so a mismatched tag never produces a release. Don't tag by hand.
   (Tags need `-a`: plain `git tag` fails here with "no tag message?" because of the git
   config, seen 2026-10-21.) CI (`.github/workflows/desktop.yml`) then runs the tests on
   Linux and Windows (Linux CI has no PySide6: a test importing `hebrish.ui` must
   `pytest.importorskip("PySide6")`, or the tag fails, as 0.7.1's first tag did on 2026-10-22, and likewise `importorskip("sherpa_onnx")` for a test that runs a
   sherpa-onnx model: Linux CI installs neither, 1.010's first tag failed on `test_vad.py`, 2026-10-29;
   that tag was deleted and re-made, since nothing had been released from it), then (job `deb`,
   since 1.014) builds the .deb with `./build-deb.sh` in an `ubuntu:26.04` container, so it is
   pinned to 26.04's python3 (3.14) as before, installs it in that container and runs
   `hebrish --selftest` (offscreen, against a system PulseAudio: PortAudio won't initialise
   without a sound server), attests it, and creates the release with the .deb attached.
   Up to 1.013 the .deb was built by hand on the maintainer's machine; 1.013's never was, so 1.013
   reached only Windows (found 2026-10-31).
   That tag is a **beta** release (title "(beta)"; the default, with Android's APK).
3. **Stable: promote a beta to every platform** (Daniel, 2026-10-31, R-2026-10-31-9; replaces
   "Windows only on request" and its `windows` input): `gh workflow run desktop.yml -R
   Hebrish-ASR/Hebrish-App -f stable=true -f tag=desktop-v<ver>` runs the tests at that tag, builds
   the AppImage (jobs `appimage`, `appimage-test`; see "AppImage") and the Windows zip
   (PyInstaller, the frozen exe's `--selftest`), and only when both pass (job `promote`) attaches
   them to the existing release and retitles it "(stable)". It never creates a release. Without
   `tag` it is a dev build (artifacts only). Then publish on the CDN: overwrite
   `apps/linux/Hebrish-latest-x86_64.AppImage` **and** `apps/linux/Hebrish-latest-x86_64.AppImage.zsync`
   (both in the `appimage` artifact; the AppImage's update information names that .zsync) and
   `apps/windows/Hebrish-latest-windows-x64.zip`, and set `files.appimage` (url, name, platform
   "Linux x86_64, AppImage", size, sha256, version) and `files.windows` in `downloads/latest.json`.
   `/get/appimage` works with no site change (api/get.mjs reads any key). Since 2026-11-27 the AppImage part is scripted: download the run's `appimage` artifact and run
   `with-secrets scripts/publish-appimage-cdn.sh <dir>/Hebrish-<ver>-x86_64.AppImage <dir>/Hebrish-latest-x86_64.AppImage.zsync v<ver>`
   (repo root; `DRY_RUN=1` first); the Windows part is `scripts/publish-windows-cdn.sh` (see "Windows"). Until a stable is cut,
   `files.appimage`/`files.windows` keep naming the last stable; the AppImage and Windows builds
   check only their own key, so they are never offered a beta.
3a. Beta .deb on the CDN (2026-11-13): `gh release download desktop-v<ver> -p "*.deb" -D dist`, then
   `with-secrets scripts/publish-ubuntu-cdn.sh dist/hebrish_<ver>-1_amd64.deb v<ver>` (repo root): overwrites
   `apps/ubuntu/hebrish-latest-amd64.deb`, sets `files.ubuntu` in `downloads/latest.json`, checks the public
   sha256. `DRY_RUN=1` prints the new manifest only.
4. Publish the .deb to the APT repository (download it from the release first: `gh release download desktop-v<ver> -p "*.deb" -D dist`): `with-secrets scripts/publish-apt.sh ../dist/hebrish_<ver>-1_amd64.deb`, run from `desktop/` (the script is
   `desktop/scripts/publish-apt.sh`, not the root `scripts/`; 1.035's first run from the root failed on that) (credentials from Infisical since 2026-10-25)
   (see "APT repository" below). Do it after the CDN upload and `latest.json`, so the in-app
   update notice never points at a version apt can't yet fetch.
   It downloads the whole pool to `mktemp -d`; on 2026-10-29 (1.011) that failed with `Disk quota
   exceeded` on `/tmp` (tmpfs, per-user quota) before anything was uploaded. Run it with
   `TMPDIR=<dir on a disk with ~100 MB free>` when `/tmp` is tight.
5. Screenshots: `.venv/bin/python scripts/screenshots.py`, then upload them (see
   "Screenshots and the AppStream listing").

The download links live in these places. Update them when a version changes:
- the root README;
- the project hub `English-Hebrew-Codeswitching-Parakeet-Finetune` README;
- the HF model card;
- `Speech-Tech-Index`;
- `English-Hebrew-Code-Switching-Index` (README and `data/index.json`).

The package has `Conflicts`/`Replaces` on the predecessors (`voice-to-hebrish`,
`codeswitch-dictation`, and `parakeet-dictation` from Parakeet-Type-Ubuntu), so only one Linux
dictation app is ever installed (the separate `parlance` package is not a predecessor and is deliberately not listed: see "Hebrish and Parlance"). On first start (no `~/.config/hebrish/config.json` yet, and nothing imported from Parlance),
`config.migrate_legacy()` copies Voice To Hebrish's (or Codeswitch Dictation's) settings and transcript history, and
**moves** its downloaded versions into `models/codeswitch/`, then selects that model, so
nothing is downloaded again.

**Trap (V, 2026-10-18, seen when Codeswitch Dictation 0.1.0 became Voice To Hebrish 0.2.0):** if the old app is
still running when the new one first starts, the move pulls the model out from under it. The
old app then sees no model and downloads 660 MB again into its own folder. Quit the old app
(and purge its package) before the first Hebrish start.

## Windows: installer that updates itself, and the Microsoft Store (2026-11-17, first in 1.041)

Until 1.040 Windows was a portable zip only; its update check linked to the download page, so Windows users
stayed behind (1.026 while the .deb was at 1.040). Daniel, 2026-11-17: a proper installer that updates with no
user action, plus the Microsoft Store, unsigned for now ("whatever is quickest and simplest"). Research and
sources: `research/windows-distribution/README.md`.

One PyInstaller folder (`dist\Hebrish`, job `windows` in `.github/workflows/desktop.yml`) is shipped three ways;
`app_update.install_method()` tells them apart at run time:

| Form | Method | Updates | Built by |
| --- | --- | --- | --- |
| Velopack installer `HebrishDictation-stable-Setup.exe` | `velopack` (`<root>\current\Hebrish.exe` with `<root>\Update.exe`) | itself, silently | `vpk pack` |
| MSIX (Microsoft Store) | `msix` (exe under `\WindowsApps\`) | the Store | `packaging/windows/msix/make_msix.py` + `makeappx` |
| Portable zip | `windows` | link to the download page (now the installer) | `Compress-Archive` |

**Velopack.** `vpk` (a .NET tool) and the PyPI `velopack` package are both pinned to 1.2.161 and must stay equal.
packId `HebrishDictation`, never `Hebrish`: Velopack installs to `%LOCALAPPDATA%\<packId>`, and
`%LOCALAPPDATA%\Hebrish` is the data folder (models, history). Per-user, no admin; Start menu and desktop
shortcuts; Apps & Features entry. Versions: Velopack needs SemVer, so `M.NNN` maps to `M.N.0`
(`app_update.velopack_version`, 1.041 → 1.41.0; the counter is always three digits, so order holds).
- `packaging/windows/launcher.py` runs `velopack.App().run()` before anything else (not in MSIX): it handles
  Velopack's install/update/uninstall hook arguments and applies an update downloaded earlier (auto-apply on
  startup).
- `Controller.check_app_update` (method `velopack`) calls `app_update.velopack_stage()` on a thread: check the
  feed `https://cdn.hebrish.app/apps/windows/velopack/` (channel `stable`, User-Agent header because Cloudflare
  403s unknown agents), download (deltas when the previous full package is in the feed). The new version installs
  at the next start; one quiet notification per version; the tray's "Restart Hebrish to finish updating" applies
  it at once (`velopack_restart`: `wait_exit_then_apply_updates(restart=True)`, then quit). A check from the menu
  while idle asks to restart. It never reads `latest.json`.
- `HEBRISH_VELOPACK_FEED` overrides the feed (CI only).
- CI (V, run 44104121375, 2026-11-17): installs Setup.exe with `--silent`, self-tests the installed copy
  (`install: velopack`), then packs N+1 into a copy of the feed, serves it on `127.0.0.1:8765`, runs
  `Hebrish.exe --velopack-update` (stage + apply after exit) and checks `current\sq.version` names N+1: 1.40.0 →
  1.41.0 by delta, passed. Not yet tested on a real desktop: the tray notification, restart from the tray,
  SmartScreen on the unsigned Setup.exe.
- Unsigned: SmartScreen warns on first install; updates after that are silent. Azure Artifact Signing is not open
  to individuals outside the US/Canada (research).

**MSIX (Store).** Full trust (`runFullTrust`), microphone capability, alias `hebrish.exe`, a `StartupTask` (off by
default; the user turns it on in Windows Settings → Apps → Startup). A packaged app's HKCU Run key is private, so
the tray's "Start at login" item is disabled there and names the Settings page. The StartupTask can't pass
`--hidden`: `winstore.started_at_login()` (pywinrt) checks the activation kind so a login start goes to the tray.
Writes to `%LOCALAPPDATA%`/`%APPDATA%` are redirected per package and deleted on uninstall (the models too).
Identity comes from repository variables `MSIX_NAME`, `MSIX_PUBLISHER`, `MSIX_PUBLISHER_DISPLAY` (Partner Center →
Product identity, once the name is reserved); unset, dev placeholders. The `msix` artifact is unsigned: the Store
signs what it is given. CI signs a copy with a throwaway self-signed certificate, installs it and self-tests it.

**Publishing a stable Windows release:** after the promotion run passes, download its `velopack` and
`windows-build` artifacts and run `with-secrets scripts/publish-windows-cdn.sh dist/velopack <zip> v<ver>` (repo
root; `DRY_RUN=1` first). It uploads the feed (feed files last), `apps/windows/Hebrish-Setup-latest.exe`
(`files.windows`, which `hebrish.app/get/windows` follows) and the zip (`files.windows_zip`). The Store: upload the
`msix` artifact in Partner Center as a new submission.

### Microsoft Store updates (2026-11-27)

The first Store submission (MSIX, product id `9N2TV8HPQ6LH`, listing https://apps.microsoft.com/detail/9n2tv8hpq6lh) was
certified and published on 2026-11-18. Later versions don't need a hand upload: the `store` job in
`.github/workflows/desktop.yml` runs after `promote` on every stable promotion and submits the `msix` artifact with the
Microsoft Store Developer CLI (`microsoft/microsoft-store-apppublisher@v1.1`, `msstore publish <msix> -id <product id>`).
Microsoft still certifies each update (automatic for a full-trust MSIX like this, usually hours, up to a few days), so
the Store can trail the Velopack installer. Setup, once: a Microsoft Entra app registration, added in Partner Center →
Account settings → User management → Microsoft Entra applications with the **Manager** role, and repository secrets
`MSSTORE_TENANT_ID`, `MSSTORE_SELLER_ID`, `MSSTORE_CLIENT_ID`, `MSSTORE_CLIENT_SECRET` (optional variable
`MSSTORE_PRODUCT_ID`). Without the secrets the job prints a notice and the msix is uploaded by hand as before.
Not yet run (I): no secrets set on 2026-11-27.

Store update log (by hand in Partner Center while the secrets are unset; maintainer skill `store-submission`):
- 2026-12-06: desktop 1.055 (msix `1.55.0.0`), Submission 2, replacing 1.41.0.0, submitted for certification. Fixes the start crash of every Store install since 1.041 (`docs/debug-log/2026-12-06-windows-store-keyerror-msix.md`). The agent cannot attach the package itself: the browser extension's upload limit is 10 MB and the msix is about 110 MB, so the maintainer drags it in.

## AppImage (B-80, 2026-10-31, first in 1.017)

One file for Linux beyond Debian/Ubuntu (R-2026-10-31-8). Build: `desktop/build-appimage.sh`,
launcher `packaging/appimage/AppRun`, CI jobs `appimage` (ubuntu:22.04) and `appimage-test`
(fedora:43, `--appimage-extract-and-run --selftest`, must print `install: appimage`).

- **Python:** uv's python-build-standalone 3.12, copied whole into `usr/python` (relocatable).
  Only `strip --strip-debug` on its libraries: `--strip-unneeded`, or stripping the executable,
  broke it ("symbol lookup error", binutils 2.38). libpython stays ~32 MB.
- **Packages:** resolved from PyPI into `usr/lib/hebrish` (PYTHONPATH): the app, PySide6-Essentials,
  numpy, sounddevice, `evdev-binary` (prebuilt wheels of the `evdev` module; plain `evdev` is
  sdist-only and would need a compiler), sherpa-onnx, onnxruntime.
- **Qt is an allowlist:** Python modules QtCore/Gui/Widgets/Network/Svg/DBus, desktop plugin
  directories, platform plugins xcb/wayland/offscreen, then every `libQt6*`/ICU library in their
  ldd closure. The closure needs `realpath`: plugins resolve their deps as
  `plugins/<dir>/../../lib/...`, and a plain path match dropped XcbQpa and WaylandClient (first
  build, 2026-10-31). Quick/Qml stay because a Wayland decoration plugin links them.
- **PortAudio:** Ubuntu 22.04's `libportaudio.so.2` plus its ldd closure minus glibc, ALSA and the
  C++ runtime (it needs libjack, which needs libdb-5.3: Fedora 43 failed on that). sounddevice
  finds it with `ctypes.util.find_library`, which ignores LD_LIBRARY_PATH, so
  `packaging/appimage/sitecustomize.py` (AppImage only) answers with the bundled file when the
  system has no PortAudio.
- **xclip, wl-copy:** bundled with rpath `$ORIGIN/../lib` (+ libXmu), and AppRun puts `usr/bin` at
  the *end* of PATH, so a system copy wins.
- **Not possible from an AppImage:** the uinput udev rule (`inserter_linux.UINPUT_RULE_COMMAND` is
  appended to the "Cannot open /dev/uinput" message when `$APPIMAGE` is set; README "Other Linux
  distributions"), menu integration (Gear Lever / AppImageLauncher), in-place self-update (the app
  links to `/download#appimage`; no zsync is published).
- **In the app:** `app_update.install_method()` is "appimage" when `$APPIMAGE` and `$APPDIR` are set
  *and* the module lives under `$APPDIR` (a child process inherits the variables). `autostart` and
  `relaunch` use `$APPIMAGE`, the file, never the mount point (`/tmp/.mount_*` changes each run).
- **Update information:** `zsync|https://cdn.hebrish.app/apps/linux/Hebrish-latest-x86_64.AppImage.zsync`
  (AppImageUpdate, Gear Lever, AM). Not `gh-releases-zsync`: this repo's releases mix Android and
  desktop, so its "latest" can be an APK release. The script makes the .zsync with `zsyncmake -u
  Hebrish-latest-x86_64.AppImage` (relative to the CDN copy) and drops appimagetool's own, which
  names the versioned file the CDN doesn't keep.
- **AppStream:** `usr/share/metainfo/app.hebrish.Dictation.metainfo.xml` plus the symlink
  `hebrish.appdata.xml` (the name appimagetool and AppImageHub look for). Built with
  `--no-appstream` because 22.04's appstreamcli 0.15 rejects current tags (`<developer>`,
  `vcs-browser`); `appimage-test` validates it with fedora:43's appstreamcli, and
  `desktop-file-validate`s the desktop file.
- **Offline first start** (AppImageHub's test: X11, no network, a useful window within 30 s):
  checked 2026-10-31 in ubuntu:22.04 under Xvfb with `unshare -n` and a fresh HOME. It opens on
  Models (no model yet). It first crashed: no `/dev/uinput` in the container raises evdev's
  `UInputError`, which is not an OSError (debug log 2026-10-31-uinput-missing-crash). Also seen
  there and fixed: the Bundles card's "To download" line didn't wrap and pushed the page wider
  than the window.
- **Pinned:** appimagetool 1.9.0 and type2-runtime 20251108, sha256 in the script (unpinned,
  appimagetool downloads the runtime's moving `continuous` build).
- **Verified 2026-10-31** (local build of 1.016 + these changes, 103 MB): `--selftest` OK in
  fedora:43 (extract-and-run, PulseAudio) and natively on Ubuntu 26.04 under FUSE and PipeWire.
  Not yet seen: the GUI on a real non-Ubuntu desktop, the hotkey and paste there.

## Version footer and screenshots (0.6.3, 2026-10-21)

- **Footer**: the main window's bottom row is the status text on the left and
  `Hebrish <__version__>` on the right in brand blue, linking to hebrish.app/changelog
  (`MainWindow.version_label`, style `#footer`, `#version`). Daniel asked for the version to be
  "more prominently displayed at the bottom"; before 0.6.3 it was only on Settings and the splash.

### Screenshots and the AppStream listing

- `scripts/screenshots.py` renders Dictate, File, Models, Settings and About **off-screen**
  (`QT_QPA_PLATFORM=offscreen`, `QT_SCALE_FACTOR=2`, 1200x1440) into
  `../docs/screenshots/desktop-*.png`, so nothing appears on the desktop and no real settings
  change: config and data are a temp dir, with `~/.local/share/hebrish/models` symlinked in and
  `state.json`'s `active`/`model` copied. **Run it with `.venv/bin/python`**: system python3 has
  no sherpa-onnx (only the .deb's `/usr/lib/hebrish` does), so the model never loads and the
  script waits forever (V, 2026-10-21). The File tab shows Sabich's real output on public sample
  clip `cdn.hebrish.app/samples/clips/20261015T104852Z_zntv22.wav` ("I need to go to the iriya
  to pay my arnona bill."), never typed text. Careful: `Controller()` runs
  `model_store.prune_all()` on the symlinked real models dir, exactly as the app does at start;
  harmless only because `state.json`'s active versions are copied.
- **AppStream** (`packaging/hebrish.metainfo.xml` → `/usr/share/metainfo/app.hebrish.Dictation.metainfo.xml`):
  what Discover and GNOME Software show for the installed app: summary, description,
  screenshots, links. `build-deb.sh` stamps `<release version=$VERSION>`. Screenshot URLs are
  `https://cdn.hebrish.app/apps/screenshots/desktop-{dictate,file,model,settings}.png`: upload
  each release's files there (R2 key `apps/screenshots/`, `--cache-control "public,
  max-age=3600"`, `image/png`). `appstreamcli validate --no-net` passes (one pedantic note).
- **1.011 set (2026-10-29)**: Daniel's own captures of 1.011 on Ubuntu (1x, about 697x749,
  `magick -strip`), not `screenshots.py` renders, which still use the pre-1.0 tab names. The four
  AppStream names were kept and now hold the renamed tabs: `desktop-dictate` = Voice Typing,
  `desktop-file` = Transcription, `desktop-model` = Models, `desktop-settings` = Settings (top).
  New: `desktop-{utilities,history,dictionary}` and `desktop-settings-{microphones,action-keys,sounds,updates}`.
  `desktop-about` and `desktop-choose` are still the 0.6.3 renders. All eleven are on the CDN under
  `apps/screenshots/`; hebrish.app `/download#ubuntu` and the `Hebrish/Sabich` and `Hebrish/Jachnun`
  cards use them.
  Not done: DEP-11 metadata in the APT repo, which software centres would need to show the
  listing **before** install; today it appears once the package is installed.

## APT repository (2026-10-21)

Ubuntu users get app updates through apt, Discover or GNOME Software instead of reinstalling
the .deb (Daniel, 2026-10-21). Flatpak and Snap were rejected: the app reads `/dev/input`
(hotkeys) and writes `/dev/uinput` (paste), which a sandbox only allows with `--device=all`
plus the `input` group (Flatpak) or classic confinement (Snap), so neither gains anything.

| | |
|---|---|
| URL | `https://cdn.hebrish.app/apt`, suite `stable`, component `main`, `amd64` (R2 bucket `hebrish-cdn`, prefix `apt/`) |
| Signing key | RSA 4096, no expiry, no passphrase, UID `Hebrish APT Repository <info@hebrish.app>` (project identity, no personal name), fingerprint `4745D63577C81400DBB743DFDBD1F5A22CA1B27B` |
| Private key | 1Password "Hebrish APT signing key" (`htiwosgw63aj7hjlsteawbe6ua`), vault "API Keys & Programmatic", field `private_key` (armored); `op` returns it wrapped in quotes, the script strips them |
| Public key | `packaging/apt/hebrish-archive-keyring.{gpg,asc}`, published at `apt/hebrish-archive-keyring.{gpg,asc}` |
| Setup | `packaging/apt/setup.sh`, published at `apt/setup.sh`: `curl -fsSL https://ppa.hebrish.app/setup.sh \| sudo sh` (was `cdn.hebrish.app/apt/setup.sh`, which still works) (checks the key fingerprint, writes the sources file, installs) |
| Publish | `with-secrets scripts/publish-apt.sh <deb>…` (no argument: re-sign what is in the pool) |
| Packages | `hebrish` (this repo); since 2026-11-09 `meorav` (Meorav TTS test app, `Hebrish-ASR/Meorav-App` `desktop/`); `asr-mic-tuner` (`Hebrish-ASR/ASR-Mic-Tuner`, 2026-11-29; its v3.5 to v3.7 were only published on 2026-12-08, the step had been missed); since 2026-12-08 `asr-bench-recorder` (`Hebrish-ASR/ASR-Input-Chain-Benchmark`). The script accepts only the names in its `KNOWN` list; `setup.sh` has the same list |

- **The package enrols itself (0.6.2+).** `build-deb.sh` ships the keyring at
  `/etc/apt/keyrings/hebrish-archive-keyring.gpg` and `/etc/apt/sources.list.d/hebrish.sources`
  (deb822), **both conffiles**, Chrome-style. So a .deb installed from `/get/ubuntu` gets updates
  too. A user who deletes the sources file keeps it deleted across upgrades (dpkg conffile
  rule); `apt remove` keeps both (the repo stays usable), `apt purge` removes both. The key was
  first planned for `/usr/share/keyrings` and moved before 0.6.2 shipped: there it is an
  ordinary package file, so `apt remove` would delete it while keeping the conffile sources,
  and every later `apt update` would fail on a missing Signed-By file. `setup.sh` and the manual steps on hebrish.app write a
  **byte-identical** file, so installing the package afterwards raises no conffile prompt:
  change all three together (the public `Hebrish-ASR/Hebrish-Agent-Skills` repo copies the
  manual steps too).
- **Pool**: the newest `KEEP=3` versions **of each package** (`pool/main/<letter>/<package>/`); older
  ones are deleted from R2, so apt can roll back two versions. Old versions stay on GitHub releases.
- **More than one package (2026-11-09).** Before `meorav`, the script synced and indexed only
  `pool/main/h/hebrish` and then uploaded `pool/` with `--delete`, so any other package would have
  been deleted from R2 and dropped from `Packages` on the next Hebrish release. It now downloads the
  whole `pool/`, prunes per package, and refuses to publish an index without a `hebrish` .deb
  (guard against an empty or failed pool download). Release `Description` is "Hebrish apps".
  Checked with a stubbed `aws`/`gpg` against a local fake pool: publishing meorav kept hebrish
  1.025 to 1.027; a later hebrish 1.028 dropped 1.025 and kept meorav; `foo` was refused.
- **Other packages don't enrol themselves.** Only `hebrish` ships `hebrish.sources` and the keyring
  (conffiles; dpkg refuses two packages owning one path), so `setup.sh` takes a package name:
  `curl -fsSL https://cdn.hebrish.app/apt/setup.sh | sudo sh -s meorav`.
- **ppa.hebrish.app (2026-11-29, 1.052):** the public URL of the repo. DNS: Cloudflare CNAME `ppa` → `cname.vercel-dns.com` (not proxied),
  domain added to Vercel project `hebrish-app` (the website); the website's `vercel.json` sends `ppa.hebrish.app/<path>` with a **302** to
  `https://cdn.hebrish.app/apt/<path>` and `/` to `hebrish.app/download#ubuntu`. Files still live only in R2 `hebrish-cdn/apt/`; `publish-apt.sh` is unchanged.
  apt follows the redirect and verifies the signature as before: checked with a temporary sources file `URIs: https://ppa.hebrish.app` and
  `apt-get update` into its own lists dir (InRelease and Packages fetched, signed by the Hebrish key). `hebrish.sources` (conffile) and
  `setup.sh` name ppa.hebrish.app from 1.052; an unmodified conffile is replaced on upgrade, and machines still on the old URL keep working,
  so the cdn path must never move. Why not an R2 custom domain: it maps a bucket root, the repo is under `apt/`, and a path rewrite needs a
  Cloudflare Transform Rule the gateway token can't create. A straight R2 domain (its own bucket or a rule) would remove the Vercel hop later.
- **Components (2026-11-29, 1.051):** with no package named, `setup.sh` asks on `/dev/tty` (it works under
  `curl | sudo sh`, whose stdin is the script): 1) Hebrish and ASR Mic Tuner (default), 2) Hebrish only,
  3) ASR Mic Tuner only. No terminal: both. Packages may also be named (`sudo sh -s hebrish`). Checked by
  running the question part with stdin and no tty (both), a name (`hebrish`), and an unknown name (refused);
  the tty prompt itself was not run here. `asr-mic-tuner` (Hebrish-ASR/ASR-Mic-Tuner, Architecture `all`,
  built by that repo's `release.yml` on a `v*` tag) is in `KNOWN` in `publish-apt.sh`: publish it with
  `with-secrets scripts/publish-apt.sh <dir>/asr-mic-tuner_<ver>_all.deb`. `hebrish` lists it under `Suggests`.
- **One suite, `stable`, not per-Ubuntu codenames**: the .deb is pinned to Ubuntu 26.04's
  python3 minor (see Releasing). When a second Ubuntu needs its own build, add per-codename suites
  (`resolute`, …) and point new installs at them; `stable` can stay as resolute's alias.
- **Cache consistency** (R2 behind Cloudflare, indexes cached 60 s): upload order is pool,
  `by-hash/`, `Packages*`, then `Release`/`Release.gpg`/`InRelease`, and Release sets
  `Acquire-By-Hash: yes`, so apt fetches indexes by content hash and a stale or fresh InRelease
  always finds its files. **by-hash needs SHA512 as well as SHA256** (V, 2026-10-21, apt on
  26.04): apt asks for the strongest hash listed first; with only `by-hash/SHA256` it logged
  `Ign:` for Packages and fell back to the plain path. MD5/SHA1 are left out of Release.
- **Testing without root or touching the system's apt** (V, 2026-10-21):
  ```
  T=$(mktemp -d); mkdir -p $T/lists/partial $T/cache/archives/partial
  sed "s|/etc/apt/keyrings/hebrish-archive-keyring.gpg|$PWD/packaging/apt/hebrish-archive-keyring.gpg|" packaging/apt/hebrish.sources > $T/s.sources
  O="-o Dir::State::Lists=$T/lists -o Dir::Cache=$T/cache -o Dir::Etc::sourcelist=$T/s.sources -o Dir::Etc::sourceparts=- -o Debug::NoLocking=1 -o APT::Sandbox::User=$(whoami)"
  apt-get $O update && apt-cache $O policy hebrish && apt-get $O --download-only -y install hebrish
  ```
  A clean run shows `Get:1 … InRelease` and `Get:2 … Packages` with no `Ign:` and no signature
  warning.
- Bootstrapped 2026-10-21 with 0.6.1 (which doesn't enrol itself; 0.6.2 is the first that does).

### Graphical installer for Ubuntu (2026-11-29, installer-v1.0)

`Hebrish-Installer-x86_64.AppImage` is a PySide6 window over the same setup: welcome, components
(`hebrish`, `asr-mic-tuner` ticked; `meorav` experimental, unticked; installed ones get Keep / Update /
Remove), install with progress and log, done (Open Hebrish; "Set up the noise-reduced mic" runs
`asr-mic-tuner --asr-mic-on --noise light` as the user). Source and full record: `../linux-installer/`
(its `README.md`).

- **One privileged call:** `pkexec /bin/sh <tmp>/helper.sh apply install … remove …`. The helper
  validates the names against its own allow-list and installs by running **this `setup.sh`**, so the
  repository URL, fingerprint, keyring path and sources text stay only in `packaging/apt/`:
  `linux-installer/build-appimage.sh` copies `setup.sh` and `hebrish.sources` into the AppImage at
  build time. After changing either file (e.g. the move to `https://ppa.hebrish.app`), cut a new
  installer tag so the AppImage carries it.
- **A new package** needs `components.json`, the helper's `ALLOWED` and `setup.sh`'s `case` together
  (the installer's tests fail otherwise), plus `KNOWN` in `scripts/publish-apt.sh`.
- **Release:** bump `__version__` in `linux-installer/hebrish_installer/__init__.py`, then
  `git tag -a installer-v1.N` and push it (tier small: v1.0, v1.1, ...). `.github/workflows/linux-installer.yml`
  runs unit tests, builds in ubuntu:22.04, runs `--selftest` and `--screenshots` offscreen in
  ubuntu:26.04, and creates a release (not marked latest) with the AppImage, `.sha256` and screenshots.
- **CDN:** download the asset from the release and upload it as `apps/linux/Hebrish-Installer-x86_64.AppImage`
  with its `.sha256`; then link it on hebrish.app's download page. Not scripted yet.
- Not verified in CI: pkexec, a real install/update/remove, the lock and offline paths against real apt.

## Character voices, cue bleed (0.7.0, 2026-10-22)

Daniel asked (2026-10-22) for the Voice prompts in the voices of Herman, Corn and Hilbert (My
Weird Prompts podcast characters, voice clones he owns), and reported that spoken prompts
ended up in the transcript.

- **Packs:** `data/voice/<voice>/<event>.wav`, `audio.VOICES` = herman, corn, hilbert; config
  `voice` (default herman); Settings → Sounds → Voice (enabled only when Feedback is Voice).
  The edge-tts en-GB-RyanNeural set and `scripts/make_voice.py` are gone, so existing Voice users
  hear Herman. 16 kHz mono s16 WAV, 764 KB for all three: kept as WAV because `audio.say` reads
  it with the stdlib `wave` module and the packs are tiny next to a model.
- **Generation:** `scripts/make_voice_characters.py render` (Modal python; Daniel's Modal
  account: deployed app `mwp-recording-app`, function `tts_worker`, Chatterbox) then `pick`
  (desktop venv: transcribes every take with the installed model and keeps the closest).
  Chatterbox invents words on one-word lines: the first single-take run gave "Kept that bit."
  (Copied), "Boom, it was discarded." (Discarded) and three near-silent clips. 4 takes fixed
  Herman and Corn (Corn's Resumed needed 6 more). Hilbert failed on "Copied." and "Discarded."
  even at 10 takes, so he has longer lines (`OVERRIDES`): "Dictation paused.", "Take
  discarded.", "Copied to the clipboard.". Final check (2026-10-22): every clip transcribes to
  its phrase except Hilbert's "Dictation paused." (heard as "Tatian paused.").
- **Bleed fix:** cues play through the speakers while the mic is open (start, retake, resume).
  `Controller.cue()` now returns the playback length (`audio._play` computes it), and
  `Recorder.mute(seconds)` makes `_cb` drop input until then. Applied with `CUE_MARGIN_S` = 0.15
  for output latency. The level meter still moves while muted. Not measured: the real output
  latency on Bluetooth headsets (can be 200 ms+); raise the margin if a prompt's tail still
  shows up. Test: `tests/test_live.py::test_recorder_drops_input_while_a_cue_plays`.

## Shakshuka: streaming dictation (0.7.0, 2026-10-22)

Daniel (2026-10-22): Shakshuka, the Nemotron streaming line, is the default for dictation on the
desktop; Sabich stays the default on Android and the pick for transcribing recordings
(`planning/decisions.md` D-2026-10-22-12). Background and the later "corrections" design:
`research/streaming-revision/`.

- **Engine:** catalogue engine `sherpa_online_transducer` is in `model_store.SUPPORTED_ENGINES`.
  Same four files as the offline engine; `Engine.load(..., streaming=True)` builds an
  `OnlineRecognizer.from_transducer` (no `model_type`; the 560 ms chunk size is in the encoder's
  ONNX metadata, from the export). Weights: CDN manifest `parakeet-shakshuka/latest.json`
  (Shakshuka v1.0, run `r8-nemotron-all`, HF `Hebrish/Shakshuka-sherpa-onnx-int8` @ `2cb192de`).
- **Live path:** with *Insert as you go* on (any preset; the interval is ignored), `_live_tick`
  hands everything recorded since the last tick (500 ms) to the worker, which feeds one
  `LiveStream` per take. `LiveStream.feed` returns only text up to the last space, because the
  result grows in BPE pieces ("ask Av" → "Avi for"); `finish` adds 1 s of silence
  (`TAIL_PAD_S`), calls `input_finished` and returns the rest. Pieces carry their own spaces, so
  the worker pastes them as they are, adding the trailing space only after the last one.
  Off: the whole take is decoded at Stop, as for Parakeet.
- **Append-only, verified (V, 2026-10-22, sherpa-onnx 1.13.8, CPU, 4 threads):** six
  code-switched clips from the demo Space's examples, fed in 100 ms and 500 ms steps: no update
  ever changed text already returned (greedy RNNT only appends). The worker still checks:
  if a result stops starting with what was pasted, it logs a warning and pastes nothing more for
  that text, rather than pasting a contradiction.
- **Speed (V, same machine):** decode RTF 0.19–0.22; a 500 ms feed took at most 245 ms. Driving
  the real `Controller._worker` in real time on a 9 s clip: first paste at 3.1 s ("Reminder,
  ask "), then a paste every ~0.5–1 s, each word about a second after it is spoken (a word goes
  out once the next one starts); the last word 0.6 s after Stop. Load: 3.5 s.
- **No `stretch_pauses` for Shakshuka (V):** padding short pauses (the Parakeet fix in
  *Findings*) changed 3 of 6 clips for the worse on Shakshuka: "Hi, I'm confirming" → "Hi Ann,
  confirming … tomorrow tomorrow", "Reminder, ask Avi for" → "Reminder for", and a lost final
  full stop. Raw and gain-normalised audio decoded identically. So `transcribe_chunks` skips it
  when `engine.streaming`; whole-take text then equals the live text on all six clips.
- **Silence:** 5 s of low noise produced no text, so streaming takes skip the VAD check.
- **Recommendation** (superseded in 0.7.1, D-2026-10-22-18: Sabich is the default again; see
  "Back to Parakeet" below): catalogue `recommended_by_platform` (`linux`, `windows`: `shakshuka`) is
  read by `model_store.recommended_id()` before `recommended` (still `sabich`, which Android and
  0.6.x read). A new desktop install defaults to Shakshuka; an install with a pick, or with a
  model already downloaded, keeps it (`current_id`).
- **Not done yet:** the website chooser note still says Shakshuka is not in the apps (the rules
  must match `Hebrish-App/data/variants.json`, `tests/test_shared.py`); change both at release.
  Android has no streaming engine (backlog B-13); `test_shared` allows that one difference.
  Not measured: Shakshuka's streaming WER on the full test set (ASR-Training `evaluate --stream
  70,6`), and pasting ~2 times a second into every kind of target app.

### Existing installs move to Shakshuka once (0.7.0, 2026-10-22)

Superseded in 0.7.1 (D-2026-10-22-18): those installs are moved back to Sabich once; see "Back to
Parakeet" below.

`recommended_by_platform` only decides for an install with no pick, so on its own it would leave
every existing user (Daniel included, on Sabich) where they were. Daniel, 2026-10-22: Shakshuka for
the typing mode "would make the biggest difference to speed and performance". So
`HebrishApp._streaming_default()` (called from `_first_check`, about 10 s after start, only when a
model is already active) runs once per install, guarded by the state flag
`streaming_default_0_7` in `state.json`:
- current model is already the default, or the default isn't available: set the flag, nothing else;
- Shakshuka already downloaded: `use_model` it, notify, set the flag;
- otherwise `download_model` it in the background (the current model keeps dictating) with
  `switch_after_download = (shakshuka, previous)`; `_downloaded` switches only if the pick is still
  `previous`, so a choice made during the download wins. A failed or cancelled download clears
  the pending switch and leaves the flag unset, so it is retried at the next start.
Never repeated after it succeeds: picking another model afterwards sticks. The File tab uses the
same model; a separate model per mode is I-5. Tests pass; not run interactively (I).

### Back to Parakeet; Shakshuka pastes by phrase (0.7.1, 2026-10-22)

Daniel, the same day, after dictating with 0.7.0 (D-2026-10-22-18, R-2026-10-22-37): Shakshuka was
"very jarring": text came two or three words at a time, the screen flickered on every paste, and
when he paused for thought the last words didn't come out. Parakeet did better for dictation.

- **Why the pause held words (V, from the code):** 0.7.0's `LiveStream._release` sent only text
  up to the last space, because the result grows in BPE pieces. The last word therefore waited
  for the next word to start, and during a pause nothing new arrived to release it.
- **Default:** catalogue `recommended_by_platform` is `sabich` again (copy in
  `hebrish/data/catalogue.json`). `Controller._parakeet_default()` replaces
  `_streaming_default()`: once (state flag `parakeet_default_0_7_1`), an install with 0.7.0's
  flag `streaming_default_0_7` that dictates with a streaming model is moved to the recommended
  model, downloading it in the background first if needed (same `switch_after_download` path).
  0.7.0 didn't record whether Shakshuka was its switch or the user's own pick, so both move; the
  notification says it stays downloaded. Installs that never ran 0.7.0 are left alone.
- **Release rule (`engine.STREAM_RELEASE`, config `stream_release`, default `phrase`):** because the
  result only appends, any prefix can be released and the next release continues it exactly, even
  mid-word. The first version of the rule (`, ; : . ? !`, 1.0 s pause, 4 s cap) was retuned before
  release: see "Insert-as-you-go pacing (0.7.1)" below.
- **Flicker:** fewer pastes should mean less of it, but the cause of the flicker itself isn't
  established (the clipboard tool, the compositor or the target app repainting). Not measured.
  Found in 0.7.4: it was the clipboard tool ("Paste flicker on KDE (0.7.4)").
- **Parked:** a model per mode (I-5, R-2026-10-22-38).

### Paste flicker on KDE (0.7.4, 2026-10-22)

On KDE Plasma 6.6 Wayland the focused window's title bar flickered on every paste: Ubuntu's
wl-copy 2.2.1 can't use KWin 6.6's `ext_data_control_manager_v1` and fell back to mapping a
toplevel to take focus (V). Since 0.7.4 `clipboard_command()` uses wl-copy only where the
compositor advertises `zwlr_data_control_manager_v1` (checked by `wayland_globals()`, which reads
the registry off the Wayland socket) and xclip everywhere else. Don't go back to choosing the tool
by `XDG_CURRENT_DESKTOP`: what matters is the protocol the compositor offers, and it changes with
compositor versions. Investigation, protocol trace and what is unverified:
[`docs/debug-log/2026-10-22-paste-flicker-kde.md`](../../docs/debug-log/2026-10-22-paste-flicker-kde.md).

### The user's clipboard is put back after a paste (2026-11-02, unreleased)

A paste borrows the clipboard: `LinuxInserter.insert(..., "paste", ...)` calls
`inserter_linux.KEEPER.before_paste()` (saves the clipboard's text) and `after_paste()` (restores
it `RESTORE_AFTER_S`, 1.7 s, after the chord, once `release_later` has ended the paste's owner).
Rules that must hold:

- **One save per burst.** Pastes within `RESTORE_AFTER_S` of each other (insert as you go) keep
  the first save and push the restore back; a second save would capture the previous piece.
- **A deliberate copy wins.** `copy_to_clipboard()` (the Clipboard output's whole-take copy, Copy
  buttons, `insert(..., "clipboard", ...)`) cancels a pending restore. Internal writes that must
  not cancel go through `_copy()`. With *Output → Clipboard* on, the take staying on the
  clipboard is that setting's job, not a bug.
- **Never overwrite a newer copy.** The restore runs only if the clipboard still holds the pasted
  text or is empty (no owner, no clipboard manager); text the user copied meanwhile stays.
- **Read and write without focus.** KDE: Klipper over D-Bus (`gdbus call … getClipboardContents`,
  parsed with `ast.literal_eval`; `dbus-send … setClipboardContents string:…`), because KWin's
  X11 side can hold stale text and wl-paste without wlr data-control grabs focus; on KDE Wayland
  without Klipper nothing is restored. wlroots/Hyprland: wl-paste. X11 and GNOME: `xclip -o`.
- **Text only.** An image or an empty clipboard isn't saved, so the transcript stays (as before).

Why: on KDE, Klipper refills an emptied clipboard from its history, so after the paste's xclip
ended the transcript stayed the clipboard and the user's next Ctrl+V pasted it again
([`docs/debug-log/2026-11-02-transcript-pasted-twice.md`](../../docs/debug-log/2026-11-02-transcript-pasted-twice.md)).
Windows has no restore yet.

### A take goes to the pane or window it started in (2026-11-16, unreleased; off by default since 2026-11-20)

Off by default since 2026-11-20 (`bind_pane` and `bind_window` both `false`): in use, focus being
pulled back to the window or pane a take started in made Daniel lose the one he had moved to. Text
again goes wherever focus is when each piece is ready. The code stays as an opt-in; turn either key
on in `config.json` or with `POST /v1/app/settings`.

Problem (Daniel, 2026-11-16): with Claude Code in four Konsole split panes, moving to another pane
while a take was still transcribing sent its text (and its Enter) to the wrong pane, because the
paste chord goes to whatever has focus when each piece is ready.

What it does (`hebrish/target_linux.py`, config `bind_pane`, default off since 2026-11-20):

- `Controller.start()` → `_bind_take(take)` → `inserter.bind()`: a `Binding` looks up, off the GUI
  thread, the focused Konsole window and its focused pane (`active_pane()`, about 30 ms measured).
  Not in a Konsole: the binding is `None` and everything works as before.
- Every piece (`_insert(text, job)`), Stop and send (`_send(job)`), Enter after silence and the
  replayed held Enter pass the take's binding as `target=` to `insert()`/`press()`.
- `LinuxInserter.insert` with a bound pane: `Session.sendText` into that pane, which needs no
  clipboard, no key events and no focus, so the clipboard restore isn't involved at all. Text with a
  line break is wrapped in bracketed-paste markers so it can't send the message early. A plain
  `enter` from `press()` goes as `"\r"` the same way.
- Fallback when Konsole refuses sendText (its default, see below): `Window.setCurrentSession`
  focuses the bound pane if its window has focus, then the usual paste. One notice per Konsole
  process says how to turn the setting on.
- Any app, on KWin (config `bind_window`, default off since 2026-11-20): the take's window is brought back before
  each fallback paste or key. `KWinWindow` loads the script `KWIN_SCRIPT` once per KWin session
  (`org.kde.KWin /Scripting isScriptLoaded/loadScript/start`, plugin `hebrish-take-window`,
  file in `$XDG_RUNTIME_DIR`). It registers two KWin global shortcuts with no key,
  `hebrish-bind-take-window` (keeps `workspace.activeWindow`) and `hebrish-restore-take-window`
  (makes it active again if focus moved and the window still exists). Hebrish triggers them with
  `org.kde.kglobalaccel /component/kwin invokeShortcut`, so KWin never has to call back into
  Hebrish. Then `RESTORE_WAIT_S` (0.1 s) before the chord. One window is kept, the newest take's.
  Window-level only: inside a browser the field that has focus gets the text.
- `paste last` is not bound: it pastes where you are when you press it.
- Windows: `bind()` returns `None` (no binding yet).

Konsole's D-Bus facts this rests on (Konsole 25.12.3, measured 2026-11-16): `org.kde.konsole-<pid>`
per process; `/konsole/MainWindow_<n>` exports `org.qtproject.Qt.QWidget.isActiveWindow`;
`/Windows/<n>` has `currentSession()` and `setCurrentSession(int)`, which work with defaults;
`/Sessions/<id>` has `sendText(QString)`, which is refused with `AccessDenied: Security sensitive
DBus API is disabled in the settings` unless *Configure Konsole → General → Enable the security
sensitive parts of the DBus API* is on (konsolerc `[KonsoleWindow] EnableSecuritySensitiveDBusAPI=true`;
`[General]` doesn't work; a hand edit applies at Konsole's next start). Verified end to end against an
off-screen Konsole (`QT_QPA_PLATFORM=offscreen konsole --separate --nofork` with that konsolerc in a
temporary `XDG_CONFIG_HOME`): Hebrew text and the Enter arrived in the pane through
`LinuxInserter.insert`/`press`. Assumed, not tested with two windows: `MainWindow_<n>` and
`/Windows/<n>` are the same window.

KWin measured 2026-11-16 (Plasma 6.6.6, Wayland): the script loaded through dbus-send, BIND saw the
focused Konsole (`resourceClass` org.kde.konsole), a back-to-back BIND/RESTORE was a no-op with no
script errors in the journal; binding took 76 ms (pane and window), RESTORE 108 ms with the wait.
Not tried live: RESTORE actually pulling focus back from another window (it would move focus on
the maintainer's desktop); it rests on KWin's documented `workspace.activeWindow` setter.

Wrong turns ruled out: choosing Ctrl+V or Ctrl+Shift+V by terminal (the pane route uses no chord);
the KWin window alone (doesn't separate panes inside one Konsole window, hence both); a KWin script
that reports the active window back over D-Bus, as kdotool does (needs a D-Bus service in Hebrish;
PySide6's QtDBus isn't packaged in Ubuntu: the no-key shortcuts need no reply); a Wayland input
method (exact everywhere, but a much larger build).

"Pasted twice" with *Output → Clipboard* on as well as *At the cursor* is that output by design:
it copies the whole take after the paste and cancels the clipboard restore (see above). Pane
binding with sendText doesn't touch the clipboard; the Clipboard output still copies the take.

### Insert-as-you-go pacing (0.7.1, 2026-10-22)

Daniel, the same evening (R-2026-10-22-39): with both models, insert as you go dumped text at the
wrong rhythm. Sabich's pieces took "a bit too long" and "the insertion breaks don't really make a
lot of sense"; word-by-word "is very jarring", and too long a wait leaves you "wondering if it's
actually working". Shakshuka needed the same tuning. Both are front-end only (no model change).

**Method (V).** `scripts/pace_sim.py` joins the six demo clips (131 reference words) with gaps of
quiet noise, "thinking" (0.5, 1.4, 0.4, 2.5, 0.7 s) and "flowing" (0.4-0.5 s), and plays them in
0.5 s ticks through the real cut and release code, Sabich v2.0 and Shakshuka v2.0 int8, 6
threads, on the laptop used for the other measurements here. Each clip also has ~0.5-1 s of
silence at its ends, so the real gaps are longer than the nominal ones.

**What was wrong, Sabich (V).** (1) A piece always ended with a full stop and the next started
with a capital, because each piece is decoded alone: a cut at the comma pause of "after the kids
are asleep, so nothing else is running" pasted "…asleep. So nothing else…", and "…all morning.
since my son…". These are the breaks that "don't make sense". (2) No cut before `interval` s of
audio (7 s at Normal), however long you paused, so a short sentence followed by a pause to think
stayed unpasted until you had said several more seconds.

**What was wrong, Shakshuka 0.7.1 draft (V).** Pastes swung from 1 word ("Reminder, ", "Hi, ") to
19, the 4 s cap released mid-word ("the pargit" / " for the…"), and every sentence end was
followed by a paste of a lone space.

**Changes.**
- `engine.live_split` (replaces the body of `live_cut`, which now wraps it) also returns the length
  of the pause it cut at. A pause of `LIVE_BREAK_S` = 1.0 s or more cuts at once, whatever the
  interval, once the take holds `LIVE_MIN_S` = 2 s and some speech (`has_speech` before the cut,
  and the quiet run must not start the buffer). Pauses of 0.6-1.0 s still wait for the interval.
  `split_points` (whole takes, File tab) is unchanged: it never calls with less than the interval.
- **Held full stop:** `engine.hold_stop` holds back the final `.` (and the space after it) of a
  live piece cut at a pause under 1.0 s. When the next piece arrives, `after_held_stop` joins it:
  if it starts lowercase (the model already heard a continuation) or with a word in `CONTINUES`
  (and, so, because, which, to, of, …; not "the", "it", "I", which often start sentences), the
  sentence goes on, lowercased: "asleep so nothing else". Otherwise ". " goes in front, exactly as
  before. At Stop with nothing more, the held "." is pasted. History gets the same joined text
  (`parts`). Worker tests: `tests/test_live.py::test_worker_*`.
- **Presets** shorter: Fast 3, Normal 5 (default), Relaxed 8 s (were 5, 7, 10). `config.upgrade`
  moves a stored 5, 7 or 10 to the new value of the same preset once (configs without
  `stream_release`, the 0.7.1 key); custom values stay.
- **Shakshuka `phrase`** is now (sentence marks `.?!`, clause marks `,;:`, at least 4 words before a
  clause mark, 0.8 s pause, 2.5 s cap). A sentence end goes out at once; a clause mark only once
  it makes 4 words; at a pause everything; at the cap whole words, keeping the last two back so a
  sentence's last word doesn't follow on its own. Releases end on a word or mark, never on a
  space, so each later one starts with its space and no lone space is pasted. `sentence`: `.?!`
  only, 1.2 s, 6 s. `word`: unchanged. Settings has a "Shakshuka pastes" choice now.
- The Dictate tab's text box no longer adds a space before a piece that starts with a space or a
  mark (`_append_piece`), so streaming pieces and held full stops read right there too.

**Results (V, the harness; "thinking" gaps).**

| | Before | After |
| --- | --- | --- |
| Sabich, Normal | 7 s preset; 9 non-empty pieces, 1 error / 131; 3 seams pasted as ". Capital" mid-sentence | 5 s preset; 9 pieces, 1 / 131; mid-sentence seams joined ("asleep so nothing", "Yehuda and it", "morning since my son"); real sentence ends kept |
| Shakshuka `phrase` | 21 pastes of 0-19 words (3 lone spaces), first at 3.0 s | 19 pastes of 2-11 words, every ~2-2.5 s while speaking, sentence ends at once; first at 4.5 s |
| Shakshuka `word` (0.7.0) | 62 pastes of 1-4 words | unchanged |

Sabich errors were the same at intervals 3, 4, 5 and 7 (1-2 / 131, the extra one a different
word each time), so the shorter presets cost nothing measurable here. These clips have no pauses
inside sentences longer than ~0.5 s, so the interval rarely decides a cut in them; real dictation
has more, which is where the held full stop matters most. **Not yet tried in real dictation (I).**
Known limits: a sentence that really ends at a short pause and whose next sentence starts with a
`CONTINUES` word ("So…", "And…") is joined into one sentence; a mid-sentence pause of 1 s or more
still gives ". Capital" unless the next word is in `CONTINUES`.

## Context at the seams (0.7.6, 2026-10-23)

**Report** (Daniel, 2026-10-23, Sabich, insert as you go at 5 s): text was "reaching sentence
boundaries a bit too prematurely, unless I make a conscious effort to talk really quickly", with
"capitals in the middle of sentences". His History confirmed it (V): in the 0.7.3-0.7.5 Sabich
takes, about 1.2 function words a minute came out capitalised after a word with no mark ("kind of
Dumping", "a This would be", "Some kind of"), plus false full stops ("the hardest part is. Is the
room noise?", "a YouTube. Description"). Count: `the`/`it`/`we`/`so`/... capitalised after a word
not ending in `.?!`: 134 in 110 min of 0.7.x Sabich audio.

**Cause.** Every live piece is decoded on its own, and Parakeet writes any utterance as a whole
sentence: capital first word, mark at the end. The 0.7.1 held full stop only fixed the piece *end*
when the next piece began with a `CONTINUES` word and the pause was under 1.0 s. Most bad seams
were neither: the previous piece ended with no mark at all (nothing held), and its successor began
with a capitalised ordinary word; or the pause was a 1 s+ thinking pause mid-sentence.

**Change.** `Engine.transcribe_after(samples, context)` decodes `[last CONTEXT_S = 3.0 s of the
previous piece, this piece, tail pad]` in one pass (each part through `_prepare`: shorten_silences,
normalize, stretch_pauses, as before) and keeps only tokens whose timestamp is at or after the
context length. Live cuts are the middle of a pause of 0.6 s or more, so no word straddles the
boundary. It also returns `stop`: whether the context part's text ends in `.?!`, which is the model's
own mark at the seam, decided while hearing what followed. `hold_stop` now holds the full stop at
every pause length; `after_held_stop(text, stop)` joins with `. ` + capital if `stop`, else ` ` +
the model's case; with `stop` None (no context: the first piece, a forced cut with pause 0, a
context with no speech, a piece over 25 s, Shakshuka) the 0.7.1 `CONTINUES` rule is used.
`Controller._worker` passes the previous piece as context only when it was cut at a pause.

**Measured (V)**: `desktop/scripts/seam_bench.py`, 108 clips from the benchmark test split
(clean, desktop_mic, english_control, over 3.5 s), each with one pause **inside** a sentence (0.7,
1.0, 1.4, 2.0 s in turn, before a lowercase word), four to a take with 0.8-2.0 s between
sentences, 5 s interval, 19.3 min of audio, 447 pieces, 8 CPU threads.

| | mid-sentence capitals | false stops | lost stops | WER | decode s |
| --- | --- | --- | --- | --- | --- |
| 0.7.5 rules | 73 | 27 | 12 | 6.38% | 119 |
| 0.7.6, CONTEXT_S 2.0 | 28 | 11 | 22 | 6.65% | 141 |
| **0.7.6, CONTEXT_S 3.0** | **30** | **10** | **19** | **6.07%** | **145** |
| 0.7.6, CONTEXT_S 4.5 | 28 | 10 | 22 | 6.53% | 162 |
| whole take at Stop (live off) | 45 | 17 | 8 | 11.63% | 87 |

Counts are against the reference with case: many of the remaining "capitals" are names the
reference writes in lowercase or vice versa (Erev Chag, FFmpeg), the same in every setup. The
cost: about 21% more decode time, and more lost stops (12 to 19): with context the model sometimes
runs two sentences together at a 1-2 s gap. Not yet tried in Daniel's own dictation (I); the
History count above is the number to recheck after a day of use.

Android had no seam handling (segments joined with a space): the same design went to Android
0.8.2 (`android/docs/maintaining.md`).

## Clipped words at the seams (desktop 1.006, Android 1.005, 2026-10-27)

**Report.** Daniel's first Android history export (2026-10-27; 460 rows, Android 0.8.2 to 1.004,
Sabich v2.0 and v2.1; private HF dataset `danielrosehill/Daniel-Android-Transcript-Exports`,
reviewed with the asr-dev skill `android-history-review`) had words missing their first pieces:
"lude" (include), "chnically", "emically", "ividual", "akes" (makes), "oud" (cloud). 9 of the 10
were in takes cut into segments, the first word of a piece decoded with context; one-piece takes
had almost none.

**Cause.** `transcribe_after` (and Android `Transcriber.transcribeAfter`) kept the tokens from the
first one timed at or after the end of the context. Token timestamps are encoder frames (80 ms),
and the first BPE pieces of the piece's first word can be timed in the frame before that point;
they went with the context, and only the word's tail was kept. Reproduced on the desktop engine
(`Sabich v2.1-b6a5004bfe0d`): 59 test-set clips, each decoded after the previous clip plus 0.8 s
of silence, gave "'re driving up" for "We're driving up"; the other first-word differences were
only the context's own mark (". Reminder"), which `after_held_stop` already strips.

**Fix.** `engine.seam_split(tokens, times, at)` (Android `Transcriber.seamSplit`): after finding
the first token timed at or after `at`, step back while that token continues a word (starts with
a letter, digit or apostrophe, i.e. no leading space) to the token that starts it. Context words
cannot reach `at` (cuts are in a pause of 0.6 s+ and trim keeps 0.35 s), so the word stepped into
always belongs to the piece; punctuation tokens are not word pieces and stay with the context.
Same 59 seams after the fix: 0 first words lost. Tests: `desktop/tests/test_seam_split.py`.
Measure it again on the next export with `review_export.py seams` (fragments per 1k words,
segmented vs one-piece takes).

## Personal dictionary (0.8.0, 2026-10-23)

Words the user wants written their way (names, brands, Hebrew terms in their romanization), each
with optional "heard as" phrases (what the model writes instead). Request R-2026-10-22-32, backlog
I-13. The rules, and why it corrects the model's text after decoding instead of biasing the decoder
(sherpa-onnx `hotwords` would need `modified_beam_search`, unverified for NeMo transducers), are
shared with Android: [`../../shared/personal-dictionary.md`](../../shared/personal-dictionary.md).

- **Code:** `hebrish/dictionary.py`: `load`/`save` of `<config>/dictionary.json`
  (`{"schema": 1, "words": [{"word", "heard": [...]}]}`, written with `config.save_json`, so
  atomic and UTF-8), and `compile(entries)`, which builds one regex (alternatives longest source
  first, `(?<!\w)…(?!\w)` boundaries, IGNORECASE) and returns `text -> text`, or `str` when the
  dictionary is empty.
- **Where it applies:** `Controller._worker` compiles it once per take into `fix`, next to ALL
  CAPS' `out`. Parakeet: each piece after the seam rules and the held full stop
  (`fix(text[:-1] if held else text)`), so `hold_stop`/`after_held_stop` still see the model's
  text. Shakshuka: each released piece of whole words; `stream.sent` (the release bookkeeping)
  keeps the raw text, and a replacement never touches the spaces around a match, so the
  trailing-space check still holds. The File tab (`ui/transcribe.py`) applies it to each chunk.
  A heard-as phrase split across two pieces (insert as you go) is not replaced.
- **History gets the corrected text** in normal case (unlike ALL CAPS): History is the fallback
  for lost text, so it holds what was meant. The cost: History's "original" next to a Correct is
  no longer pure model output for dictionary words; the dictionary file itself is the better list
  of words the model gets wrong (T4 in the website repo's `project-context/tasks.md`).
- **UI:** a Dictionary tab after History: add (word + comma-separated heard as; adding a word again
  replaces its entry), a table, Remove. Saved at once, used from the next take.
- **Verified (V):** `tests/test_dictionary.py` runs every case in `shared/dictionary-cases.json`,
  the file round trip, the worker (dictionary before ALL CAPS, History in normal case) and the tab
  off-screen; the tab was also rendered off-screen and looked at. **Not verified (I):** a real take
  on Ubuntu or Windows.

## Overlapping takes (1.001, 2026-10-24)

R-2026-10-24-6, B-43; story in `docs/debug-log/2026-10-24-record-ignored-while-transcribing.md`.
**Rule: a record press is never silently dropped because a take is still transcribing.**

- `Controller.pending` counts stopped takes whose final text hasn't landed; `queued_ok` is true
  when idle, or busy only for that reason (not while `loading` a model). `start()` checks it.
- The decode worker is one thread with one queue, so overlapping takes need no new machinery:
  the earlier take's final job is ahead of the new take's pieces. Discards mark `_dropped`; the
  worker decodes any take not in it (`live`). Don't go back to "live = latest take id": with
  overlap, the latest take is not the only one still owed text.
- `_done` never leaves `recording`; otherwise it goes to `busy` while `pending`, else `idle`.
- The Dictate tab's text block starts on `take_began` (emitted by the worker), so text arrives
  grouped by take even when they overlap.
- Cues after a take (`_feedback`) mute the recorder if the next take is already recording.

## Microphones: remembered, named, preferred order (B-47, 2026-10-25)

R-2026-10-25-2. `hebrish/mics.py` holds the logic, `hebrish/ui/mics.py` the UI.

- **Identity.** On Linux `list_mics()` reads `pactl -f json list sources` (monitors skipped). Key:
  `<bus>:<vendor>:<product>:<serial>` (ids lower-case hex without `0x`; serial may be empty, e.g.
  `pci:1022:15e3:` for a laptop's internal mic), `bluetooth:<address>` for Bluetooth, else
  `name:<source>`. The key survives a different USB port and a card profile change (the source
  name changes with the profile: `...-00.mono-fallback`). PortAudio opens the mic by the source
  name, which its PulseAudio host API lists (Ubuntu 26.04's libportaudio2 has it); without that host API, by
  the ALSA card (`(hw:N,M)` in the name). Elsewhere (Windows, no pactl) the key is `name:<device>`:
  no ids, and a renamed device is a new mic.
- **Config.** `mics` {key: alias, type, label, device, ids, bus, serial, first_seen, last_seen
  (a date, so a take doesn't rewrite the config)}; `mic_order` (keys); `audio_device` /
  `tm_audio_device` = `mics.PREFERRED` (`"@preferred"`) to use the order. Known keys not in
  `mic_order` follow it in first-seen order (`mics.ordered`), which is what the card shows.
- **At each take** (`Controller.start`, Test mic, the Transcription recorder) `mics.resolve(cfg)`
  re-reads the mics and opens the first connected one in order, else the system default.
  `mics.refresh()` re-initialises PortAudio (`sd._terminate()` / `sd._initialize()`) first, so a
  mic plugged in after the app started is found; it is skipped while any stream is open
  (`mics.OPEN`, kept by `audio.Recorder` and `longform.TapeRecorder`).
- **UI.** Settings → Microphones (`MicsCard`): name (alias, double-click; empty shows the system's
  name), type (`mics.TYPES`, a label only: nothing depends on it yet), bus and ids, Connected /
  Last seen; ↑ ↓, Forget (not while connected: it would come straight back), Rescan, and *Dictate
  with the first connected mic in this order*. The Dictate and Transcription mic boxes
  (`fill_combo`) list System default, Preferred order, then connected mics by alias.
- Measured 2026-10-25 on the maintainer's laptop: both inputs (internal mic, Jabra EVOLVE 30 II)
  found with ids and opened by their stored device name.
- **Tray menu, block list, default mic (B-111, 2026-11-28, unreleased).** Daniel: changing the mic
  should be easier, from the tray, with a mic the user can block and a default they prefer.
  Tray → *Microphone* (`Controller._build_mic_menu`, rebuilt on `aboutToShow` so a mic plugged in
  since shows): radio items System default, *Preferred order: <mic it would use now>*, each
  connected unblocked mic (pins `audio_device` to its device, as the Dictate box does); submenus
  *Default microphone* and *Block* over every known mic; *Manage microphones…* opens Settings.
  `mics` entries get `blocked: true` (`mics.set_blocked`). A blocked mic: never picked by
  `mics.pick`; left out of the mic boxes (`fill_combo`) and the tray list unless it is the current
  pin; if a setting pins it, blocking moves that setting to Preferred order. If the **system
  default** is a blocked mic, `resolve` opens the first unblocked connected mic in the order
  instead (`mics.default_key`: `pactl get-default-source` matched to `Mic.source`; elsewhere
  PortAudio's default input name matched to `Mic.device`); with no blocks at all, System default
  skips the device scan, as before. *Default* is the first in `mic_order`: `mics.set_default`
  moves it there, unblocks it and sets `audio_device` to Preferred order, so a default that is
  unplugged falls through to the next. The Settings card has *Make default* and *Block* (toggle)
  buttons and shows `Blocked · ` in Status. Tests: `tests/test_mics.py` (block, default, system
  default on a blocked mic, card, tray menu off-screen). Not yet run in a live session or on Windows.

### ASR Mic, the noise-reduced input (1.051, 2026-11-29)

Daniel dictates on the laptop's internal mic a lot, in a room with construction and market noise; stretches of
noise without words reached the model as opening pieces and came out as "My mother's mother" (ASR-Training
`docs/research/2026-11-23-onset-hallucinations.md`, update of 2026-11-29). The companion app **ASR Mic Tuner**
(`Hebrish-ASR/ASR-Mic-Tuner`, moved from danielrosehill the same day) publishes **ASR Mic**: the mic through a
PipeWire filter chain with an optional denoiser (RNNoise light, DeepFilterNet strong), source
`asr-mic-tuner.asr-mic`, while the raw mic stays the system default.

- Hebrish needed no capture change: PortAudio's PulseAudio host API lists the source by name and `mics.list_mics`
  finds it (key `name:asr-mic-tuner.asr-mic`, label "ASR Mic"). Checked on daniellaptop with the Tuner's ASR Mic on:
  it was listed and `parecord` read audio from it. Before, the menu had no entry because ASR Mic had never been created.
- What 1.051 adds is the way in, in the tray's Microphone menu (`Controller._asr_mic_items`): ASR Mic present →
  "Noise reduction settings (ASR Mic Tuner)…" opens the Tuner; Tuner installed, ASR Mic absent → "Create ASR Mic
  (noise-reduced input)" runs `asr-mic-tuner --asr-mic-on --noise light` (Tuner 3.2+, JSON out) in a thread, waits
  up to 10 s for the source, then pins `audio_device` to it; not installed → "Get ASR Mic Tuner…" opens its GitHub page.
- **Not measured yet:** whether light or strong denoising costs word accuracy on Sabich (trained on raw, undenoised
  takes that were on the quieter side), and the hallucination rate on ASR Mic. Run `scripts/hallucination_audit.py`
  in ASR-Training after a day on it.

### ASR Mic made the obvious choice (2026-12-02)

What went wrong: on 2026-12-02, with no USB mic attached, `audio_device` was pinned to the raw internal mic
(`alsa_input.pci-…analog-stereo`, PipeWire input volume 20%, −42 dB) while ASR Mic was running fed by that same mic.
Every take bypassed the Tuner's chain and auto gain and accuracy was poor all day; nothing in Hebrish said so, and
switching by hand meant finding "ASR Mic" among seven mics in the tray list. By design the Tuner keeps the raw mic
as the system default, so *System default* is never ASR Mic either. Fix:

- `mics.asr_mic_advice(cfg, found)`: "" when ASR Mic is absent or is what a take opens (pinned, first in Preferred
  order, or the system default); otherwise one sentence on what is used instead (raw mic, Preferred order's pick,
  System default, or a pinned mic that isn't connected). `mics.use_asr_mic(cfg)` pins `audio_device` to ASR Mic
  (unblocking it) and returns JSON-ready `{"ok", "device", "message"}`.
- Tray → *Microphone*: a disabled *In use: …* line first (`ui.mics.in_use(found=…)`, which now adds
  ", processed by ASR Mic Tuner", the source's input volume from `pactl` (`Mic.volume`), and "not connected" for
  a pinned mic that is gone), then **Use ASR Mic (recommended for dictation)** while the advice is non-empty;
  ASR Mic is listed first among the mics with the same suffix. `Controller.use_asr_mic` falls back to
  `create_asr_mic` when the Tuner is installed but ASR Mic is off.
- Dictate tab: an amber hint under the in-use line with a **Use ASR Mic** button (`Window.asr_hint`).
- Start-up: `Controller._asr_mic_notice`, once per launch (4 s in, with the other start-up warnings).
- `hebrish --use-asr-mic`: sends `use-asr-mic` on the single-instance socket and prints the running app's JSON
  answer (`"running": true`); with no app running it writes the saved config (`"running": false`). Exit 0 on
  `ok`. ASR Mic Tuner's *Use in Hebrish* calls this, so the switching logic lives only in Hebrish. An older running
  Hebrish treats the unknown command as "show" and sends nothing back: the CLI then reports `ok: false`.
- Tests: `tests/test_mics.py` (advice, use, volume, in-use text, tray order off-screen). Not yet run in a live session.

## Enter guard (B-50, 1.007, 2026-10-27)

R-2026-10-27-1 (and R-2026-10-22-2), D-2026-10-27-02. In Claude Code a reflex Enter after Stop
submitted without the last words, which then landed in the next prompt.

- **Detection:** both key sources pass every key event through `HotkeyMachine.send_key()` before
  `key()`. A press matching `send_chord` (its modifiers must be the ones down: Shift+Enter is not
  a plain Enter; with `enter`, keypad Enter counts) calls `Controller._send_pressed(held)` on the
  key thread. Our own keys never count: on Linux our uinput devices are in `IGNORED_DEVICES`, on
  Windows the filter skips `LLKHF_INJECTED`.
- **`late` (default):** `stop()` adds the take to `_unfinished`; `_finish_take` (the worker's
  `finally` for a final job) removes it. A send key in between moves the unfinished takes to
  `_diverted`; the worker's `_out()` keeps their remaining pieces in `_late` instead of pasting,
  and at the end `sig.late` → `_show_late`: clipboard, a status line and the overlay's `late` state
  ("Late words", Paste → action `paste_late`, ×). History still gets the whole take. With `out_clipboard`
  on, `_done`'s delayed whole-take copy goes through `_copy_whole`, which skips it when the take ends with
  the late words, or it would replace them 600 ms later (B-102, `docs/debug-log/2026-11-10-late-words-clipboard-overwritten.md`). Stop and send
  does not press its Enter for a diverted take (`_sends`).
- **`hold` (opt-in):** `stop()` calls `hotkeys.hold_send(True)`. Linux (`hotkey_evdev`): every
  keyboard with an Enter key and no key down is grabbed (EVIOCGRAB); all its events except the
  send key go straight out through `hebrish-passthrough` (uinput), keys still down there are
  released before the ungrab, and the source caps a grab at `GRAB_MAX_S` 5 s. Windows
  (`hotkey_win`): `win32_event_filter` suppresses the send key's down and up. The swallowed Enter
  is replayed (`inserter.press("enter")`) after the last take's last paste, or at `ENTER_HOLD_S`
  4 s, when the words still to come are diverted as in `late`. A keyboard left ungrabbed passes
  `can_hold=False`, so its Enter (which got through) is treated as `late`, not replayed twice.
- **Lock order:** the evdev loop calls `send_key` outside its own lock, because the controller may
  call `hold_send` from inside `_guard`.
- **Verified:** unit tests (`test_hotkey.py` send key cases; `test_live.py` worker cases: late
  words kept, off, held Enter replayed, Stop and send cancelled). **Not verified:** the evdev grab
  and passthrough on a live session, the Windows suppression, on any machine (agents don't run
  live key tests on Daniel's desktop). Try `hold` by hand before recommending it. The B-104 cases
  (`test_held_enter_while_recording_waits_for_the_last_words`, `..._with_nothing_typed_goes_through`,
  `test_controller_can_let_a_held_send_key_through`) are unit tests only, too.
- **Hold while recording (B-104, 1.030, 2026-11-12):** with `hold`, `enter_stops`, Paste output and
  Insert as you go, the key source also holds while a take records: `set_state("recording")` and every
  `_live_tick` call `_rec_hold()` → `hotkeys.hold_send(True, max_s=REC_HOLD_S)` (3 s). Each call
  renews the evdev grab's cap and grabs keyboards left out before (one with a key down, typically
  the hotkey that started the take, or one plugged in since), so a hung GUI lets go of the keyboard
  within 3 s. An Enter then reaches `_send_pressed(held=True)`: if text of the take was typed
  (`stopping`), the take is added to `_unfinished` *on the key thread* (so an earlier take finishing
  can't replay the Enter first), `_enter_held` is set, the take stops, and `stop()` runs
  `_hold_send()` (the 4 s `ENTER_HOLD_S` timer, cap back to `GRAB_MAX_S`); `_finish_take` replays it
  after the last paste, or the timeout sends it and the rest goes to `late`. Nothing typed yet and
  no earlier take pending: `_send_pressed` returns False and `HotkeyMachine.send_key` lets the Enter
  through. A recording that ends otherwise (discard, retake) releases the grab in `set_state`
  (`_end_rec_hold`) unless a stopped take or a held Enter still needs it. Without `enter_stops`, an
  Enter while recording is not held (the recording goes on, so there is no point to release it at).
- **Default:** `hold` on Linux for new installs since 1.030 (`config.DEFAULTS`), `late` on Windows,
  where the hook suppression hasn't been tried on a machine. Existing configs keep their value.
- The replayed key is `send_chord` (was always `enter` up to 1.029, wrong for a ctrl+enter Send key).

## Press Enter after silence (B-72, unreleased, 2026-10-31)

R-2026-10-31-1 (Daniel: dictating into Claude, chat and Claude Code, he forgets to hit Enter).
Config `auto_enter` (off by default: an Enter nobody expected can send a message or run a
command in another app) and `auto_enter_s` (8; the spin box allows `auto_enter.MIN_S` 2 to
`MAX_S` 60). Settings → Action keys, under *Send pressed early*: "Press Enter after silence" and
the seconds box (disabled while off).

- **Silence signal:** `hebrish/auto_enter.py` `SilenceClock`, updated from `Controller._live_tick`
  (GUI thread, every 500 ms, only while recording, not paused, with insert-as-you-go on and At the
  cursor on). Each tick reads `Recorder.tail()` (the unconsumed audio and the take's sample count,
  under one lock) and runs voice detection on the audio recorded since the last tick plus
  `OVERLAP_S` 0.3 s: `auto_enter.speech_frames`, which is Silero when `engine.silero` is set
  (Voice detection with Silero on, the default) and the energy rule `engine._energy_frames`
  otherwise, with up to `REF_S` 10 s of earlier unconsumed audio as the take's levels. Silence is
  counted in recorded samples since the last speech frame, so a paused mic (which records nothing)
  never counts. Silero normalises each call to its own peak, which on a silent window would blow
  room noise up to speech level; `vad.Silero.speech_frames(floor=)` scales by the loudest speech
  heard earlier in the take instead (`SilenceClock.level`). Cost: one ~0.8 s Silero call per tick
  (about 7 ms at the 8.5 ms per audio second measured on 2026-10-29). Mistakes lean safe: noise
  read as speech only delays the Enter.
- **When it fires:** `SilenceClock.due(delay, silence, ready)` is true once per silence, when it
  has lasted `auto_enter_s` and `ready` = text typed since the last Enter (`Controller._typed`) or
  speech not yet handed to the decoder (`SilenceClock.untyped`). Speech after it resets the clock
  and allows the next one. `_typed` is set in `_out` when a non-blank piece of the recording take
  is pasted at the cursor, and cleared by `start()`, by the user's send key (`_send_pressed`, before
  the Enter guard's early return) and by the auto Enter itself. `pause()` restarts the clock on
  resume.
- **Order:** `_auto_enter_tick` queues, on the decode queue, the unconsumed audio as a live piece
  (if it holds speech the live cut hasn't taken: a short last phrase in a mostly silent buffer may
  never meet `live_split`'s rules) and then a marker job `(take, None, False, heard)`. The worker
  runs the marker after every earlier piece is pasted: a full stop held back at the last seam
  (`hold_stop`) is pasted first, unless the user's own Enter already sent the text (then "." alone
  would be sent); `held` and the seam context are cleared, so the next words start a new message
  (streaming: the first release after it loses its leading space). Then `_auto_enter` checks, under
  `_guard`: still on, `_typed`, the same take, still recording and not paused, no speech since the
  marker was queued (`_silence.heard` unchanged), not diverted or held by the Enter guard, and not
  in the Transcription box. Then 150 ms wait and `inserter.press(send_chord)` (Enter by default;
  the configured Send key, as Stop and send).
- **Key injection:** the same `press()` Stop and send uses. Linux (X11 and Wayland alike):
  the `hebrish` uinput device, at the kernel level, so it reaches whatever window has focus.
  Windows: pynput (`SendInput`). Our own key is never taken for the user's send key: the uinput
  device is in `IGNORED_DEVICES`, and the Windows hook skips `LLKHF_INJECTED`.
- **Not covered:** Insert as you go Off (nothing is typed until Stop, and after Stop is out of
  scope; Stop and send covers it). A user's send key other than `send_chord` (a plain Enter when
  the Send key is ctrl+enter) isn't seen, so it doesn't reset `_typed`.
- **Verified:** unit tests, `tests/test_auto_enter.py` (clock, Silero floor on a -60 dBFS window,
  the GUI tick's flush and marker) and `tests/test_live.py` worker cases (held full stop before the
  Enter, send key used, off / nothing typed / speech resumed / user's own Enter / once per batch);
  the settings row rendered off-screen. **Not verified:** a live take on a desktop (agents don't
  run live record-and-paste tests on Daniel's desktop), Windows on a machine, how often a real
  thinking pause outlasts 8 s.

## Voice Typing and the brand (B-51, 1.007, 2026-10-27)

D-2026-10-27-03. The Dictate tab is **Voice Typing** in the UI; `pages["dictate"]`, config keys and
`source="dictate"` in History are unchanged. `ui/style.py` builds the stylesheet from the brand
tokens at first use (`qss()`, `colours()`), so it follows a light or dark system theme; `BLUE` is
kept as an alias of the accent for `overlay.py`. Line icons: `data/icons/line-*.svg`, tinted by
`ui/icons.py` `line_icon()` (replaces `QIcon.fromTheme`, which showed nothing on Windows).
Diagnostics and About are header buttons over hidden tabs (`present_tab` still works). Links use
the accent through the application palette (`app.main`).

## Last words after Stop; the finishing state (B-48, 2026-10-25)

R-2026-10-25-3; full record in `docs/debug-log/2026-10-25-last-words-lost-at-stop.md`.

- Voice detection judges a live piece, and the last piece decoded at Stop, against the take so far
  (`ref`, up to `engine.REF_S` = 30 s, `app._before`): speech is the old rule on the take's levels
  or `VAD_REL_DB` (15 dB) over the take's 5th-percentile floor, never under `VAD_DEAD` (−70 dBFS).
  Alone, a short soft last piece fell under `VAD_QUIET` and was dropped without a word.
  A whole take under `VAD_QUIET` is likewise speech if it rises `VAD_REL_DB` over its own floor
  (B-46 (1)); quiet and flat is still "no speech".
  Unmeasured on the benchmark: if stray words appear at the end of takes, raise `VAD_REL_DB`.
- `PASTE_GAP_S` (0.4 s) between paste chords; each paste is logged (`pasted N chars`), as is the
  last piece (`last piece: N s of audio, N words`).
- Tray: `tray-finishing.svg` (amber, three dots) and "finishing, the last words are on the way"
  while `state == "busy"` with takes pending and no model loading.
- Presets Fast 4 / Normal 6 / Relaxed 10 s (were 3/5/8; default 6). `config.upgrade` moves a preset
  value once, for configs without `mics`.

## Transcription Mode (1.001, 2026-10-24)

R-2026-10-24-5, B-41, D-2026-10-24-06. The File tab is now **Transcription** (`ui/transcribe.py`;
the page key stays `"file"`). A recorder sits on top, the file picker under it (drop anywhere on
the tab still works), the transcript below.

- **Recorder:** `longform.TapeRecorder`. Not `audio.Recorder`: that holds the take in memory
  (an hour is ~230 MB of float32 and is gone if the process dies). Each block goes straight to
  `DATA_DIR/recordings/recording-<stamp>.wav` (16 kHz mono int16); the RIFF sizes are rewritten
  every `HEADER_EVERY_S` (2 s) and on pause/stop, and `longform.recover()` fixes a file whose
  header lags. Cap `MAX_S` = 4 h; the tab's timer stops it at the cap.
- **Gain** is digital (`tm_gain_db`, −12…+24 dB), applied before the meter and the file, so
  the meter shows what is recorded. The clip lamp lights for clipping at the input (before gain:
  no setting undoes it) and for clipping the gain causes. The meter is `ui/meter.LevelMeter`,
  shared with the Dictate tab; *Show level* (`tm_show_meter`) hides it and its readout.
- **Mic:** its own setting, `tm_audio_device` ("" = system default), independent of Dictate's.
  Changing it mid-recording closes the stream and opens the new device; the file carries on.
- **States:** idle → recording ⇄ paused → stopped (held, waiting for Transcribe) → transcribing.
  Retake = discard + record; Retake and Discard ask first past `CONFIRM_DROP_S` (60 s).
  Transcribe stops if needed, reads the file back on a thread and runs the usual
  `transcribe_chunks` path (paragraphs per the Paragraphs setting, next section).
- **Audio lifetime:** deleted once the transcript is in History (`source = "record"`, shown as
  "Transcription Mode"). A failed or cancelled transcription, a quit while recording
  (`ctl.quit` stops the tape cleanly) or a crash leaves the file, and the tab offers the oldest
  leftover: *Transcribe it* / *Delete*.
- **Dictation vs Transcription Mode:** `ctl.start` refuses (notification) while the tape
  records; Record refuses while a dictation take is running. Test mic is stopped on Record.
- **Voice Typing on the Transcription tab writes into the Notepad (1.032, 2026-11-12, Daniel):
  "if you're in this mode, then that's where it goes").** `TranscribePage.box_focused` (a bool kept
  by `QApplication.focusChanged`, so the decode thread can read it) is now true while focus is
  anywhere on the tab, not only in the box. `Controller._insert` then collects the take's pieces
  (`_tm_pieces`) instead of pasting, `_done` puts the take in the Notepad at its cursor
  (`insert_dictation`), and `paste_last` does the same; `_sends` and auto-Enter still press
  nothing. Never a paste chord: with the Hebrish window focused it would land in whatever widget
  has focus. Superseded rule: 1.012 to 1.031 kept the take out of the box (clipboard and History
  only), so dictating there looked like nothing happened
  (`../../docs/debug-log/2026-11-12-transcription-nothing-in-notepad.md`).
- **The Notepad (1.032, `ui/notepad.py`):** a white page in both themes over a formatting bar
  (style menu Text/Heading 1-3, Bold, Italic, Highlight, bulleted and numbered lists, Clear). It is
  a rich-text QTextEdit, but Save, Copy, Save cleaned copy and Transform take `Notepad.markdown()`
  (`**bold**`, `*italic*`, `==highlight==`, `#` headings, `-`/`1.` lists); an unformatted page's
  Markdown is exactly its plain text. Transcription, History and re-flowing still use
  `toPlainText()`: formatting never changes the characters, so document positions equal plain-text
  offsets. A new transcript is appended (`Notepad.append`), not written over the whole box, so
  earlier formatting survives, and every insert is unformatted with a fresh block format (a
  transcript after a heading or list isn't one). Pasting is plain text only.
- **Stop transcribes (1.032):** up to 1.031 Stop only held the audio and the transcript waited for
  the separate Transcribe button, so a stopped take sat on disk with an empty Notepad. Transcribe
  shows only for a held recording (the recorder stopped itself at its limit or on a disk error).
- **Controls (1.012, Daniel):** round 40 px icon buttons (`_tape_button`, QSS `#tapeButton[kind=…]`),
  white line icons on one colour per action (`style.TAPE_COLOURS`): Record red, Pause/Resume amber,
  Stop slate, Retake blue, Discard grey, Transcribe brand green with a send arrow (`line-send.svg`).
  Disabled = the same colour at 30 %. Order: Record, Pause, Stop, Retake, Discard, Transcribe
  (shown only for a held recording since 1.032). The
  label stays as the button's text (tooltip, accessible name, tests) but isn't drawn.
- **History fix that came with it:** a File/recording transcript used to be stored as the whole
  text box, so a second file in the same session duplicated the first in History. Now only the
  text this transcription added is stored (`_from`).
- Tests: `tests/test_longform.py` (written as it goes, recover after a "crash", gain before meter
  and file, input clipping with gain down, pause/discard). The UI was driven off-screen with a fake
  engine (record → pause → stop → transcribe → file deleted, History row `source=record`; leftover
  offered on a new page). Not yet tried on a real mic for a long take.

### Long recordings (1.011, 2026-10-29)

Daniel: sessions of "at least 90 minutes", "make sure … recording doesn't crash"; a Voice detection
switch in the tab and the tray, on by default in this mode; a recording light and a non-distracting
timer; an option to save the audio "in the optimized version for ASR, not the original".

- **What 90 minutes costs (V, 2026-10-29, this laptop, synthetic take: the app's voice prompts with
  0.3–4 s gaps and -54 dBFS noise, run through `TapeRecorder._cb` in 0.1 s blocks):** 164 MB on disk,
  callbacks 2.4 s in total, `load` 0.3 s, Silero `has_speech` + `shorten_silences` + `normalize` +
  `stretch_pauses` 57 s (5,400 s → 3,642 s), `split_points` 0.1 s, 529 pieces, peak RSS 1.55 GB
  (the float32 take, its prepared copy and Silero's whole-take buffer). Decoding was not part of
  the run (no model loaded); it is per piece, as for any file. Not tried: a real 90-minute session
  on a real mic.
- **One Silero pass, not two:** `transcribe_chunks` computes the speech frames once and passes them
  to `has_speech` and `shorten_silences` (`sp`). Each pass is about 25 s at 90 minutes. The tab says
  "Finding the speech in …" while it runs on takes over 10 minutes, since the progress bar sits at 0.
- **Disk errors:** the same run first failed on a full disk (`OSError: [Errno 122] Disk quota
  exceeded`) raised *inside the PortAudio callback*, which kills the stream. Now `_cb` catches it,
  sets `tape.error` and writes nothing more; the tab's `_tick` stops the tape and notifies, and the
  file up to that point stays (header fixed by `recover()` if its last rewrite failed too). Record
  asks first when `longform.free_seconds()` is under `RECOMMENDED_S` (90 min, ~170 MB).
- **Stalled stream:** `_cb` stamps `_last_block`; `tape.stalled` is true when recording, not paused,
  and no block came for `STALL_S` (3 s): mic unplugged, PipeWire restarted, back from suspend. The
  tab reopens the stream on the same mic (`reopen()`, the file carries on); if that fails it pauses
  and notifies, so Resume tries again. `_close_stream` swallows errors from a dead stream.
- **Voice detection here is `tm_vad`** (default on), separate from Voice Typing's `vad`: checkbox
  under the controls and *Voice detection (Transcription)* in the tray menu, both through
  `TranscribePage.set_vad`. It applies to recordings and opened files.
- **Light and timer:** a small steady "● Recording" (red) / "❚❚ Paused" (amber) label and the grey
  elapsed time at the end of the controls row; no blinking. While the tape records with Voice
  Typing idle, the tray shows the listening icon (paused: idle) and the tooltip says "Transcription
  Mode recording/paused, voice detection on/off" (`Controller.sync_tray_tape`).
- **Save audio** (`tm_save_audio`, off; folder `config.recordings_folder`, default
  `<Hebrish folder>/recordings`, see "Transcripts folder, Your data, Backup"): after a successful transcription the recording is moved there (`longform.keep`,
  never overwrites: `-2`, `-3` …) instead of deleted. It is the file the model was fed before
  voice detection: 16 kHz mono 16-bit WAV with the gain applied, not the mic's native rate. If the
  move fails the file stays in `recordings/` and is offered as a leftover.
- `MAX_S` stays 4 h; `RECOMMENDED_S` is what the timer's tooltip promises.
- Tests: `test_longform.py` (disk error, stall + reopen, keep), `test_transcribe_controls.py`
  (light, tray sync, `tm_vad` default and tray path, stall and disk error in `_tick`, Save audio),
  `test_vad.py` (one Silero pass per `transcribe_chunks`).

## Paragraphs: None, Time-based, Paragraph model (B-44, 2026-10-24)

D-2026-10-24-09; the spec both apps follow is `../shared/paragraphs.md`, the parity cases
`../shared/paragraph-cases.json`. Dictation (hotkey, overlay) has no paragraph step.

- **UI:** the Transcript card's header, right of the title: **Paragraphs** [None | Time-based |
  Paragraph model], config `tm_paragraphs` (`none` / `time` / `model`; `""` until the user picks =
  Paragraph model if installed, else Time-based). A small "Downloading… %" bar appears left of it
  while the model downloads. Tooltip explains the three.
- **Code:** `hebrish/paragraphs.py` (no Qt). `Pieces` keeps the last transcript's pieces with a
  Time-based start flag each (`PARAGRAPH_S` = 30 s of decoded audio, as before; an empty piece's
  flag carries to the next piece), and `text(mode)` lays them out. `Breaker` is the model:
  WordPiece in pure Python from `vocab.txt` (no `tokenizers` dependency), windows of ≤510 tokens
  stepping 256, most-central merge, join with `"\n\n"`/`" "`, and a words-unchanged check that
  returns the input if it ever fails. The ONNX session (onnxruntime, CPU, default threads) is made
  on first use and kept (`paragraphs.breaker()`).
- **Flow (`ui/transcribe.py`):** while decoding, pieces are written as before (Time-based: `"\n\n"`
  at each flagged piece; None and Paragraph model: a space). With Paragraph model, the worker
  thread runs the model on the whole transcript when decoding ends; `_finished` puts it in the box
  only if the box still holds exactly what the app wrote (`_append` snapshots the box after each
  piece and notes any change in between), then stores the shown text in History. Changing the
  setting re-flows the last transcript (`_reflow`, the model on a thread) if the box is unedited,
  and updates its History row (`History.relayout`: text only, `original` untouched since it is not
  a correction). A changed box ends re-flowing for that transcript, with a status line. Earlier
  transcripts in the box are never touched.
- **Fallbacks:** model not downloaded (or still downloading) at the start: Time-based for that
  transcript, with a status note; it re-flows to the model at the end if the download finished
  meanwhile. Model load or run error: Time-based, status line names the error. Download error:
  the setting goes back to Time-based (choose Paragraph model again to retry).
- **Download:** `MANIFEST_URL` = `cdn.hebrish.app/models/paragraph-breaks/latest.json` →
  `<models>/paragraph-breaks/<version>/` (`r5b` today), next to the speech models so it moves with
  the model folder; `manifest.json` (the CDN manifest, threshold 0.26) written last marks it
  complete; older versions are deleted. The byte loop is `model_store.fetch_files`, now shared with
  the speech-model `download()` (`.part` resume, size + SHA-256). Not in the model picker, no
  catalogue entry, and no update check yet: a new version is only fetched if the folder is gone.
- **Tokenizer check (V, 2026-10-24):** `WordPiece.word` gave the same ids as Hugging Face
  `tokenizers` (the model's `tokenizer.json`) on ~390k random words (letters with accents, Greek
  incl. final sigma, Cyrillic, CJK, Hangul, emoji, currency, control/format/private-use/unassigned
  code points, 100+ character words): 0 mismatches. Two details the spec words differently: HF
  drops Cc, Cf **and Co** (private use) but keeps unassigned Cn (which then becomes `[UNK]`), and it
  strips accents before lower-casing, character by character (`ΣΑΣ` → `σασ`, not Python's `σας`).
- **Parity (V, 2026-10-24, this laptop, x86-64, onnxruntime 1.31.0):** all 11 cases: word pieces
  and windows exact; probabilities identical to 5 decimals (max difference 0.00000; tolerance
  0.02); all 11 outputs equal (the test skips `syn-2-0022-longest`'s output, one score 0.2641 being
  within 0.02 of the threshold).
- **Latency (V, laptop CPU, int8):** the longest case (566 words, 2 windows): median 525 ms with
  default threads, 905 ms with 1 thread; session creation 238 ms (once).
- **Beside sherpa-onnx (V on Linux):** sherpa-onnx loads its own `libonnxruntime.so`
  (sherpa-onnx-core); the onnxruntime package's binding (`onnxruntime_pybind11_state`) links ONNX
  Runtime statically and imports no `onnxruntime` library (Linux NEEDED list; Windows .pyd import
  table also has no `onnxruntime.dll`, while `_sherpa_onnx.pyd` imports sherpa's). In one process:
  sherpa-onnx 1.13.8 imported first, a Sabich v2.0 recognizer created and decoding, then an ORT
  session running, then sherpa again: all fine. Windows: by the import tables only (I) until the CI
  runs `tests/test_paragraphs.py::test_runs_beside_sherpa_onnx` and the frozen exe's `--selftest`,
  which now downloads the model into a temp folder and checks one break.
- **Packaging:** `pyproject.toml` depends on `onnxruntime>=1.17`. `build-deb.sh` bundles it
  `--no-deps` (its import needs only numpy) and deletes what the app doesn't use:
  `capi/libonnxruntime.so.*` (the C library; a session runs without it, V) and
  `tools`/`transformers`/`quantization`. Measured on the `--target` folder: +31 MB installed,
  about +8.5 MB in the xz-compressed .deb (without the trim: +64 MB / +17 MB). Windows zip:
  `--collect-binaries onnxruntime --hidden-import onnxruntime`, the same three tool packages
  excluded; the wheel is 14 MB, so roughly +14 MB zipped (I, not built here). Its unused
  `capi/onnxruntime.dll` (18 MB) is still shipped: to drop it, delete it after the freeze and let
  the self-test prove it.
- **Tests:** `tests/test_paragraphs.py`: the parity cases (model fetched with `paragraphs.download()`
  into `~/.cache/hebrish-tests` or `$HEBRISH_TEST_CACHE`, skipped offline or without onnxruntime),
  the whitespace-only guard, the installed layout, ORT beside sherpa-onnx, and the None /
  Time-based / model layout and fallback logic without the UI. The tab itself was driven
  off-screen with a fake engine (V): default with and without the model, model applied at the end,
  re-flow None → Time-based → model (History row follows), a second transcript left alone by a
  re-flow of the last, an edited box left alone, editing during transcription, model error →
  Time-based, and choosing Paragraph model with nothing installed (download from the CDN with
  progress, then re-flow). Not yet tried in the running app on a real recording.

## Clean-up model (B-40, Desktop 1.013, 2026-10-29; a choice of models 2026-10-30)

S1-ASR-Cleanup v1.0 (`danielrosehill/S1-ASR-Cleanup`, tag `v1.0`, `s1-asr-cleanup-v1.0-Q8_0.gguf`,
639,446,560 bytes, SHA-256 `d7b73071…328ce1`) is a LoRA fine-tune of S1-mini by Superwhisper
(Qwen3-0.6B). Licence: Apache 2.0 plus a naming term, so the app always calls it
"S1-ASR-Cleanup (fine-tune of S1-mini by Superwhisper)" (`cleanup.DISPLAY_NAME`, the catalogue
`name`); keep that wording in any new text. Training code and prompt: the
ASR-Post-Processor-Model repo (`training/s1mini_lora.py`, `docs/fine-tuning.md`).

- **Catalogue.** A top-level `addons` list in `shared/catalogue.json` (`kind: text_cleanup`), not a
  line or variant: it is not a speech model, never appears in the model picker, and Android and
  older desktops ignore the key (Android's `JSONObject` reads only the keys it knows). The entry
  pins the GGUF's size and SHA-256 and, under `runtime`, one llama.cpp release asset per OS
  (URL, size, SHA-256 from the GitHub release `digest`). `cleanup.entry()` falls back to the
  bundled copy when the cached catalogue predates `addons`. With `size`/`sha256` absent,
  `model_files()` reads them from Hugging Face's tree at the tag (LFS oid), as `model_store` does.
- **Runtime: a downloaded `llama-server`, not llama-cpp-python** (decided 2026-10-29). The .deb
  installs its Python packages with `uv pip install --target` and the Windows zip is PyInstaller;
  llama-cpp-python has no prebuilt wheels on PyPI, so it would be compiled into every build
  (cmake + a compiler in CI, tens of MB more) for a feature most users never download. The stock
  CPU builds from ggml-org/llama.cpp releases (build `b11982`: `llama-b11982-bin-ubuntu-x64.tar.gz`,
  22.7 MB; `llama-b11982-bin-win-cpu-x64.zip`, 24.4 MB) are downloaded with the model, and only
  `llama-server` and its `.so`/`.dll` files are kept, flattened (44 MB on Linux; the .so symlinks
  recreated, or copied where the file system has none). The Linux build needs only libssl3 beyond
  glibc (checked with `ldd`, 2026-10-29). The builds are pre-releases on GitHub; the tag is pinned
  and the archive checked by SHA-256, so a newer build is a catalogue edit (new `build`, URLs,
  sizes, digests), no app release.
- **On disk (1.013):** `<models>/s1-asr-cleanup/v1.0/` (the GGUF, `manifest.json` written last) and
  `<models>/s1-asr-cleanup/runtime/b11982/` (`.complete` written last). Changed 2026-10-30, below.
- **Process:** `cleanup.server()` starts one `llama-server -m <gguf> --host 127.0.0.1 --port
  <free> -c 4096 -np 1 -t <cores/2> --no-webui` on first use and waits for `/health` (90 s cap).
  It is stopped after 10 minutes without a request (`IDLE_S`, the `cleanup-idle` thread), on a
  timed-out request, on Delete, and in `Controller.quit`. Requests: `/tokenize` for token counts,
  `/completion` with the raw prompt, `temperature 0`, `top_k 1`, `stop ["<|im_end|>"]`.
- **Repair (1.057, 2026-12-21):** the runtime can lose files after it was unpacked (a Windows user's
  `llama-server-impl.dll`; `docs/debug-log/2026-12-21-llama-server-dll-missing.md`). `files.json` in the
  runtime folder lists every file and size; `Server.start` checks it and, when something is missing,
  fetches the pinned archive again and puts back only what is gone. Installs from before 1.057 have no
  list: there the loader's exit code (`LIB_EXITS`) triggers the same repair. Once per build and app run,
  120 s at most, and offline it gives up at once; the transcript then stays as transcribed. On Windows
  the process is started under `SetErrorMode`, so a missing DLL is an exit code, not a system box.
  `installed()` no longer requires the server file, so a damaged runtime is repaired, not hidden.
- **Prompt:** `render_prompt()` is byte-identical to `s1mini_lora.render_prompt(text, "1,2")`
  (`tests/test_cleanup.py` checks it against the training script when that repo is checked out
  beside this one): S1-mini's system prompt verbatim, `[Styling: semi-formal] [Structure: prose]
  [Context: general] [Layers: 1,2]`, a newline, the transcript, then `<think>\n\n</think>\n\n`
  (without the empty think block S1-mini returns nothing). `n_predict` = 1.3 × input tokens + 32.
  The card says to keep inputs under about 1,000 tokens, so a longer transcript is cut at sentence
  ends into chunks of at most 900 tokens (a single longer sentence is kept whole), each cleaned
  on its own and joined with a paragraph break.
- **Never loses text:** a chunk keeps its raw text when the request fails or times out
  (30 s + n_predict / 10 tokens per second), the reply is empty, it stopped at the token limit
  (`stop_type` `limit`, so cut off), or a personal-dictionary word in the input is missing from
  the reply (the research plan's guard; exact case for a word with a capital). The status line
  says how many parts were kept and why. The Hebrish lexicon part of that guard is not done: the
  app has no lexicon list yet.
- **Where it applies:** Transcription Mode only (recordings and files), where the paragraph model
  applies: once, on the worker thread, on the finished transcript laid out as one block (after the
  disfluency chop and the dictionary). Not on Voice Typing takes or Paste last yet: the research
  plan lists them, but cleaning before the paste adds seconds to every take, which is Daniel's
  call. A cancelled transcription is not cleaned, and the clean-up step itself can't be cancelled.
- **Paragraphs: clean-up wins, the two are exclusive in effect.** The model was trained to insert
  paragraph breaks (`L1.paragraph-boundaries`), and the paragraph model's `apply()` re-flows all
  whitespace, so running it after would undo the model's breaks and running it before would be
  overwritten. While clean-up is on, the Paragraphs box is greyed out and the transcript goes to
  the model with no breaks; if clean-up fails entirely, the Paragraphs setting is applied as if
  clean-up were off. A cleaned transcript is never re-flowed (`_last` is cleared).
- **History** keeps the cleaned text (what the tab shows), with `cleanup` (`<id> <version>` of the
  model that ran, e.g. `s1-mini v1.0` or `s1-asr-cleanup v1.0`; `Result.model`/`.version`) and
  `cleanup_kept_raw` in the row's `decode` JSON. The raw text is not kept.
- **Settings:** `tm_cleanup` (default off), one value behind two checkboxes (the Post-processing
  card under the clean-up rows, and the Transcript header; kept in step, both shown only once the
  chosen model is installed). `tm_cleanup_model` (default None): see below.
- **Verified (2026-10-29, Ubuntu, this laptop's CPU):** `cleanup.download()` fetched and verified
  the runtime and the real GGUF into a temp models folder (15 s), and `cleanup.run()` on
  *"so um I was thinking that we should uh we should meet on tuesday to go over the arnona bill it
  came to like two hundred and fifty shekels …"* returned *"I was thinking that we should meet on
  Tuesday to go over the Arnona bill. It came to 250 NIS, which is more than last time.\n\nAlso, I
  need to call the bank about the mortgage. I'll email them instead."* in 2.7 s including the model
  load (0.5 s for a one-line message once loaded). Seen there: the model writes *shekels* as
  *NIS* and capitalises *Arnona*; "scratch that" is not handled (out of the v1.0 scope).
  The Utilities row and the two checkboxes were driven off-screen with the real install.
  Not tried: Windows (the zip may need the MSVC runtime, which most machines have), a real
  Transcription Mode recording in the running app, transcripts long enough to need chunks.
- Tests: `tests/test_cleanup.py` (fake runtime and fake downloads; the tab and the Utilities
  rows driven off-screen with a fake engine).

### A choice of clean-up models (2026-10-30, after 1.013)

Daniel, 2026-10-30: use stock S1-mini by Superwhisper by default until the fine-tune is better
validated; keep S1-ASR-Cleanup as an experimental alternative.

- **Catalogue:** `addons` holds several `kind: text_cleanup` entries: `s1-mini` (stock, `default:
  true`) and `s1-asr-cleanup` (`experimental: true`). New keys `short_name` (the name the app
  shows; licence wording), `default`, `experimental`, and an `android` block desktop ignores.
  `cleanup._all()` reads the cached catalogue's entries, else the bundled copy's. An entry is
  offered (`offered()`, `entries()`, default first) only when `version`, `repo`, `revision` and
  `file` are set and not `"TODO"` and this OS is in `platforms` and `runtime`. Stock is
  Superwhisper's own GGUF (`superwhisper/s1-mini-GGUF` at commit `34add00a…`, version `v1`,
  `s1-mini-q4_k_m.gguf`, 484,219,808 bytes, SHA-256 `3b41ebe2…c634`; Q4_K_M on desktop too, there
  is no stock Q8_0), filled in 2026-10-30; before that it said `"TODO"` and was not offered. Null
  `size`/`sha256` would be read from the Hugging Face tree. Rows are built when the window opens, so a catalogue that
  gains an entry shows it after a restart.
- **Choice rule (`chosen(pick)`):** the user's pick (`tm_cleanup_model`) if an offered entry has
  that id; else, with no pick (or a stale one), the first installed entry, default first, so a
  1.013 user who downloaded S1-ASR-Cleanup keeps using it with nothing new to download; else the
  `default: true` entry; else the first offered. `ready(pick)` is `chosen()` when it is installed:
  that is what *Clean up* needs. Deleting the picked model resets the pick to None.
- **On disk:** `<models>/<id>/<version>/` per model (the fine-tune's 1.013 folder already fits),
  and one runtime for all of them at `<models>/llama.cpp/<build>/`. 1.013's
  `<models>/s1-asr-cleanup/runtime/<build>/` is moved there on first look (`_adopt`, an
  `os.replace` on the same disk; if it fails the runtime is downloaded again); a 1.013 runtime
  of another build is deleted by the next download. Downloading a model fetches the runtime only
  if it is missing (under a lock, so two downloads at once fetch it once), deletes that model's
  older versions, and deletes runtime builds no entry pins. `remove(id)` stops the server and
  deletes that model; the runtime goes with the last model.
- **Server:** `server(id)` keeps one `llama-server`; asked for another model's GGUF it stops the
  old process and the next request starts one with the new model. *Use this one* also stops it
  at once, to free the memory.
- **UI:** Models → Utilities → Post-processing has a row per offered model (name = `short_name`;
  "Experimental" tag on the fine-tune), each with Download / Delete and, once installed and not in
  use, *Use this one* (the speech models' idiom); the one *Clean up* runs carries "✓ Used by
  Clean up". The Transcription tab's *Clean up* tooltip names the chosen model.
- **Verified (2026-10-30):** the test suite only (fake runtime, fake downloads, off-screen
  widgets): choice rule incl. the 1.013 install, TODO and other-OS entries not offered, shared
  runtime fetched once, 1.013 runtime adopted, server restart on a model change, History `extra`.
  Not verified: a real download of the stock GGUF, stock S1-mini's output with this prompt and
  the guard (the 2026-10-29 smoke test was the fine-tune), the new rows in the running app,
  Windows.

## Disfluency chop (1.001, 2026-10-24)

Request R-2026-10-24-1, B-38, decision D-2026-10-24-04: *um, uh, eh, ehm, er, erm, hmm* are
removed from every piece, always, for every model; no setting. Rules and the shared test set:
`../shared/disfluencies.md`, `../shared/disfluency-cases.json`.

- `hebrish/disfluency.py`, `chop()`. `Controller._worker` applies it straight after decoding: for
  Parakeet pieces before the seam rules, for Shakshuka's streamed words before the dictionary (a
  streamed piece keeps its own leading space). The File tab (`ui/transcribe.py`) applies it too.
  It reaches History; ALL CAPS comes after it.
- Tests: `tests/test_disfluency.py` runs the shared cases (V, 2026-10-24: full suite 202 passed).

## ALL CAPS, and the 0.7.2 polish pass (2026-10-22)

**ALL CAPS** (Daniel, 2026-10-22, R-2026-10-22-40, B-34: "just for fun"): config `all_caps`,
Settings → Dictation, "Dictate in ALL CAPS". `Controller._worker` reads it once per take into `out`
(`str` or `str.upper`) and applies it only to what is pasted (`inserter.insert`) and shown
(`sig.piece`), after the seam and release rules, which need the real case (a capitalised first word
decides `after_held_stop`). History keeps the normal case: it can become training data (Correct,
`keep_audio`), and capitals would teach the wrong case. The File tab ignores it. Android has the same
setting (`core` `OutputStyle`, applied in `TakeDecoder`, which is shared by every output path there,
so on Android the stored last transcript is in capitals). Test:
`tests/test_live.py::test_worker_all_caps_keeps_the_seams`.

**Polish pass** (R-2026-10-22-41): a read-only review of both apps the same evening, fixes applied
where they were safe without a device. Desktop: catalogue text no longer says Shakshuka is the
pick for dictation (shared with Android; installed apps re-fetch it), the chooser rules match the
website again (`test_shared`), Settings never scrolls sideways (horizontal bar off, shorter labels,
details in tooltips), About's privacy text names no model, JSON files are read and written as UTF-8
(Windows code page), the start-at-login command quotes the path, assorted stale strings. Left for
later (need a decision or Windows hardware): Windows ignores neither its own Ctrl+V nor Parlance's
when the hotkey is a modifier (pynput >= 1.8 `injected` flag), MB vs MiB on the Models tab, About's
Jachnun-only benchmark section, letter hotkeys under the Hebrew layout on Windows, a locked Windows
clipboard silently dropping a piece.

## Dictation history: SQLite, search, word counts (0.7.0, 2026-10-22)

**Upkeep, size and volume in Diagnostics (1.009, Daniel 2026-10-29, B-69, B-70;
[sprint](../../planning/sprints/2026-10-29-history-backend.md)):** before 1.009 nothing gave space
back: deleted rows left free pages, the FTS5 index grew by one small segment per insert, and
`history.db-wal` was only ever checkpointed, never truncated. Now:

- New files are created with `auto_vacuum=INCREMENTAL` (set in `History.__init__` before the DDL;
  it only takes on an empty file) and `journal_size_limit` 4 MB (`WAL_LIMIT`).
- `hebrish.history.maintain(path)` opens **its own connection** (autocommit, 30 s busy timeout)
  so it can run in a background thread: FTS5 `'optimize'`, then either a one-off
  `auto_vacuum=INCREMENTAL` + `VACUUM` (a file from before 1.009: `PRAGMA auto_vacuum` is 0) or
  `incremental_vacuum`, then `PRAGMA optimize` and `wal_checkpoint(TRUNCATE)`. Its result
  (`at`, `before`, `after` bytes, `seconds`, `vacuumed`) goes in `meta` key `maintained`.
  **Trap:** `PRAGMA incremental_vacuum` frees one page per step, and Python's `execute()` steps
  once; without `.fetchall()` it freed a single page (found by the test, 2026-10-29).
- The app's connection now has a 10 s busy timeout, so a transcript saved during upkeep waits
  instead of failing. `Controller.maintain_history` runs it from the 10-minute `_periodic_check`
  when `History.due()` (24 h since the last run) and only while idle with nothing pending, since
  the first conversion is a full VACUUM; Diagnostics → *Tidy now* runs it regardless.
- Diagnostics has a **History** card (`DiagnosticsPage.show_history_card`, refreshed on show and
  after upkeep, not on the 1 s tick because `stats()` is ~0.1 s at 200,000 rows): words and
  dictations all told through `window.kilo` (now also fifths of a million from 1M: `1.2M`; Daniel
  asked for no exact figures there), audio hours, days active, database size (free space in the
  tooltip) and when it was last tidied. *Show last 7 days* draws words per local day
  (`History.daily`) as a painted bar chart (`DayBars`), no charting dependency.

Tests: `tests/test_history.py::test_maintain_compacts_and_converts_an_older_file_once`,
`::test_new_file_uses_incremental_vacuum`, `::test_daily_counts_last_7_days_with_empty_days`,
`tests/test_history_counts.py`. Verified 2026-10-29 by an off-screen render of the Diagnostics page
on ~1,000 synthetic rows. **Not yet verified:** the one-off VACUUM on a large real database (it
holds the write lock for its duration; the 200,000-row file is 170 MB).

**Counts in K, WAL (1.009, Daniel 2026-10-28, B-66):** the History tab's tiles round words and
dictations from 1,000 up to the nearest thousand (`window.kilo`: 12,345 -> `12K`), with the exact
figures in each tile's tooltip. `History.__init__` sets `journal_mode=WAL` and `synchronous=NORMAL`,
so the database is `history.db` plus `history.db-wal`/`-shm` (`size_bytes` already counts
`history.db*`). Scale check on 2026-10-28, a synthetic 200,000 rows (46.2 M characters, 170 MB on
disk, laptop): `search` 219 ms, `recent(100)` under 1 ms, `stats` 126 ms, `add` 0.2 ms. That
answers the earlier "query speed on tens of thousands of rows" gap. Daniel asked whether a document
database (MongoDB) would be better: no. It would need a server, and the history is a single user's
rows with a fixed schema; SQLite gives transactions, FTS5 and a place to store B-16 vectors.
Tests: `tests/test_history_counts.py`.

**Text only, CSV export (0.7.3, 2026-10-22, D-2026-10-22-20, B-37):** `keep_audio` and its
Settings checkbox are gone (`config.upgrade` drops the key); `History.__init__` deletes any
`history-audio/` left by 0.7.0-0.7.2 and sets those rows' `audio` to NULL (`drop_audio`). The
`audio` column stays, always NULL, so the schema needn't change again. History → Export… offers
CSV (`History.export_csv`, columns `History.CSV_COLUMNS`: local ISO timestamp, text as corrected,
model label, model_rev, the model's original text when corrected, seconds, words, source, uid;
UTF-8 with a BOM for spreadsheets) next to JSON Lines (every column). Tests:
`tests/test_history.py::test_audio_left_by_older_versions_is_deleted`, `::test_export_csv`.

**Schema 2 (0.7.3, 2026-10-22, R-2026-10-22-43, B-36):** each row also records `model_rev`, the exact
weights (the active version's manifest `revision`, the Hugging Face commit its files came from), and
`decode`, a JSON object: `app` version, `engine`, `device`, `threads`, `vad`, `all_caps`, and for
dictation `live_insert_s` and (streaming) `stream_release`. Daniel wants to see, as model versions
iterate, which words keep being mistranscribed; the label alone ("sabich Sabich v2.0") can't tell two
builds of one version apart, and the app's cut and release rules change between app versions.
`History._migrate` adds both columns to a schema-1 database once (`ALTER TABLE`; older rows stay
NULL). History export includes them. Consumer: Daniel's private `dictation-history-dataset` skill
(`mine_history.py versions`). Tests: `tests/test_history.py::test_rows_record_the_exact_weights_and_decode`,
`::test_schema_1_database_gains_the_columns_once`.

Daniel, 2026-10-22 (D-2026-10-22-13, R-2026-10-22-13/14/15): the Dictate tab's text box collected
every take into one blob; history was the last 50 transcripts in `history.json`, off by default.
Now:

- **Text box clears per take** (`clear_each_take`, default on): `Controller.start()` calls
  `MainWindow.new_take()` before recording, so the last result stays visible until the next take.
- **Every transcript is kept** (`keep_history`, default on again) in `DATA_DIR/history.db`
  (`hebrish/history.py`): table `dictations` (`uid`, `at`, `text`, `words`, `seconds`, `model`,
  `source` dictate|file|import, `audio`, `original`), an FTS5 index `dictations_fts` kept in step
  by triggers, and `meta` (`schema`, a random `device` id, `created`). `uid` and `device` exist
  so rows can later be merged across devices or backed up without collisions (Drive backup,
  accounts: backlog). The 0.6.x `history.json` is imported once, then renamed
  `history.json.imported`. Configs saved before 0.7.0 (no `clear_each_take`) get
  `keep_history` on once: since 0.5.0 their `false` was the forced default.
- **Search** is FTS5 keyword search: every word must match, each as a prefix, ranked by bm25,
  with matches bolded from `snippet()`. Not semantic: that is a backlog item, because it needs a
  text-embedding model the app doesn't ship (sherpa-onnx has none, and the .deb bundles no
  Python onnxruntime).
- **Word counts**: today, the last 7 days (today included) and all time, from local midnight
  (`History.stats`), with audio minutes and days active.
- **Audio** (`keep_audio`, default off): the decode worker keeps each live piece's samples and
  passes the whole take with `transcribed`; `history-audio/<uid>.wav`, 16 kHz mono int16, about
  1.9 MB a minute. **Correct** in the History tab stores the edited text and keeps the model's
  text in `original` (first edit only), so (audio, original, corrected) triples can become
  training data.
- File-tab transcripts go in too (`source` file, no audio: the file is the audio).
- The History tab shows the database path and size, with Open folder and Export (JSON Lines).
- Rows are hidden before `deleteLater()` when the list refreshes: off-screen renders (and any
  refresh without a trip through the event loop) otherwise painted old rows under new ones.

Verified 2026-10-22: `tests/test_history.py`, and an off-screen render with sample rows (search,
counts, a simulated take with audio). **Not yet verified:** a real take on the installed app,
and query speed on a database of tens of thousands of rows (FTS5 should be fine; untested).

## Insert-as-you-go presets, Stop and send (0.7.0, 2026-10-22)

Daniel asked (2026-10-22) for text to arrive sooner during a take, and for a way to submit a
chat box (his case: Claude Code) without losing the words still being transcribed when he hits
Enter. Decisions: `planning/decisions.md` in this repo.

- **Presets:** `live_insert_s` stays a number of seconds. Settings shows `ui/window.py` `LIVE`:
  Off 0, Fast 5, Normal 7 (default; the old 10 cut by a third), Relaxed 10, and Custom (data
  `-1`, which reveals a 3–60 s spin box). Any stored value that is not a preset (15, 20 and 30
  were the old choices) shows as Custom with that value, so nothing is lost.
- **Migration:** `config.upgrade()` moves a stored 10 to 7 once, only for configs without
  `send_chord` (that key is the 0.7.0 marker). Up to 0.6.3 10 was the default and every config is
  saved whole, so a 10 says nothing about a choice. A 10 picked from Relaxed after 0.7.0 stays.
- **`live_cut` at 5 s** needs no constant changes: it searches the last `LIVE_SEARCH_S` = 6 s, so
  at 5 s the whole take is searched; the 0.6 s pause rule still applies. Test:
  `tests/test_live.py::test_cuts_at_fast_interval`. Not measured: how much accuracy Fast costs
  (shorter pieces, less context per decode, more cut points).
- **Stop and send:** action `send` in `hotkey.ACTIONS`, slot `key_send`. `Controller.do_action`
  sets `_send_take = _take` and stops; pressed while the take is already stopped and still
  decoding (`state == "busy"` and `_stopped_at` set), it marks that take. The decode worker, after
  the final piece's paste, calls `_send()`: 150 ms wait, then `inserter.press(send_chord)`. Only
  when output is `paste` and the take produced text (`parts`). `press()` is new on both inserters
  (`LinuxInserter` via uinput, `WindowsInserter` via pynput), split out of `insert()`.
- **Key sources never grab**, so a Stop and send key also reaches the focused app. Don't bind
  it to Enter itself: that Enter would submit at once. Use a spare key or pedal (F13–F24).
- **Not verified on Windows** (no machine; CI tests only). Android has no equivalent yet:
  `planning/backlog.md`.

## Outputs as switches; the text box off by default (1.000, 2026-10-24)

Daniel, 2026-10-24: with Output on paste, every take also appeared in the Dictate tab's text box,
"which I definitely don't want". Asked for the outputs as toggle buttons that combine ("so you could
choose to have what we currently have"), paste at the cursor only by default, a slightly larger
text in the box, and "a blank line inserted between transcriptions" so separate thoughts read as
blocks. D-2026-10-24-02.

- **Config:** `insert` (paste | clipboard | app) is replaced by three booleans, `out_cursor`
  (default on), `out_clipboard`, `out_window` (both off). `config.upgrade` maps an old `insert`
  once: paste → cursor only (so the box goes quiet on existing installs too, as asked), clipboard →
  clipboard only, app → window only; and sets `clear_each_take` off (its default since 1.000).
- **Where the switches act** (`ui/app.py`): `_show` emits `Signals.piece` only with `out_window`;
  `_insert` pastes with `out_cursor`, else copies the piece with `out_clipboard`, else nothing.
  With `out_clipboard` the **whole take** is copied in `_done` (ALL CAPS applied), after
  `CLIPBOARD_AFTER_PASTE_MS` (600) when also pasting, so the target app reads the last piece
  before the clipboard changes (I: the delay is a guess, not measured). Stop and send needs
  `out_cursor`. History is written whatever the switches say.
- **At least one output stays on** (window `_on_output`, tray `_tray_output`): with none, a take
  would only reach History and look like nothing happened.
- **UI:** three checkable buttons in the Dictate tab (`OUTPUT`, `OUTPUT_TIPS`), green when on
  (`BRAND_GREEN`); the tray's Output items became independent checks, the paste shortcuts stay a
  radio group, enabled while `out_cursor` is on.
- **Text box:** 16 px (was 14). `new_take(clear)` runs at every take start; unless
  `clear_each_take`, the take's first piece goes after exactly one blank line (`_take_break`;
  trailing spaces and breaks are normalised by rewriting the box, which resets its undo stack).
- Tests: `test_config_outputs.py`, `test_window_takes.py`, `test_tray_output.py`, and
  `test_live.py`'s worker harness. Screenshot checked off-screen (2026-10-24); not used on a real
  session yet (I).

## Paste last transcription, and "No text field" (1.000, 2026-10-24)

Daniel, 2026-10-24: with paste at the cursor only, a take pasted into the wrong window is lost
("I'm not going to have a way to retrieve that text"). Asked for the last transcription kept in
memory with a customizable shortcut to paste it, and, when the transcription fires with no text
input position, a pop-up "no text target available" with a Paste button. Drift detection (the
user left the window the take started in) is backlog I-14. D-2026-10-24-03.

- **Paste last** (`Controller.paste_last`): `last_text` is set in `_done` (ALL CAPS applied, as
  pasted); empty after a restart, then History's newest row (with `keep_history`). Pastes with
  `trailing_space`, 0.25 s after the trigger on a thread, so the action key or the click has been
  released before the chord. Ignored during a take. Triggers: action key `key_paste_last`
  (`hotkey.ACTIONS`, so Settings → Action keys shows it; a single key like the other action keys,
  not a chord), the tray's *Paste last transcription*, the overlay's Paste.
- **No text field** (`hebrish/focus.py`, opt-in `detect_no_field`): after a take with
  `out_cursor`, `focus.text_target()` runs on a thread; only `False` acts: `_show_no_field` copies
  the whole take to the clipboard and puts the overlay in state `nofield` (amber mic, label, Paste,
  ×; mic and Paste send `paste_last`, × `dismiss_no_field`) for `NO_FIELD_S` (30 s). The overlay
  shows it even when set to off, because it is the only window that doesn't take the focus, so
  the user can click into the field and then Paste. Why opt-in, with measurements, in focus.py's
  docstring: AT-SPI is off by default on KDE (the setting turns it on via `busctl`, also at
  start), and Konsole's focused object is a non-editable "filler", hence the terminal allowlist.
  The .deb recommends `python3-gi` and `gir1.2-atspi-2.0`; without them the check says None.
  Windows: no check (None); Paste last works there.
- Tests: `tests/test_paste_last.py`. Overlay state rendered off-screen (2026-10-24). The AT-SPI
  query was run against a live KDE session (Konsole active); the prompt itself not yet seen in use (I).

## App updates in the app (0.6.2, 2026-10-21)

Model updates are `model_store`'s job; `hebrish/app_update.py` (no Qt) is for the app itself.

- **What it checks:** `GET https://cdn.hebrish.app/downloads/latest.json` (the manifest
  hebrish.app's `/get/<os>` follows) and compares `files.ubuntu.version` (Linux) or
  `files.windows.version` with `hebrish.__version__`, numerically (`parse_version`: a leading
  `v`, a Debian revision and a suffix like `rc1` are dropped, trailing zeros ignored, so
  0.10.0 > 0.9.0; since 2026-10-24 versions are M.NNN, and 1.000 → (1,), 1.010 → (1, 10), so
  1.000 > 0.10.0 and 1.010 > 1.009: tested in `tests/test_app_update.py`). The top-level `version` is never used: Android and desktop version
  separately (on 2026-10-21 Android was 0.7.0, desktop 0.6.1).
- **The GET goes through `model_store._get`**, for its `User-Agent`. Cloudflare's bot filter
  answers 403 to urllib's default `Python-urllib/3.x` on cdn.hebrish.app (V, 2026-10-21: plain
  `urllib.request.urlopen` → 403; `app_update.fetch()` → `files.ubuntu.version` 0.6.1).
- **When:** 30 s after start (one GET, off the GUI thread), then whenever the 10-minute
  `_periodic_check` finds `app_last_check` (state.json) a day old. Off: Settings → App updates
  (`app_update_check`, default on). Manual: Settings → App updates → *Check now*, and the tray's
  *Check for app update*.
- **Not nagging:** a strip under the header (`#updateBar`, `MainWindow.show_app_update`), which
  unlike `banner()` never raises the window or switches tab, with one action and *Not now*.
  *Not now* stores `app_dismissed` = that version in state.json: the strip stays hidden until a
  newer version (a manual check shows it anyway). The tray notification comes once per version
  (`app_notified`), and not for a dismissed one.
- **Classification (`install_method()`), in order:**

  | Method | Rule | Offer |
  | --- | --- | --- |
  | `windows` | `sys.platform == "win32"` and `sys.frozen` (PyInstaller) | *Download page* → `hebrish.app/download#windows` |
  | `source` | Windows unfrozen, or Linux where the `hebrish` package isn't under `/usr/lib/hebrish` (a checkout, `install.sh`'s venv) | text only |
  | `apt` | under `/usr/lib/hebrish` and `/etc/apt/sources.list.d/hebrish.sources` exists | *Update now* (pkexec, below) |
  | `deb-manual` | under `/usr/lib/hebrish`, no sources file (0.6.1 and earlier, or the user deleted it) | *Download page* → `#ubuntu`, saying the new .deb adds the repository |

  The sources file is checked, not the key or apt's lists: it is what the .deb ships and what a
  user deletes to opt out. (I) A sources file that exists but is broken (wrong key) classifies
  as `apt`; the pkexec run then fails and the strip shows apt's last error lines plus the
  terminal command.
- **The `apt` update**, one pkexec call (`app_update.APT_SCRIPT`):

  ```
  pkexec sh -c 'apt-get update -o Dir::Etc::sourcelist=/etc/apt/sources.list.d/hebrish.sources -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 && DEBIAN_FRONTEND=noninteractive apt-get install -y --only-upgrade -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold hebrish'
  ```

  Noninteractive + confdef/confold: pkexec gives no terminal, so a dpkg conffile question
  (e.g. after the user edited `hebrish.sources`) would otherwise hang the run; the user's file wins.

  Only the Hebrish source is refreshed: it is a 2-file fetch instead of every source on the
  machine, and a broken unrelated third-party source can't fail the update. `--only-upgrade`
  never installs anything new; dependencies resolve against the lists already on disk.
  Verified 2026-10-21 on Ubuntu 26.04, apt 3.2.0, as a normal user (V):
  - `--print-uris update` with those options lists 13 URIs, all on cdn.hebrish.app. The
    relative form `Dir::Etc::sourcelist=sources.list.d/<x>.sources` (resolved against
    `Dir::Etc`) works too; the absolute path is used for clarity.
  - A `.sources` name is parsed as deb822.
  - **`APT::Get::List-Cleanup=0` is required.** In a scratch `Dir::State::Lists`, an `update`
    restricted to the Hebrish source with the default cleanup deleted the Ubuntu `InRelease`
    and a dummy `Packages` file already there. Without the option, the real run would delete
    every other source's lists, and the `install` (and Software Updater) would see only
    Hebrish's packages until the next full `apt update`. With it, both files stayed.
  - In that scratch dir, the restricted `update` fetched `InRelease` + `Packages` from the live
    repo, and `apt-cache policy hebrish` showed candidate 0.6.1-1.
  - **Not run with pkexec or as root (I).** Not verified: the polkit dialog's text, and the full
    upgrade replacing the running app's files. `pkexec` exits 126 when the dialog is dismissed and
    127 when authorisation fails (pkexec(1)); both map to a message and keep the strip, with
    "Try again".
- **After a 0 exit**, `dpkg-query -W -f='${Version}' hebrish` is checked, because
  `apt-get install --only-upgrade` also exits 0 when the repo has nothing newer. That happens
  when latest.json is updated before `publish-apt.sh` runs (hence Releasing step 4's order). It
  then says "The Hebrish repository doesn't offer X yet".
- **Restart:** on success, if no take is in flight, a dialog offers to restart. Otherwise there is
  a notification, and the tray gets *Restart Hebrish to finish updating* (Settings gets a button).
  `Controller.restart()` → `app_update.relaunch()` starts
  `sh -c 'while kill -0 <pid>; do sleep 0.2; done; exec /usr/bin/hebrish'` in its own session,
  then quits. Waiting for the old pid matters: started at once, the new instance would find the
  old single-instance socket still listening, send it `show` and exit. (V, 2026-10-21: the
  wait-then-exec loop, with a dummy pid and command; the real restart after a real upgrade is
  (I).) Until the restart, `app_installed` stops later checks from offering the same version
  again.
- No pkexec (minimal installs): the strip says to run `sudo apt update && sudo apt install
  --only-upgrade hebrish`.
- `--selftest` (the Windows CI build) also prints `latest app:` from `app_update.fetch()`, so
  the frozen build's TLS and User-Agent path to cdn.hebrish.app is exercised.
- Rendered off-screen (V, 2026-10-21) through the real `Controller` with a fake `Release("0.9.0")`:
  the strip for all four methods and the error state, Settings → App updates, dismiss (hidden,
  stays hidden on a re-check of 0.9.0, shown for 0.9.1). Not tried on Windows.
- Tests: `tests/test_app_update.py` (version order, latest.json parsing, classification with
  fake paths, the apt command, the pkexec exit codes, "repo has nothing newer").

## Models

Since 0.6.0 the catalogue is `../shared/catalogue.json` (schema 2: lines and variants; the
protocol is in `../shared/update-protocol.md`, "Catalogue v2"), bundled as
`hebrish/data/catalogue.json` (`tests/test_shared.py` fails if the copies differ). Each update
check first re-fetches it from `catalogue_v2_url` into `~/.local/share/hebrish/catalogue-v2.json`;
an unparseable or wrong-`schema` copy is ignored and the bundled one is used. Up to 0.5.2 it was
`../shared/models.json` (schema 1) from `catalogue_url` into `catalogue.json` (builds up to 0.1.2
use the pre-2026-10-19 repo name `Parlance-Dictation` and depend on GitHub's rename redirect, see
`android/docs/maintaining.md`, "Repo name"); that file and its cache stay for those builds. So **publishing a
model needs no app release**: push the HF repo (files: `encoder.int8.onnx`,
`decoder.int8.onnx`, `joiner.int8.onnx`, `tokens.txt`, optional `version.json`), then flip its
entry to `"status": "available"` with `repo` and `subdir`, re-copy the bundled file, push.

- `subdir` may be empty: the stock mirror (`csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8`)
  keeps its files at the repo root. `Model.path()` joins without stray slashes.
- `version_label` is the label for a repo without `version.json` (stock: `v2`).
- Layout: `models/<id>/<version>-<sha12>/`. `state.json` holds `model` (the selected id) and
  `active` (`{id: dirname}`). Pruning old versions never crosses model ids.
- A model in the middle of a download can't be switched away from (the picker is disabled).

Verified 2026-10-19 (V): stock downloaded through `parlance-model download stock` (the command's name at the time) (630 MB,
SHA-256 checked) and decoded the mirror's `test_wavs/0.wav` correctly with the unchanged
engine settings (`feature_dim=128`, greedy search). Code-switch `check` returned v5, r5-en30.

It ships `/usr/lib/udev/rules.d/70-hebrish-uinput.rules` (uaccess on
uinput, the same rule Steam uses) for the paste device. The hotkey still needs the
`input` group, because a uaccess rule on keyboards would let any seat app read keystrokes.

Verified 2026-10-18 (V): 0.1.0 installed with apt on daniellaptop. `ldd` shows no missing
libs in the bundled .so files, and `--toggle` record → transcribe ran from `/usr/bin`.

## Work on the GUI thread (streamlining pass, 2026-10-30)

Measured off-screen with a fresh profile (no model installed): 15 state changes (record, busy,
idle) did 285 reads of `state.json` and the cached catalogue, about 114 ms in all, because every
`update_state()` re-ran `update_model()`. After this pass: 0 reads, about 1 ms (V, off-screen
script driving the controller; with models installed the old cost was higher, as it also walked
each model folder for its size). The rules:

- `model_store.catalogue()` is parsed once and again only when `CATALOGUE_CACHE` changes (its
  mtime, size and inode); the bundled copy once per run (`bundled_catalogue()`). Callers must not
  mutate the dict it returns.
- `MainWindow.update_model()` and `show_history()` rebuild only when their tab can be seen;
  otherwise they mark it dirty and `_refresh_shown` (tab change, `showEvent`) catches up. Call
  them as before: they are cheap when hidden.
- The level meter's 60 ms timer runs only while the window is shown and repaints only while a
  mic is open (Test mic or a take).
- An input stream is assigned to the recorder only after `start()` succeeded, and closing one
  that fails to stop (device unplugged) still takes it off `mics.OPEN`: a half-open stream made
  the recorder look active with no mic.
- A result the user asked for from the tray (Check for model update, Paste last with nothing to
  paste) is also a notification when the window is hidden (`Controller._said`): the status line
  can't be seen from the tray.
- Hotkey capture ("Change…") shows the key source's problem instead of waiting when there is no
  key source, and gives up after `CAPTURE_S` (15 s), so the Change buttons can't stay disabled.

## Local API (B-73, unreleased, 2026-10-31)

`hebrish/local_api.py` serves the loaded model over HTTP so scripts and coding agents on the same
computer can transcribe files (R-2026-10-31-2; client: skill `transcribe-with-hebrish` in
Hebrish-ASR/Hebrish-Agent-Skills). Config `local_api` (off by default) and `local_api_port`
(8723); Settings → Local API. `Controller.apply_local_api()` starts, stops or moves it, at start
and from Settings; a port in use leaves it off and the reason in `Controller.api_error`, shown in
the card.

- **Bind and auth.** 127.0.0.1 only, no token (Daniel, 2026-10-31: "local, unauthenticated").
  Because a web page can still POST to localhost (a multipart form is a CORS "simple request"),
  any request with an `Origin` header is refused (403), and the Host header must be
  `localhost`, `127.0.0.1` or `[::1]` (DNS rebinding). curl, Python `requests`/`httpx` and the
  OpenAI SDKs send no `Origin`, so they are unaffected.
- **Endpoints.** `GET /health` (`status` `ok` or `no_model`, app version, model `{id, name,
  version, streaming}`); `GET /v1/models`; `POST /v1/audio/transcriptions`, OpenAI-compatible:
  multipart with `file` (other fields: `response_format` json | text | verbose_json, `model`
  ignored), or the raw audio as the body with `response_format` in the query string. Errors are
  OpenAI-shaped `{"error": {"message", "type"}}`: 400 unreadable audio, 403 guard, 413 over 1 GB,
  503 no model loaded, 500 decode failure.
- **What the text is.** `Controller.api_transcribe`: `audio.load_file` (ffmpeg, else
  soundfile), `engine.transcribe_chunks(vad=cfg["tm_vad"])`, then per piece `disfluency.chop`
  and the personal dictionary, joined by spaces: Transcription Mode's text before paragraphs.
  No clean-up model and no paragraphs (each adds seconds and a second model; add them as
  request fields if wanted), nothing written to History, no ALL CAPS.
- **Concurrency.** `ThreadingHTTPServer`; the engine takes its lock per piece, so a Voice Typing
  take can slip in between pieces of a long API request, as with Transcription Mode files.
- **Verified** (V, 2026-10-31, Ubuntu): `tests/test_local_api.py` (fake model: shapes, raw body,
  guards, no model, port in use); and the real Sabich v2.3 int8 model behind `LocalApi` driven by
  curl: a 40 s mp3 in 5.1 s on CPU (4 threads), the `Origin` request refused. Not yet run inside
  the full app, or on Windows.

### Control endpoints and agent skills (B-87, 1.018, 2026-11-04)

Daniel (R-2026-11-04-1): control the app from agents, with skills for updating, pulling history and
adding find-and-replace rules, shipped with the app. `GET /v1` lists every route (`local_api.ROUTES`).

- **A second switch.** `local_api_control`, off by default, Settings → Local API. Off: control routes
  answer 403 and transcription works as before. A separate switch, because someone who turned on
  transcription in 1.014 did not agree to serve their transcripts after an update. `/health` has
  `control`: true or false, and no key at all on 1.017 or older, which is how the skills tell.
  Same guards as transcription and no token, following Daniel's 2026-10-31 decision (D-2026-11-04-01).
- **Threads.** Requests run on HTTP threads. `History.db` belongs to the GUI thread (sqlite3 refuses
  it elsewhere), so `history.query/get/texts` open their own `mode=ro` connection; WAL means they
  neither block nor wait for the app. Anything touching `Controller` goes through
  `ui/api_control.Control._main`: `Signals.call`, queued to the bound `Controller._call`, 10 s limit.
  A bound method rather than a lambda: it is sure to run on the GUI thread. Network checks run on
  the HTTP thread.
- **Dictionary.** `dictionary.add` merges heard-as phrases (the tab's form replaces them);
  `dictionary.remove`; both hold one lock over read, change, save. `dictionary.preview` runs a rule
  over History and counts only real changes. Fixed along the way: the Dictionary tab saved its
  in-memory list, so a word written to `dictionary.json` by anything else since the window opened
  was lost on the next tab save. `_dict_add` and `_dict_remove` now start from the file, and
  `Control.dictionary_changed` refreshes the table. **1.017 and older still have this**: a word added
  to the file while the app is open needs a restart before the tab is used.
- **Settings (2026-11-16).** `GET /v1/app/settings` returns `settings` (current values) and `help`
  (what each does); `POST /v1/app/settings` takes `{"key": value, ...}` and answers with `changed`
  plus the same lists. The keys are an allowlist, `api_control.SETTINGS`: outputs, paste and send
  shortcuts, pane and window binding, Enter after silence, Enter guard, insert-as-you-go pacing,
  capitals, sounds, voice detection. They're all read when used, so a change applies from the next
  take with no restart. Each value is checked (type, range, choice; shortcuts through `parse_chord`)
  before any is written, so a bad body changes nothing (400 names the key). At least one output
  stays on. Applied on the GUI thread with `cfg.set`, then `win.sync_output()` for outputs and the
  paste shortcut, and `apply_vad` + `sync_tray_vad` for `vad`. Left out on purpose: paths,
  hotkeys, models, microphones (their own route since B-108), and the local API's own switches. Other Settings widgets show their
  old value until the window is reopened; the saved setting is right.
- **Updates.** `POST /v1/app/update` is the update bar's action: apt only, the user approves pkexec,
  409 with the download page on other installs. `Controller.app_update_error` keeps the failure for
  `/v1/app/status`.
- **Skills.** `hebrish/data/agent-skills/<name>/SKILL.md` are copies from Hebrish-ASR/Hebrish-Agent-Skills
  (edit there). `hebrish.agent_skills` copies them into `~/.claude/skills`, `~/.codex/skills` and
  `~/.gemini/skills`, only for agents whose folder exists: Settings → Local API → Install agent
  skills, or `hebrish --install-agent-skills`. Wrong turn: `~/.agents/skills` was the first target,
  but no source confirmed it as a user-level path (project-level only, 2026-11-04).
  `tests/test_agent_skills.py` checks each API path in the skills against `ROUTES`.
- **Verified** (V, 2026-11-04, Ubuntu): `tests/test_local_api.py`, `tests/test_agent_skills.py`; and the
  real `Controller` (offscreen, isolated HOME, hotkey listener stubbed, no model) with a copy of a
  real history of 4,239 transcripts over HTTP: every route, GUI-thread dispatch confirmed, a tab
  save keeping a word added behind it, control off giving 403. 1.018's .deb: CI's clean-container install and
  selftest, then 1.017 to 1.018 on Ubuntu with `APT_SCRIPT` run through sudo from the live APT
  repository, and `hebrish --selftest` on the result (V, 2026-11-04). **Not run:** `POST /v1/app/update`
  through pkexec, any control route in the installed build, start/stop with a live mic, switching to
  a downloaded model, a model download, anything on Windows (the beta tag skips the Windows job). `python -m hebrish` is unusable for this test while the installed app
  runs: the single-instance socket hands off to it and shows its window.

### Control API: the rest of the app (B-108, 1.042, 2026-11-17)

Daniel approved filling the gaps on 2026-11-17: everything an agent needed the window for. HTTP only
(no MCP server, no CLI); the security model is B-87's unchanged (127.0.0.1, Origin and Host guards,
403 with `local_api_control` off, no token). `GET /v1` describes every route.

- **Dictation actions.** `POST /v1/app/dictation` takes every action key that works on a take:
  `start stop toggle pause resume retake discard send paste_last` (`api_control.DICTATION`). Each runs
  `Controller.do_action`, the action keys' own dispatcher, on the GUI thread, so the API can't drift
  from the keys. Differences on purpose: the Pause key toggles, the API has `pause` and `resume`, each a
  no-op when already there; and where the key silently does nothing (`pause`, `resume`, `discard` with no
  take recording; `send` with nothing recording or transcribing; `paste_last` while not idle) the API
  answers 409, so an agent knows. `retake` when idle starts a take, as the key does. The reply and
  `/v1/app/status` carry `paused`.
- **History writes.** `PATCH /v1/history/{id}` `{"text": ...}` corrects a transcript and
  `DELETE /v1/history/{id}` deletes one. Both run on the GUI thread through the app's own `History`
  connection (`update_text`, `delete`), exactly as the History tab's Correct and Delete, then
  `show_history(keep_limit=True)` redraws the tab (or marks it dirty when hidden). `update_text`
  keeps the model's first text in `original`, so `GET /v1/history?edited=1` finds API corrections too;
  the same text again changes nothing (`changed: false`, `original` stays empty). Reads still use
  their own read-only connection. `DELETE /v1/history` with no id is 404 (`local_api._matches`: `{id}`
  is one non-empty segment; before, the prefix match let `/v1/history` stand in for `/v1/history/{id}`).
  **Stale GUI, the B-87 dictionary problem for History:** the tab's Correct used the row as drawn, so
  it showed text an agent had since replaced and wrote the user's edit over it. `_edit_entry` now
  re-reads the row (`History.get`) before the dialog, and again after it (the dialog spins the event
  loop, so an API write can land meanwhile): deleted means a status line, changed means "Save your
  version over it?". And `History.relayout` (the Transcription tab re-flowing paragraphs) now skips
  a row with `original` set, so a correction, by hand or by API, is never re-flowed away.
- **Microphones.** `GET /v1/app/mics`: `choices` (System default `""`, Preferred order `"@preferred"`
  with the order by name, then each connected mic that can be opened: `value` = the device name the
  setting stores, `key` = its stable identity from `hebrish.mics`, alias as `name`, `type`, `bus`),
  and for `audio_device` (Voice Typing) and `tm_audio_device` (Transcription Mode) the stored `value`
  and `in_use` (the tab's "In use:" text). Listing runs on the GUI thread: `mics.list_mics` re-initialises
  PortAudio (skipped while a stream is open) and must not race a stream opening; new mics are
  remembered in `mics`, as the mic boxes do. `POST /v1/app/mics` takes either or both settings, a mic
  by `value` or `key`, all checked before any is written. Then `win.mics_changed()` refills both mic
  boxes, the Microphones card's switch is synced, and a running Test mic re-opens on the new mic, as
  the tab's `_on_mic`. Refused (409): changing `tm_audio_device` while Transcription Mode records; the
  tab switches the live stream and shows a dialog if that fails, which an HTTP request can't answer.
  A dictation mic change during a take applies from the next take (`mics.resolve` runs at start).
- **Model housekeeping.** Download progress: `Controller.download_progress`, set by `download()`'s
  progress callback on the download thread as one dict assignment (`id`, `version`, `fraction`, `done_mb`,
  `total_mb`, `phase` downloading | verifying | retrying), cleared in `_downloaded`. `/v1/app/status`
  `models` carries it as `progress`, plus `queued_ids` and `addons_progress` (add-on id to fraction,
  from `addon_done`); `/v1/app/models` adds `downloading`, `progress` and `disk_mb` per model. The model
  lookup before a download (`download_model` → `fetch_latest`) has `downloading` set but no progress
  yet. `POST /v1/app/models/remove` `{"id"}` is the Models tab's Delete without its question:
  `Controller.remove_model` (moved there from `window._delete_model`, which now calls it) unloads the
  Hebrew model first, deletes every version, reloads Hebrew, redraws the tab, and reports a folder
  rmtree couldn't empty (409). Refused (409): not downloaded, the model in use (`current_id`), one
  downloading or queued, and the Hebrew model while the app isn't idle (a take may be decoding on it).
  Add-ons (clean-up, title, paragraph models) have no remove route yet.
- **Transcription Mode.** `POST /v1/app/transcribe` `{"path", "paragraphs", "cleanup", "save_history",
  "save_file"}`. The tab's worker and `_finished` layout moved into Qt-free `hebrish/tm.py` (`run`,
  `layout`), which both the tab and the API now call, so the text is the same for the same file:
  voice detection per `vad`, disfluency chop and dictionary per piece, paragraphs per `paragraphs`
  (default `tm_paragraphs`; `model` without the paragraph model falls back to Time-based with a note),
  then clean-up (default `tm_cleanup`; asked for explicitly without its model: 409). It runs on the HTTP
  thread, blocking until done (minutes for a long file; the engine's per-piece lock lets dictation in
  between), and does not touch the tab's text box. By path only: the agent is on the same computer,
  and a 1 MB JSON body can't carry audio (`/v1/audio/transcriptions` takes uploads). `save_history`
  calls `Controller.remember(source="file")` on the GUI thread (nothing when keep_history is off; a
  note says so); `save_file` writes Markdown as the tab's Save (`transcripts.save`, title first when the
  title model is there and `titles` is on, raw text beside it). Not done: cancel, progress while it
  runs, recording from the mic (the tab's recorder), a Hebrew-model run (`language`).
- **Change events.** `GET /v1/app/events` is a Server-Sent Events stream, so an agent waits for a take
  instead of polling. Events (`local_api.EVENTS`): `ready` first (version, state, paused); `state`
  (`set_state` when the state changes, and Pause/Resume); `take` from `Controller._done`: `{text,
  history_id, language, seconds}`, `history_id` null when keep_history is off, or `{text: null, error}`
  (`no_speech` or the failure); `history` `{action: added | edited | deleted | cleared, id, source}` from
  `remember`, the History tab, the API's writes and Clear; `model` `{id, status: downloading | installed
  | failed | cancelled, error}`. Each carries `id: <n>`, numbered across the app's run. The Controller
  calls `emit(event, data)` (nothing when the API is off); `LocalApi.publish` puts the event on every
  stream's queue with `put_nowait`, so the GUI thread never blocks on a client.
  **Threads.** Each stream holds one handler thread of the `ThreadingHTTPServer` for as long as it is
  open, so the stream must end by itself: on a client that went away (the heartbeat comment written
  every `HEARTBEAT_S` = 15 s fails with a broken pipe), `stop()` (`close_streams` wakes every stream
  with a sentinel, before `shutdown`), control turned off (the Settings switch calls `close_streams`;
  also checked at every wake-up), and a client that falls `EVENT_BACKLOG` (256) events behind (closed
  instead of blocking `publish`). A `closed` event with the reason is sent when the server ends it.
  At most `MAX_STREAMS` (8) at once: the ninth gets 503. No replay on reconnect: `/v1/app/status` and
  `/v1/history?since=` catch up. Tests: `tests/test_local_api.py` (events in order with ids, stop
  closes the stream and leaves no thread, control off, client gone, the cap, a slow client), and
  `tests/test_queued_takes.py` (a take's event from `_done`).
- **Skills.** The bundled `read-hebrish-history` (correct or delete on request, wait on `/v1/app/events`),
  `fix-hebrish-mistranscriptions` (fix past transcripts with `PATCH` on request) and
  `transcribe-with-hebrish` (`/v1/app/transcribe` for paragraphs, clean-up and saving) use the new
  routes, each marked "newer than 1.041". They were edited here first, so Hebrish-ASR/Hebrish-Agent-Skills
  needs the same change before the next copy from there overwrites them (2026-11-17). Not changed:
  `update-hebrish`, `set-up-hebrish-macro-deck` (its button set is the user's layout; pause, retake
  and send buttons are an option for it).
- **Verified** (V, 2026-11-17, Ubuntu): the desktop suite (`tests/test_api_control.py`,
  `tests/test_local_api.py`, `tests/test_tm.py`, `tests/test_queued_takes.py`, `tests/test_agent_skills.py`); and
  the real `Controller` (offscreen, isolated HOME and XDG dirs, port 18731, hotkey listener stubbed,
  downloads and update checks stubbed out, no model) over HTTP: `GET /v1` lists the new routes;
  status has `paused` and `progress`; `pause` when idle is 409; `PATCH /v1/history/1` seen by the
  GUI thread's own connection and by `edited=1`; `DELETE /v1/history/2`; `DELETE /v1/history` 404;
  `GET /v1/app/mics` against the real sound server; `POST /v1/app/mics`; removing a model not
  downloaded and transcribing with no model loaded both 409; an open event stream got `ready`, then
  `history` edited and deleted. **Not run:** any action that records, pauses a real take or pastes
  (no dictation was started); `/v1/app/transcribe` with a model, clean-up or the paragraph model; a
  real download's progress or a real model removal; Test mic following a mic change; anything on
  Windows; the History tab's "changed while you were correcting" question (no GUI was driven).

### Macro Deck controller (2026-11-16, no app change)

Daniel: the local API is meant for hardware and soft controllers too, starting with
[Macro Deck](https://macro-deck.app) 3 (open source; the host runs on the computer, a phone, tablet or browser shows the
buttons). Each button is a Macro Deck *Send HTTP Request* from the host to `127.0.0.1:8723`, so it needs no window
focus and works on Wayland; the host sends no `Origin`, so the browser guard does not refuse it. Template, skill and
setup steps: skill `set-up-hebrish-macro-deck` in Hebrish-ASR/Hebrish-Agent-Skills (bundled here), template
`skills/set-up-hebrish-macro-deck/assets/hebrish-dictation.deck.json`.

- **Push to talk works.** Macro Deck 3.0.2 button triggers are `onShortPress`, `onLongPress`, `onDoublePress`,
  `onTouchStart` and `onTouchEnd` (the editor's trigger list in the host's `wwwroot` bundle). *Hold to talk* sends
  `{"action": "start"}` on touch start and `stop` on touch end; *Tap: start / stop* sends `toggle`.
  Wrong turn ruled out: the Macro Deck plugin's schema notes said there was no press/release pair (they listed only
  the three press triggers); the touch triggers were missed.
- **Model buttons** send `POST /v1/app/models/select` with `"download": false`, so a tap never starts a 660 MB
  download.
- **Verified** (V, 2026-11-16, Ubuntu, desktop 1.035, Macro Deck 3.0.2): the deck built through Macro Deck's MCP
  server, each button's stored triggers read back, and a Send HTTP Request from the Macro Deck host to
  `/v1/app/models/select` (the current model) returned `Succeeded`. **Not run:** a hold or tap from a phone with a live
  mic (asked of Daniel), Windows.
- **Future:** physical stream decks (Elgato and similar) through the same routes; no app change is needed while the
  controller can send an HTTP request.

### Allowed web origins (B-109, 1.042, 2026-11-19)

Daniel (R-2026-11-19-1, D-2026-11-19-01): a mic button inside a self-hosted web app (a labelling tool's
comment box) that starts and stops dictation, which then types into the focused text box. The page's
JavaScript calls `fetch("http://127.0.0.1:8723/...")`, which the 2026-10-31 Origin guard refused. This
relaxes that guard as an opt-in, off by default.

- **Config.** `local_api_web_origins`: a list of exact origin strings (`scheme://host[:port]`, no path,
  no trailing slash), default `[]`. Settings → Local API → *Web pages allowed* (space- or
  comma-separated; `window.parse_web_origins` drops anything that isn't an http(s) origin). `LocalApi`
  takes `web_origins`, a callable read on every request, so a change applies without restarting the
  server. Matching is exact string equality against the browser's `Origin` header: `http://` vs
  `https://`, a port, or a suffix are all different origins.
- **What a web page gets.** `local_api.WEB_ROUTES`: `GET /health` and `POST /v1/app/dictation`, plus the
  CORS preflight (`OPTIONS`) on those two paths. Every other route, method or path from an allowed
  origin is 403 ("web pages may only use ..."), checked in `_guard` before the route runs, so
  transcripts, history, the dictionary, settings, models and Transcription Mode are never served to a
  page. Dictation still needs `local_api_control` (403 without it, as for any client).
- **Unchanged.** No `Origin`: exactly as before (including `OPTIONS` answering 501, as it always did).
  An `Origin` not in the list: 403 "browser requests are not served", no CORS headers. The Host check
  (localhost / 127.0.0.1 / [::1], against DNS rebinding) applies to everyone first.
- **Headers.** Every response to an allowed origin (errors too, so the page can read them) has
  `Access-Control-Allow-Origin: <origin>` and `Vary: Origin`. The preflight answers 204 with
  `Access-Control-Allow-Methods: GET, POST, OPTIONS`, `Access-Control-Allow-Headers: Content-Type`,
  `Access-Control-Allow-Private-Network: true` (Chrome's Private Network Access preflight for a public
  page calling a loopback address) and `Access-Control-Max-Age: 600`. A refused request closes the
  connection, because its body is never read.
- **Recording state.** No new field: `/health` now carries `state` (`idle` | `recording` | `busy`) and
  `paused`, the same `Control.take_state()` the dictation answer (`{"action", "state", "paused"}`) and the
  events stream's `ready` already had. A button shows "recording" when `state == "recording"`. After
  `stop` the state is usually `busy` (transcribing), then `idle`.
- **Risk accepted.** Any script running on an allowed origin can start and stop the mic and so type
  into whatever has focus; it can't read anything back but the state. That is why it is per-origin,
  off by default, and limited to two routes.
- **Verified** (V, 2026-11-19, Ubuntu): `tests/test_local_api.py` (allowed origin with CORS headers,
  control still required, unknown origins and look-alikes refused without CORS, every other route 403
  from an allowed origin, preflight headers, no-Origin unchanged, the list read live,
  `parse_web_origins`); the Settings card rendered off-screen; and the installed 1.042 .deb from the APT
  repository (V, 2026-11-19, Ubuntu) with curl: the preflight (204 and all five headers), `/health` and
  `{"action": "stop"}` from the allowed origin (200 with CORS headers, `state` idle), an unknown origin
  (403, no CORS headers), `/v1/history` from the allowed origin (403). The first 1.042 tag failed CI:
  `test_parse_web_origins` imported `hebrish.ui` without `importorskip("PySide6")` (the known trap); the
  tag was deleted and re-made, nothing had been released from it. 1.042 is an Ubuntu beta; Windows
  and the AppImage stay on 1.041. **Not run:** a real browser page
  (Chrome's newer Local Network Access permission prompt may also ask the user once per site,
  independent of these headers), Windows.

## Empty pieces are decoded again (1.014, 2026-10-31)

Sabich can return nothing for a whole piece of speech, depending on exactly where the piece
starts. `Engine.transcribe_chunks` decodes through `_decode_retry`: a piece with speech that
comes back empty is cut at its quietest 100 ms near the middle and decoded as two halves, then
quarters at most. Don't remove it because a test file decodes fine without it: the failure
depends on piece boundaries. Story and measurements: `docs/debug-log/2026-10-31-empty-piece.md`.

## Transcripts folder, Your data, Backup (unreleased, 2026-10-31)

Daniel, 2026-10-31 (R-2026-10-31-3, R-2026-10-31-4; B-74, B-76):

- **Save** (Dictate and Transcription tabs) writes straight to the transcripts folder, no file
  dialog: `<transcripts_dir>/YYYY/MM/DD/HH-MM-SS.md`, Markdown; `-2`, `-3`, … instead of
  overwriting (`hebrish/transcripts.py`). With a title (B-75, next section)
  the name is `<snake_case_title>_HH-MM-SS.md`; the file format is in the next section. Under the
  Transcription tab's text box: "Transcripts are saved to: <folder>" with **Open** and **Change…**
  (`TranscribePage.sync_saved_to`; the buttons call the window's `_open_transcripts` /
  `_change_transcripts`, the same as Settings).
- **The Hebrish folder** (`files_dir`, Daniel 2026-10-31): one folder for the user's own files.
  Saved transcripts go in `<files_dir>/transcripts`, kept recordings (Save audio) in
  `<files_dir>/recordings`, unless `transcripts_dir` / `tm_audio_dir` set one on its own
  (`config.files_root`, `transcripts_folder`, `recordings_folder`; always resolve through these,
  never read the raw keys). Default `<Documents>/Hebrish`, where Documents is `XDG_DOCUMENTS_DIR`
  from `~/.config/user-dirs.dirs` (localised names such as `~/Dokumente` work), else `~/Documents`,
  else `~`. Settings → Your data offers the default, `~/hebrish`, or Other…. Settings, history,
  dictionary and models stay in `CONFIG_DIR` / `DATA_DIR` (`~/.config/hebrish`,
  `~/.local/share/hebrish`): that is the XDG convention for app state, so they don't move with
  it. Ruled out: `~/.app-data/hebrish` (no Linux convention uses it). Before this the defaults were
  `~/Documents/Hebrish transcripts` and `~/Documents/Hebrish recordings`: `config.upgrade` pins
  either one into its own key when a config without `files_dir` finds it on disk, so nothing
  already saved seems to vanish. The Folder… button by Save audio is gone; the recordings folder
  is set in Settings → Your data (Recordings folder…).
- **Settings → Your data** lists every place user data lives: the Hebrish folder, saved
  transcripts and recordings, history (`DATA_DIR/history.db`,
  SQLite, with size and count), the transcripts folder, `dictionary.json`, `config.json`, the
  models folder; refreshed whenever the Settings tab is shown. The History tab's storage card
  names the database as SQLite and points there.
- **Back up…** (Your data, and the History tab): `hebrish/backup.py`, on a worker thread. One
  archive, `tar.gz` (default) or `zip` (`backup_format`), default name
  `YYYY-MM-DD_HHMM_hebrish-backup_<host>_<n>-dictations.<ext>`, saved where the user picks
  (`backup_dir` remembers it; default `~/Documents`). Contents under one top folder named like the
  file: `manifest.json` (app version, time, host, device id, counts, first/last dictation, source
  paths), `history/history.db` (SQLite backup API from a read-only connection: consistent while
  the app writes, WAL included), `history/history.jsonl`, `transcripts/…`, `dictionary.json`,
  `config.json`. Left out: models (re-downloadable) and saved Transcription-tab recordings
  (large). Written to `<name>.part` and renamed, so a failed backup leaves no half file. No
  restore yet.
- Tests: `tests/test_transcripts.py`, `tests/test_backup.py` (both formats, an open WAL database).

## Transcript in one go, Next recording, titles, versions (unreleased, 2026-10-31)

Daniel, 2026-10-31 (R-2026-10-31-5; B-75, B-77, B-78). Code: `hebrish/ui/transcribe.py`,
`hebrish/transcripts.py`, `hebrish/titles.py`, `hebrish/cleanup.py`.

- **In one go (B-77).** The Transcription tab no longer fills the box piece by piece: the worker
  collects the pieces and `_finished` puts the finished transcript (paragraphs or clean-up already
  applied) in the box in one edit (`_place`, one undo step). The progress bar stays hidden for
  `SHOW_PROGRESS_S` (5 s), then shows "Transcribing… m:ss" (elapsed, no percentage; the bar still
  fills by progress). Cancel shows from the start. Side effect: the old "you edited the transcript
  while it was transcribing, so it wasn't cleaned up / re-flowed" cases are gone, because nothing
  is in the box until the end (`_live`, `_edited` removed).
- **Next recording (B-77, `tm_next`).** In the Transcript card's header: *Adds to this transcript*
  (default; after a blank line) or *Starts a new transcript* (replaces the box; the earlier one is
  already in History). A transcription that produced no text leaves the box alone either way.
- **The document behind the box** (`TranscribePage._doc`): the first part's time, each part's raw
  text (as transcribed, before clean-up), speech model(s), audio seconds, sources, clean-up model,
  and what was last saved. Reset by Clear and by *Starts a new transcript*. Typing into an empty
  box and saving still works (no `_doc`: saved with the current model and now).
- **File format (B-78, `transcripts.render`).** YAML front matter (`title`, `date` ISO with offset,
  `version`, `generator` "Hebrish <version>", `model`, `audio_seconds`, `source`, `cleanup_model`,
  `versions` = the manifest's name; empty keys left out; strings JSON-quoted, which is valid YAML),
  then `# <title>` (or `# Transcript`), `## <Weekday> <d Month yyyy>, HH:MM`, and a credit line
  "*Transcribed by Hebrish 1.014 with Sabich v2.3 on 31 October 2026.*", then the text. The Dictate
  tab's Save writes the same format (source "voice typing", no title).
- **Versions (B-78).** Never overwritten: `<stem>.md` is what was in the box (edits included);
  `<stem>.raw.md` the raw transcription, written only when its words differ from the box (compared
  with whitespace collapsed, so a re-flow alone doesn't count); `<stem>.cleaned.md` (`-2`, … on
  repeats) from **Save cleaned copy**. `<stem>.json` (schema 1) holds the shared fields and one
  entry per version (`kind`, `file`, `written`, `words`; cleaned: `of`, `cleanup_model`,
  `cleanup_kept_raw`). A stem is free only when both its .md and .json are. Save on an unchanged
  box says "Already saved" instead of writing a second set.
- **Save cleaned copy.** Button plus a model picker (the downloaded clean-up models; the picker
  hides when only one is downloaded, the button when none is). Saves the original first if
  needed, runs `cleanup.run` on the box text with that model, writes `<stem>.cleaned.md`; the box
  is not changed. A clean-up that kept every chunk raw is an error, not a copy.
- **Titles (B-75, `titles.py`).** The title model is a catalogue add-on of kind `text_title`
  (`title-gemma-270m`: gghfez/openwebui-title-generator-270m-gguf, Q8_0, 292 MB, pinned by commit
  and SHA-256), downloaded and served exactly like the clean-up models (same llama-server build).
  Models → Utilities → Post-processing shows its row, a *Give saved transcripts a title* switch
  (`titles`) and *Longest title* (`title_max_chars`, 16–120, default 60). Save writes the title
  first ("Writing a title…") on the worker thread; any failure saves without one.
  Prompt: Open WebUI's default title prompt, which the model was trained on, in Gemma's template,
  first 1,200 words, greedy, 40 tokens. Its reply is JSON with emojis; `titles.clean` keeps the
  title's letters, digits and `& - ' , : + / . #`, strips quotes and a final full stop, and `fit`
  cuts at a word end without a dangling "and"/"&"/"the".
- **Add-on lookup merges the cached and bundled catalogues (2026-10-31).** `cleanup._all` takes the
  cached catalogue's add-ons, then every bundled add-on whose id the cache lacks. Never fall back
  to the bundled copy only when the cache has none of a kind: a cache from before an add-on was
  published then hides it from `entry()` ([debug log](../../docs/debug-log/2026-10-31-title-model-download.md)).
- **How the title model was picked (2026-10-31, laptop CPU, llama-server b11982, greedy).** Four
  transcripts (a shopping note with makolet/Shufersal, a Hebrish release note, a vaad bayit /
  arnona / iriya note, 1,200 words of the 2026-10-22 voice note). S1-mini by Superwhisper with a
  title prompt: echoed and cleaned the transcript (it is trained only to clean), so it can't double
  as the title model. Supra-Title-350M-exp: good phrasing but "Hebrish" became "Hebride".
  Supra-Title-50M: "Hbrish". OpenWebUI 270M: "Milk & Shufersal Order", "Hebrish Android Mic Fix",
  "Vaad Bayit Elevator Repair", 0.3–1.9 s each. Not tried: TitleOS Lightning 1.7B (1.1 GB, more
  than a title needs). Through the app's code path: "Milk & Shufersal Ordering" (60 chars) and
  "Milk & Shufersal" (20).
- **One llama-server per add-on.** `cleanup._servers` is keyed by add-on id, so a title and a
  clean-up don't evict each other's process; each stops after `IDLE_S`. `cleanup.stop(aid)` stops
  one, `stop()` all (app quit). Choosing another clean-up model stops the previous one's process.
  `cleanup.entries(kind)` / `_all(kind)`: `text_cleanup` by default, `None` for every llama kind
  (downloads, runtime clean-up, `entry()`). Android reads an add-on only through its `android` block
  (CleanupStore.kt, per kind); the title entry has one since B-75a (2026-10-31), and `android`/`phone`
  in its `platforms`/`devices` don't change `offered()` here (it checks this OS and `runtime`).
- HF: both third-party models are in the Hebrish collection "Integrated Models"
  (<https://huggingface.co/collections/Hebrish/integrated-models-6ae60b8846603b646d05cc1f>, created
  2026-10-31).
- Tests: `tests/test_titles.py`, `tests/test_transcripts.py`, `tests/test_cleanup.py` (the last two
  tests: one-go text and Next recording; Save with a title, Already saved, Save cleaned copy).
  Not yet tried in the running app or on Windows.

## Audio into the model: 16 kHz mono everywhere (audit and fix, 2026-11-02, unreleased)

Daniel asked (2026-11-02) whether audio is converted to what the models were trained on (16 kHz,
mono) before inference, on every platform. Audit result, per path:

| Path | What reaches the model | Where |
| --- | --- | --- |
| Desktop mic (Voice Typing, Transcription Mode tape) | Opened as 16 kHz, 1 channel, float32; the OS audio stack (PipeWire/Pulse on Linux, MME/WASAPI on Windows) resamples and downmixes | `audio.Recorder._open`, `longform` `sd.InputStream` |
| Desktop file import, local API | ffmpeg `-ac 1 -ar 16000 -f f32le` when ffmpeg is installed | `audio.load_file` |
| Desktop file import without ffmpeg (Windows by default: ffmpeg isn't bundled) | soundfile decode, channel mean, then `audio._resample` | `audio.load_file`, `_resample` |
| Android mic (keyboard, floating mic, Try it, Transcription) | `AudioRecord` at 16 kHz, `CHANNEL_IN_MONO`, PCM 16-bit, `VOICE_RECOGNITION` source | `core/Recorder.kt`, `core/Tape.kt` |
| Android file import | none: Android has no file import (2026-11-02) | |

The only gap was the last desktop row. `_resample` was a box filter plus linear interpolation:
measured on a 48 kHz file with a 1 kHz and a 12 kHz tone, the 12 kHz tone folded down to 4 kHz
only **12.5 dB** below the 1 kHz tone. Fix: `_resample` uses soxr (`HQ`, the resampler ffmpeg
itself offers) when it is importable; the same measurement gives **-162 dB**. soxr is in the
`windows` extra in `pyproject.toml`, and the Windows PyInstaller step has `--collect-all soxr`
(it is imported lazily, so PyInstaller would not find it alone). If soxr is missing, the old
filter is still used, so a packaging miss degrades and does not break imports. Not yet verified
on a built Windows installer.

Not changed: the mic paths already ask for the model's format, so no extra stage is needed
between "Transcribe" and inference. Not tried: loudness normalisation before inference (a
separate question from format matching).

## Try a sample (unreleased, 2026-11-02)

Daniel (2026-11-02): ship test recordings so anyone can try the model without finding a recording
of their own. Transcribe tab, **Try a sample** (a menu next to "Open an audio file…"), hidden when
a build has none. List: `audio.SAMPLES`, files in `hebrish/data/samples/` (package data, so the
.deb, AppImage and Windows build all carry them):

| File | What | Size |
| --- | --- | --- |
| `test-codeswitch.flac` + `.txt` | 1-minute read script, English with romanized Hebrew terms | 0.96 MB |
| `test-tech.flac` + `.txt` | 1-minute read script, tech vocabulary | 1.09 MB |
| `test-mixed.flac` + `.txt` | 1-minute read script, both | 0.99 MB |
| `test.mp3` | Real 67-minute voice note (project update 2026-10-22, <https://hebrish.app/updates/2026-10-22>), 16 kHz mono 32 kbps MP3 | 16.1 MB |

- The `.txt` beside each short take is the exact script read, so it is the reference transcript.
  The three are scripts `cs-01`, `tech-01`, `mixed-01` of validation set v1.0
  (`Hebrish/Hebrish-Validation`, recorded through the capture app, Voice-Training-Recorder).
- Short takes: recorded 2026-11-02 on the laptop's internal mic in Chrome with echo cancellation,
  noise suppression and AGC off (PipeWire source volume 23%, about -38 dB; at 50% the room alone
  reached full scale), stored lossless (FLAC 16 kHz mono).
- Long take format, measured 2026-11-02 (Sabich v2.4, revision d0a6f111c670, 5-minute excerpt
  10:00-15:00, word-level difference from the transcript of the original 48 kHz Opus): MP3 24 kbps
  13.0%, 32 kbps 6.3%, 48 kbps 7.3%. Any MP3 re-encode moves the transcript a little; 32 kbps was
  the smallest without the extra 24 kbps loss. Not tried: shipping the original Opus.
- Sabich v2.4 on the short takes (normalised WER against the script, 2026-11-02, this laptop):
  codeswitch 3.2% (Hapoalim, tlush, nekudot zikui, Hashana spelling), tech 9.9% (mostly numbers
  as digits; real misses PostgreSQL, dead letter queue), mixed 1.3% (heshbonit, tachles). A
  check, not a benchmark result.

## Testing

- `.venv/bin/python -m pytest tests`: offline tests of the update logic, the hotkey state
  machine and config upgrade, chord parsing, the overlay (off-screen), and drift from
  `shared/models.json`.
- UI: render the tabs off-screen with `QT_QPA_PLATFORM=offscreen` and `window.grab()`.
  Drive the Transcribe tab with `win.transcribe.transcribe_file(path)`.
- To smoke-test without touching real settings or colliding with another dictation tool,
  run with `XDG_CONFIG_HOME=<tmp>` and a config of
  `{"hotkey": "KEY_F20", "insert": "clipboard"}`. Inject F20 through a throwaway
  `evdev.UInput`. Wait ≥4 s after creating the device: the listener rescans every 3 s.
- When killing a test instance, don't `pkill -f hebrish`: the pattern also
  matches the shell running the command.

## Display name: Hebrish (0.1.2, 2026-10-19)

0.1.2 changed only the user-facing name (`config.APP_NAME`, `Name=` in the .desktop file) and
deliberately kept every identifier `parlance` (package, command, `APP_ID`, dirs, icon, autostart
key) so existing installs carried over. **Reversed 2026-10-19, for 0.2.0** (next section).

## Hebrish and Parlance (0.2.0, 2026-10-19)

Decision, 2026-10-19: every internal `parlance` identifier is now `hebrish`, for clarity, done
while installs were near zero (0.1.2 shipped the same day). Parlance was then re-created as a
separate, live app (`danielrosehill/Parlance-Dictation`, local `../../Parlance-Dictation`)
that keeps every `parlance` identifier; Parlance 0.2.0 upgrades the 0.1.x `parlance` package in
place. Daniel wants both installed at once, so the rename is a split, not a replacement:

- Identifiers: package and commands `hebrish` / `hebrish-model`, Python package `hebrish`,
  `APP_ID = "app.hebrish.Dictation"`, dirs `~/.config/hebrish`, `~/.local/share/hebrish`
  (`%APPDATA%\Hebrish`, `%LOCALAPPDATA%\Hebrish`, log `hebrish.log`), single-instance socket
  `hebrish-<user>`, uinput device `hebrish-keyboard`, icon and .desktop `hebrish`, udev rule
  `70-hebrish-uinput.rules`, Linux autostart `hebrish.desktop`, Windows Run value `Hebrish`,
  exe `Hebrish.exe`, `HEBRISH_SELFTEST_OUT` in CI.
- The .deb has **no** Conflicts/Replaces/Breaks/Provides for `parlance`. Checked 2026-10-19
  against Parlance-Dictation's `build-deb.sh` (V): it installs `/usr/bin/parlance{,-model}`,
  `/usr/lib/parlance/`, `parlance.desktop`, `parlance.svg`, `70-parlance-uinput.rules` and
  `/usr/share/doc/parlance`; every Hebrish path is named `hebrish`, so none collide. The two udev
  rules are identical and harmless together.
- **First-start import, `config.import_parlance()`** (called first in both `main()`s, before
  the Windows log creates `DATA_DIR`): config.json is copied if Hebrish has none, minus
  `hotkey` and unknown keys; `state.json` and `history.json` are copied and `models/` is
  `copytree`d with `os.link` (falling back to `copy2` per file when linking fails: cross-device,
  or no hardlink support) if Hebrish has no `state.json` and no `models/` yet. Those file
  checks, not "dir absent", because `install.sh` creates `DATA_DIR/venv` first. Parlance's
  dirs are only read, never moved or deleted. `*.part` files and the venv are not copied.
  Sharing inodes is safe because both apps download to `<file>.part` then rename, and prune by
  unlinking a version folder; neither writes into a finished model file. Tests:
  `tests/test_migration.py`. Review for removal at 0.3.0.
- `migrate_legacy()` (voice-to-hebrish / codeswitch-dictation) runs after the import and does
  nothing once a Parlance config was imported.
- Autostart: Hebrish manages only `hebrish.desktop` / the `Hebrish` value. Parlance's entries
  belong to Parlance and are not touched, so a 0.1.x user who had autostart on keeps it for
  Parlance and turns it on in Hebrish separately.
- Hotkey: default F14 (Parlance keeps F13; evdev reads without grabbing, so a shared key starts
  both), and the imported config drops `hotkey`.
- `tests/conftest.py` points `XDG_*`, `APPDATA`, `LOCALAPPDATA` at a temp dir before any test
  module imports `hebrish.config`, and asserts the paths landed there. Before it, the first
  module to import `config` fixed the paths; on 2026-10-19 a run that imported it before
  `test_model_store` set the env wrote into the real `~/.config/hebrish` and the legacy test's
  cleanup deleted the real `~/.config/voice-to-hebrish` and `~/.local/share/voice-to-hebrish`.

## Dictate tab, sounds, voice detection, model folder (0.5.0, 2026-10-21)

Daniel asked (2026-10-21, after using 0.4.0 on Ubuntu) for: insert as you go on by default at
~10 s; the tagline to say who it is for; a Models tab with a download button and an icon per
model, without having to switch model first; spoken status prompts instead of the pips, which
sometimes sounded odd; history off by default; a user-chosen model folder, with the default
shown; recording on the main screen into a text box and only file upload on the second tab; a
voice-detection toggle; the mic in use, with a switcher; a level pane showing clipping and the
good zone; and a byline with a link to danielrosehill.com near the top of About. UI ideas came
from his Voice Notepad app (`AI-Transcription-Notepad`: `tts_announcer.py`, `mic_test_widget.py`).

- **Config upgrade:** `beeps` (bool) became `feedback` (`beeps` | `voice` | `off`). A stored
  config without `feedback` predates 0.5.0, so `config.upgrade()` maps `beeps` to it and sets
  `live_insert_s` 10 (when it was 0) and `keep_history` false, once. That is deliberate: the new
  defaults reach existing installs too (Daniel's request). Tests: `test_upgrade_to_0_5_0_defaults`.
- **Tabs:** Dictate / File / History (only while `keep_history`) / Models / Settings / About;
  `MainWindow.pages` maps names to widgets (`present_tab("model")` etc.). The Dictate tab's text
  box gets every decoded piece through `Signals.piece` (since 1.000 only with `out_window` on:
  see "Outputs as switches"). The File tab (`ui/transcribe.py`) lost its own
  3-hour recorder (`long_recorder`); the take cap (`audio.DICTATION_MAX_S`) went from 15 to 60
  minutes, and `_live_tick` stops a take at the cap (before, the recorder silently stopped
  appending at 15 minutes).
- **Sounds:** `Controller.cue(event)`. Beeps mode cues only `recording` (880 Hz) and
  `transcribing` (620 Hz). Voice mode plays `data/voice/<event>.wav` (from 0.7.0 `data/voice/<voice>/<event>.wav`, see "Character voices") for every event in
  `audio.VOICE_PROMPTS`, never on success (the text is visible), except `copied` when the output
  is the clipboard. The WAVs are committed, generated by `scripts/make_voice.py` (edge-tts,
  en-GB-RyanNeural, Voice Notepad's voice; needs network once, never at run time). They are in
  `pyproject` package-data; `--selftest` fails if any is missing, so the Windows freeze
  (`--collect-data hebrish`) is checked in CI. (I) Why the 0.4.0 pips sounded odd: not measured.
  The new `audio.beep` adds 25 ms of leading silence (fresh PipeWire/Pulse streams often swallow
  or click the first milliseconds), raised-cosine 12 ms / 45 ms edges instead of 10 ms linear
  fades, 110 ms instead of 70, and a quiet octave.
- **Voice detection** (`vad`, default on; `engine.has_speech`, `engine.shorten_silences`):
  energy-based, no model download. Speech frames: RMS above -46 dBFS and above floor + a third
  of (95th percentile - floor). Under 0.25 s of speech frames, or a 95th percentile under -40
  dBFS: not decoded, `_done` gets `NO_SPEECH` (cue `no_speech`, status line). Silences over
  1.5 s are cut to 0.8 s, above `PAUSE_TARGET_S` and `LIVE_PAUSE_S`, so pause cuts don't change.
  Applied per decode job, so per live piece too, and to File-tab transcripts. Verified
  2026-10-21 (V) off-screen through the real `Controller`: 2 s of hiss → `NO_SPEECH`; two voice
  prompts with 6 s of hiss between → both phrases decoded. (I) Not yet tried with a live mic.
- **Level meter** (`ui/meter.py`): `Recorder` now keeps `rms`, `peak` and `clipped_at` per
  block. Zones in dBFS of block RMS: below -40 too quiet, -40 to -12 good (Voice Notepad's
  guidance, -30 to -12 for speech, widened at the bottom for quiet laptop mics), -12 to -3 loud,
  above red. Clip lamp: a block peak ≥0.98, held 1.5 s. *Test mic* opens `Controller.monitor`
  (a `Recorder(max_s=0)` that keeps no audio), closed before any take starts.
- **Mic in use:** for "System default", `audio.default_input_name()` asks `pactl` on Linux
  (PortAudio on PipeWire sees only a device called "default"); on Windows it is PortAudio's
  default input name.
- **Models tab:** one row per available catalogue model (`_model_row`), rebuilt only when the
  catalogue's ids change. Download → `Controller.download_model(mid)` (fetch the manifest off
  the GUI thread, then the usual `download`); `downloading_id` says which row shows progress.
  Use → `use_model` (only for a downloaded model). The row in use has no buttons, so it is
  tinted and outlined in brand green with a "✓ In use" chip (2026-10-21: as a plain row it read
  as greyed out next to rows with buttons); the recommended model's "Use this one" button (was "Switch to …"
  until 2026-10-29) is `primary`, and the card's intro line names the catalogue's `recommended` model. Icons: `data/icons/model-<id>.svg`;
  Jachnun's and Sabich's are copies of `Hebrish-Mgmt/brand/logo/{jachnun,sabich}.svg`, stock's
  is a plain hand-drawn wave (not a brand mark).
- **Model folder** (`models_dir`, "" = `config.MODELS_DIR`): `model_store.ROOT` replaces the
  `MODELS_DIR` constant in every path; the app calls `model_store.set_root(config.models_root(cfg))`
  at start, and `hebrish-model` does too. Changing it asks whether to move the downloaded
  models (`shutil.move` per model folder, off the GUI thread, engine unloaded meanwhile);
  "No" leaves them and the app looks only in the new folder. `state.json` keeps version folder
  names, not paths, so it stays valid after a move. The Parlance import and legacy migration
  still write to the default folder (they run on first start, before anyone could choose one).

### 0.5.0 additions (Daniel, 2026-10-21, same day)

- **Esc discards** a recording take (`escape_discards`, default on) and a **double tap of the
  toggle key is Retake** (`double_tap_retake`, `double_tap_ms` 300). Both in `HotkeyMachine.key`.
  Key sources never grab keys, so Esc also reaches the focused app (said in Settings). A tap that
  would stop a take now arms a `threading.Timer` for `double_tap_ms`; a second press of the toggle
  key before it fires cancels it and fires `action("retake")`, else the timer stops the take.
  Cost: stopping by tap is 0.3 s later (the mic keeps recording meanwhile, so nothing is lost).
  Hold-to-talk release and the PTT key are unchanged. The double tap needs the action callback,
  so a machine without one (the old tests' `Rig`) stops at once as before.
  Tests: `test_double_tap_while_recording_is_retake`, `test_single_tap_stops_after_the_double_tap_window`,
  `test_escape_discards_only_while_recording`.
- **Distinct sounds:** beeps mode plays a falling two-note "doo-doo" (660 then 440 Hz) for
  discard and a rising pair (523, 880) for retake; voice mode says "Discarded" and "Starting
  again" (`retake.wav`). `Controller.start(cue=)` lets retake replace the start cue.
- **Diagnostics tab** (`ui/diagnostics.py`): `Engine.stats` gets one record per decoded piece
  (`audio_s`, which includes the stretched inner pauses but not the tail pad; `decode_s` =
  `create_stream` + `accept_waveform` + `decode_stream`; `tokens` = `len(result.tokens)`);
  `Controller.latencies` has stop → final text. Averages over the last 10/20/50/all are totals over
  totals. Run benchmark decodes the voice prompts joined with 0.5 s gaps three times: the edge-tts set (10.6 s) up to 0.6.3, Herman's set from 0.7.0 (about 6.2 s of speech plus gaps), so timings from before and after 0.7.0 are not comparable.
  Copy as JSON gives summary, system and records. Nothing is saved to disk.

Measured 2026-10-21 (V), Run benchmark off-screen on daniellaptop (AMD Ryzen 7 5700U, 16
logical CPUs, auto = 8 threads), Jachnun v1.0 int8, sherpa-onnx 1.13.8 CPU: 0.74-0.95 s per
10.6 s piece, 12.9× real time, 61 tokens/s, model load 5.35 s, app memory 1361 MB.

**GPU (checked 2026-10-21):** the sherpa-onnx wheel the app uses ships a CPU-only
`libonnxruntime.so`; its binary names providers cpu, cuda, coreml, directml, openvino, tensorrt,
xnnpack, qnn and rknn, and prints "Please compile with -DSHERPA_ONNX_ENABLE_GPU=ON" for GPU
ones. There is no ROCm or MIGraphX provider in sherpa-onnx, so AMD GPUs on Linux are not a
`provider=` switch away: it would take a custom onnxruntime build plus a sherpa-onnx patch.
On Windows, DirectML (any DX12 GPU, AMD included) is a provider sherpa-onnx knows, but needs a
DirectML build of sherpa-onnx in the freeze. GPUs also want fp16/fp32 graphs, not these int8
ones (`Hebrish/Jachnun-ONNX` has fp32). (I) At 13× real time on a mid laptop CPU, a GPU would
save well under a second per take; it matters more on old 2-4 core laptops, which are not
measured yet (the Diagnostics tab is how to find out).

## One model version on disk (0.5.1, 2026-10-21)

Daniel: "I don't think we'll want to hold previous old versions of the model … when there's a
new version … we get that and we delete the older ones in the user storage." So:

- `model_store.download(keep_old=False)` is the default and the app always passes False: the
  previous versions of that model go once the new one's `manifest.json` is written (same
  `prune_except` as before, so other models are never touched).
- `model_store.prune_all()` runs once per start (`Controller.__init__`, after `load_model`) and
  keeps only each model's active version, clearing what 0.5.0 and earlier kept (daniellaptop had
  four Jachnun folders: v1.0, v5 and two v4 on 2026-10-21).
- `auto_update` is on by default. `config.upgrade()` treats a stored `keep_old_versions` as a
  pre-0.5.1 config: drops it and sets `auto_update` true once. The setting stays in Settings →
  Model updates; off means a notification and an Update button on the Models tab.
- Removed: the "Installed versions" card (Use / Delete per version) and the "Keep previous
  versions" checkbox. Rolling back to an older model version is no longer possible from the app;
  older versions stay on the CDN (`models/<model>/<version>/`) and on Hugging Face.
- Tests: `test_one_version_per_model_by_default`, `test_upgrade_drops_keep_old_versions_and_turns_on_auto_update`.


## Two-level model picker and Help me choose (0.6.0, 2026-10-21)

Daniel (2026-10-21): "you choose Sabich, and under Sabich we show the versions available …
with a short recommendation for each … apps show it as a speed–accuracy gradient … add some way
for users to make sense and use the right one."

- `model_store.lines()` / `variants()` give every line and variant; `models()` only the ones this
  build can run (`SUPPORTED_ENGINES = {"sherpa_offline_transducer"}`, `PLATFORM` linux or
  windows). Every download, select, update and folder path still goes through `models()` /
  `get_model()`, so a Qwen3-ASR or asr4all variant can never be selected or fetched (test
  `test_unsupported_engines_are_listed_but_not_models`).
- The Models tab is built from `model_store.listed_lines()`, not `lines()` (2026-11-12, D-2026-11-12-01). A variant whose
  `offered_on` does not include this platform is left out unless it is installed or is the saved pick. On the desktop
  that hides Sabich-Qwen3-ASR, Canary-Qwen, Parakeet-110M and asr4all. `models()` is unchanged, so a hidden variant that
  is installed still runs and updates (test `test_models_tab_lists_only_models_offered_on_the_desktop`).
- Models tab (1.010; `ui/window.py` `_family_page`, `_model_row`, `_other_versions`): one tab per line
  (`family_tabs`, tab data = line id; opens on the line in use, keeps the shown tab across
  rebuilds). Each tab: the line summary and its card link, then one row per version this app runs:
  name, Recommended / In use chips, the recommendation sentence, speed and accuracy as five-dot
  meters, state, buttons (Download / Use this one / Delete). Size, hardware, base model, terms,
  card link and the technical text are under a collapsed **Details** link (with "Speed and
  accuracy are estimates"). Versions the app can't run fold behind one "N more versions, not in
  this app yet" link (name, recommendation, Runs on, card). Unreleased, 2026-10-29: Daniel found
  the single list of every line and variant (0.6.0 to 1.009) "a bit too heavy" for regular users.
  Tabs are rebuilt when the catalogue's (id, available, supported) list changes.
- Models page sub-tabs (`model_subtabs`, Daniel 2026-10-29, same day, before release): **Models**
  (the family tabs above, then Updates and the storage folder) and **Utilities**
  (`_utilities_page`, `UTILITIES`, `_utility_row`): optional small models in cards by heading,
  **Audio components** (Silero VAD, bundled, "Use it for voice detection") and
  **Post-processing** (the paragraph model, Download / Delete; the clean-up model, B-40, with
  *Clean up Transcription Mode transcripts*). First built as an "Add-ons" tab
  after the family tabs; Daniel: utilities is a better name than accessory models, and as a last
  family tab they were "buried to the right of the model list". Code names (`addon_rows`,
  `download_addon`, `sig.addon`) were kept.
- `current_id()` without a pick: the first downloaded supported model, recommended first, else
  `recommended`. Before 0.6.0 it was schema 1's `default` (`stock`); a user who never picked keeps
  the stock download they have.
- **Help me choose** (`ui/choose.py`, logic in `model_store.recommend`, `vram_bucket`,
  `detect_gpu`): device (this computer, a phone, a wearable), GPU vendor and VRAM, priority, and
  "words while I'm talking". The answer is the catalogue's `chooser.rules`, the same list as
  hebrish.app/models/choose (`../shared/update-protocol.md`, "Catalogue v2"). 0.6.0 ranked by
  weighted tiers instead, which disagreed with the site (no GPU + speed gave the 110M, the site
  Sabich); 0.6.1 uses the rules. When the pick can't run here it is still named with its `how`
  ("Use via llama.cpp: see the model card." for `qwen3_asr`, else `runs_on`), then the best
  variant this app can run, with a Download / Switch button. Intel graphics count as `none`.
- `detect_gpu()`: `nvidia-smi --query-gpu=memory.total` (3 s timeout), else
  `/sys/class/drm/card*/device/{vendor,mem_info_vram_total}` (amdgpu; vendor ids 0x1002 AMD,
  0x10de NVIDIA, 0x8086 Intel). (V, 2026-10-21, daniellaptop) an AMD APU reports its 1 GB
  carve-out there, so it is shown as "AMD, 1 GB" and Qwen is not suggested; correct by hand.
  `rocm-smi` was not used: it is often not installed, and sysfs gives the same number. Windows:
  NVIDIA only (no sysfs); others are entered by hand.
- Rendered off-screen and checked (V, 2026-10-21): the Models tab and the dialog, including
  "AMD, 16 GB, accuracy" → Sabich-Qwen3-ASR-1.7B + "In this app, the best fit is Sabich".
  Not tried on Windows.
- `Engine.load(..., feature_dim)` takes the variant's `feature_dim` (0.6.1; 128 was hard-coded
  before). Sabich-Parakeet-110M (80 mels) checked end to end on 2026-10-21 (V): fetched from its
  CDN manifest, downloaded and verified, loaded, transcribed correctly. Its install folder name
  has spaces (`Sabich-Parakeet-110M v1.0-9bc182a9e1b3`, from the manifest's `version`); harmless.

## Plain model descriptions and What's new (unreleased, 2026-10-25)

**Plain model descriptions (unreleased, 2026-10-25).** Daniel: the Models page should be "as
friendly as possible for regular people", e.g. "base model Parakeet 0.6B v2 by NVIDIA", not
`Qwen/Qwen3-ASR-1.7B` with BF16/PyTorch/GGUF detail. Each catalogue variant now has `base_label`
("Parakeet 0.6B v2 by NVIDIA", "Nemotron Speech Streaming 0.6B by NVIDIA", "Qwen3-ASR 1.7B by
Alibaba", "Canary-Qwen 2.5B by NVIDIA", "Parakeet 110M by NVIDIA", "asr4all M/S by FUTO"), shown as
"Base model: …" under the name. `hardware`, `recommendation` and `runs_on` were rewritten in plain
words ("graphics card", "memory", "other speech software … See the model page"). The engineering
text that was there moved to a new `technical` field, shown with `base_model` (repo id) and `repo`
only under a collapsed **Technical details** link on each card. `base_model`, `repo`, `engine` and
the rest are unchanged, so downloads are unaffected. `tests/test_shared.py`
(`test_what_users_see_is_plain_language`) fails if a repo id, format or runtime name gets back into
a displayed field. The published catalogue is re-fetched by installed apps, so older builds show the
plainer `hardware`/`runs_on` text as soon as `main` has it; only builds with this change show
`base_label` and Technical details.

**What's new, baked at build time (unreleased, 2026-10-25).** Daniel: "integrate the update feed,
the changelog, into the app itself … bake in the short updates according to the build time."
`scripts/bake_updates.py` reads hebrish.app's changelog (`changelog.html` in the website checkout
next to this repo, else `https://hebrish.app/changelog`), keeps the entries dated on or before the
build date, newest first, the last 20, each as date, tag, title and the first one or two sentences
of its first bullet (at most 280 characters), and writes `shared/updates.json` plus its
byte-identical copy `desktop/hebrish/data/updates.json`. Source choice: the changelog is the only
feed with short dated entries for app releases; the site's `data/releases.json` has just the two
numbered model releases and `data/updates/` is the voice-note podcast. It is plain HTML, so the
script depends on its markup (`<article class="log">`, `<time datetime>`, `<span class="tag">`,
`<h3>`, first `<li>`); `test_bake_reads_the_changelog_markup` pins that, and the script exits with
an error if it finds no entries. `scripts/release-tag.sh` runs it before every tag and commits both
copies with the version bump (`SKIP_UPDATES_BAKE=1` to skip, e.g. offline). Write the release's own
changelog entry on the site before tagging, or the build lists only the entries before it
(release-tag.sh prints a note when the newest entry doesn't name the version).

Desktop: `Model.base_label` and `.technical` (`model_store.py`); `_model_row` shows "Base model:
…" and `MainWindow._technical` adds the Technical details link; Help me choose shows `base_label`
too. What's new is the first card on the About tab (`about.AboutPage._whats_new`): five entries,
"Show all (N)" for the rest, and a link to the full changelog. `data/updates.json` is in the
package data (`pyproject.toml`), so the .deb and the Windows zip (`--collect-data hebrish`) carry
it. Checked: desktop tests pass, and the Models rows and About tab were rendered offscreen with the
bundled catalogue (V). Note that a cached catalogue (`catalogue-v2.json` in the data dir) wins over
the bundled one, so a local run shows the new fields only once `main` has them or the cache is
cleared.

**Updates page (unreleased, 2026-10-31).** Daniel asked for an Updates panel on desktop (Android
has its Updates screen). What's new moved off About into its own page, `hebrish/ui/updates.py`
`UpdatesPage`, opened from the header's **Updates** button (icon `data/icons/line-bell.svg`, same
24 px stroke style) next to Diagnostics and About, and hidden from the tab bar like them. It shows
every entry in `data/updates.json`, sorted newest first by `date`, as date · tag, title and
summary (`about.updates_html`), then the full changelog link, in a scroll area. Extra keys such as
a future `platforms` list are ignored. About keeps one line: "What's new: see Updates" (switches
to the page) and the full changelog link. `UPDATES_SHOWN` and the "Show all" toggle are gone.
Tests: `tests/test_updates_page.py`.

**One list per platform (2026-10-31).** Daniel: "the updates should only be related to Android on
Android ... categorized according to what platform they're relevant to, that way we can build them
accordingly". Every entry on hebrish.app's changelog now carries `data-platforms` (`android`,
`desktop`, `models`, `site`; site README, `changelog.html` row; the page filters on it). A model
update the apps offer through their model update (Sabich releases) is filed under `android` and
`desktop` too, so Sabich v2.3 shows in both apps; other model news (TTS, variants not in the apps)
is `models` only and shows in neither. `bake_updates.py` now writes `shared/updates-android.json`
(`android` entries; copied into the APK as `assets/updates.json`, renamed by the gradle
`copyCatalogue` task) and `desktop/hebrish/data/updates.json` (`desktop` and `site` entries:
major site changes are shown on desktop), each with `"platform"` and per-entry `platforms`.
`shared/updates.json` is retired. An entry without the attribute falls back to its tag
(`platforms_from_tag`). Tests: `test_updates_are_well_formed[android|desktop]`,
`test_bake_keeps_each_apps_own_entries`.

## Model bundles and Update all (1.016, B-79, 2026-10-31)

Daniel, 2026-10-31 (R-2026-10-31-6): downloading models one row at a time was too fiddly, and
Check for updates only looked at the model in use.

- **Bundles (`hebrish/bundles.py`).** The catalogue's `bundles` block (shared/catalogue.json):
  `id`, `name`, `summary`, `models` (speech-model ids), `addons` (GGUF add-on ids and
  `paragraph-breaks`), one `default: true`. Shipped sets: *Everything* (default), *Voice Typing*
  (Sabich, Shakshuka), *Transcription* (Sabich, S1-mini, title model, paragraph model). Items this
  OS can't run are skipped. Edit the sets in the catalogue, not in code; the published catalogue
  reaches installed apps at their next update check.
- **Models tab → Bundles card** (top of the Models sub-tab): each set lists what is still missing
  and its approximate size (catalogue `download_mb`; the shared llama.cpp runtime and the paragraph
  model's few MB aren't counted); a complete set shows "✓ All downloaded" and no button.
- **Download a bundle** (`Controller.download_bundle`): the add-ons start at once (each on its own
  thread, as their own Download buttons do); speech models go through `model_queue` one at a time
  (`_next_queued` runs after every `_downloaded`/`_fetched`). Cancel download clears the queue.
- **Check for updates** (the button) now runs `check_all_updates`: `bundles.check()` looks at every
  downloaded speech model (`fetch_latest` + `needs_update`), every clean-up/title model with an older
  version folder on disk but not the catalogue's, and the paragraph model's CDN version. One failed
  lookup is reported and the rest still run. With more than one update, *Update all (N)* replaces
  the single Update button. The periodic background check still covers only the model in use.
- Checked 2026-10-31 off-screen against the maintainer's model folder: bundle rows and check-all
  ("Everything is up to date") rendered and behaved as above (V); a click-through download of a
  whole bundle was not run.

## Transforms (B-82, unreleased, 2026-11-02)

*Transform…* on the Transcription tab rewrites the transcript with a prompt from the text
transformation library. Code: `hebrish/transforms.py` (data and run, no Qt), `hebrish/ui/transform.py`
(dialog), the button in `ui/transcribe.py`, the model row in `ui/window.py` (Models → Utilities).
Decision D-2026-11-02-01.

- **Library.** `shared/text-transformation-prompts.json` (schema 2) is generated by
  `scripts/import_transformation_prompts.py` from Daniel's HF dataset
  `danielrosehill/Text-Transformation-Prompts-300525` (pinned revision; CC BY-ND 4.0, so prompt
  text stays verbatim) plus `scripts/transformation-tags.json` (type, style, language, featured,
  display label; edit tags there, then rerun the script). The script writes the shared file and
  the desktop copy `hebrish/data/text-transformation-prompts.json`; `tests/test_shared.py` checks
  they match. Android copies the shared file into its assets (`copyCatalogue`), unused until B-82a.
- **Tables in history.db.** Prefix rule: `builtin_*` is data shipped with the app, `user_*` the
  user's (dictations and meta predate the rule and keep their names). `builtin_transform_prompts`
  is rewritten by `transforms.sync()` from `History.__init__` whenever the bundled file's hash
  differs from meta `builtin_transform_prompts` (or the table is empty). `user_transform_prompts`
  holds edited copies keyed by the built-in id, with `based_on` (the shipped text when copied):
  view `transform_prompts` shows the copy over the built-in and flags `stale` when the shipped text
  changed since. Saving the original text back deletes the copy. Backups (`backup._snapshot`) drop
  `builtin_*` tables, the view and the meta marker, so a restored file reloads the library and
  keeps the edits.
- **Model.** Catalogue add-on `transform-qwen3-4b`, kind `text_transform` (Qwen3-4B-Instruct-2507,
  Unsloth Q4_K_M, 2.5 GB, experimental, desktop only), downloaded like the clean-up models.
  `ctx: 8192` in the entry sets llama-server's context (`cleanup.Server(ctx=)`); servers now start
  with `--jinja`. `Server.chat()` posts to `/v1/chat/completions`: the prompt plus
  `transforms.OUTPUT_SUFFIX` ("Output only the transformed text …") as system, the transcript as
  user, temperature 0.2, `enable_thinking: false`. One request per transcript (an email can't be
  written in chunks): over `MAX_INPUT_TOKENS` (3,000) it refuses. A cut-off or empty reply is an
  error; data prompts lose an outer Markdown fence.
- **Output.** Shown in the dialog with Copy and *Save as a version*: `transcripts.add_version(kind
  "transformed", suffix ".<prompt-id>")`, front matter `transform_prompt`, `transform_prompt_id`,
  `transform_model`, `transform_prompt_edited`. Saving saves the transcript first (on the GUI
  thread, so a title costs a second or two). The box is never changed.
- **Why not S1-mini:** given a library prompt it ignores it and cleans the text (all 12 test runs).
- **Verified:** unit tests (`tests/test_transforms.py`, Utilities row in `test_cleanup.py`), the
  dialog driven offscreen (filters, search, edit, reset). **Not yet:** a real transform in the
  running app with the downloaded model.

## Seam join (B-86, unreleased, 2026-11-02)

R-2026-11-02-4. Daniel, 2026-11-02: commas "left in the middle of a couple of spaces", run-ons and
capitals mid-sentence in his dictation.

- **Evidence (V):** his history, app 1.016-1.017, Sabich v2.3/v2.4/Rolling, `live_insert_s` 6,
  454 takes, about 25k words, counted by the private `dictation-boundary-audit` skill's
  `boundary_audit.py`. Per 1k words, segmented takes vs one-piece takes: a mark after a space
  (" , and") 5.5 vs 0.9; doubled marks (", ,", "? ,") 0.6 vs 0; a sentence mark then a lowercase
  word ("inference? code") 2.1 vs 0; capitalised function word mid-sentence 3.1 vs 0; sentences of
  40+ words 7.3 vs 0. Defects that only appear where there are seams are the app's, not the model's.
- **Causes (V, in code):** (1) `seam_split` rightly leaves the model's mark at the seam with the
  words heard after the cut, so the piece starts ", and the receipt"; but the previous piece had
  already been pasted with its trailing space, giving "form , and", and when that piece ended in
  its own guess at a mark, "contact, , we". (2) `hold_stop` held only "."; a "?" or "!" the piece
  guessed without hearing what followed was pasted at once and stayed when the next piece, decoded
  with context, heard the sentence go on.
- **Change:** the worker now holds back the space after a non-final piece (`gap`) as well as its
  sentence mark (`held`, now the mark itself: `engine.held_mark` holds ".", "?" and "!"), and
  `engine.seam_join(text, prev, held, stop)` decides the join: a leading mark goes straight after
  the previous word (a comma beats a held stop: the model heard the clause go on), is dropped when
  the previous word already has one, and a leading ".?!" capitalises what follows; otherwise the
  held mark follows `after_held_stop` (now with the mark; with no context a held "?"/"!" is kept,
  a "." follows the `CONTINUES` rule as before). The trailing space of the final piece is unchanged
  (`trailing_space`); a stopped take whose last piece is empty pastes the pending space. Press
  Enter after silence drops the pending space (nothing trails before the Enter).
- **Verified:** unit tests (`test_live.py` seam cases, `test_seam_join_cases`; the 0.7.6 context
  test now expects the held "?"). **Not verified:** `seam_bench.py` with the change (it does not
  count space-before-mark or doubled marks yet), and real dictation: recheck with
  `dictation-boundary-audit` (`stats --min-app 1.018`) after a day of use and record the rates here.
  Android still has the old join (B-86a).

## The send key stops recording (B-85, unreleased, 2026-11-02)

R-2026-11-02-3. Daniel: in Claude Code, text comes back, he presses Enter and forgets the Stop
shortcut, so recording is left on. `enter_stops` (off by default; in settings under "Send pressed
early").

- `Controller._send_pressed` (key thread): if recording, not paused, output to the cursor, and
  text of this take was pasted since the last Enter (`_typed`), it marks the take diverted (when
  `enter_guard` isn't off, so words decoded after the Enter go to Late words, not the next
  message), sets `_stopped_by_send` and emits `sig.stop`. `stop()` skips the Enter hold for that
  take: the Enter has already gone through. `start()` clears the flag.
- Only the user's keys count: our uinput paster (Press Enter after silence, Stop and send) is in
  `IGNORED_DEVICES`, so the app's own Enter never stops a take.
- **Verified:** `test_live.py` (stops, off by default, no stop before any text). **Not verified:**
  live on a desktop (agents don't run live key tests on Daniel's desktop).

## Maintainer mode (B-84, unreleased, 2026-11-02)

R-2026-11-02-2. Opt-in (`maintainer_mode`, Settings under the History switch). History stays text
only (D-2026-10-22-20); this is a separate, capped folder for measuring seam and punctuation
rules on real dictation, since History has no audio and no seam positions.

- **Files:** `DATA_DIR/maintainer/<YYYY-MM-DD>/<history row id, 7 digits>.flac` (16-bit, through
  soundfile; `.wav` when it's missing) and `.json`, schema 1 (fields: `hebrish/maintainer.py`
  docstring). Written for Voice Typing takes only, after the History row exists.
- **Flow:** the decode worker keeps `_maint[take]` (pieces and pastes, `_out` records every paste
  with `late`); at the take's end `_maint_end` files it under `id(samples)`, the array `_done`
  receives with the text, so no queue has to stay in step with the signal; `_maint_save` writes
  after `remember()` returns the row id, then `prune()`.
- **Size:** about 1 MB of FLAC per minute of dictation; a heavy day (two hours) about 120 MB,
  logs under 1 MB. Caps: `maintainer_keep_days` 14, `maintainer_max_gb` 3.
  Deleting all History empties the folder; deleting one row doesn't (its files age out).
- **Cost:** encoding a take takes milliseconds on the GUI thread after the paste; nothing in the
  decode path.
- **Verified:** `tests/test_maintainer.py` (FLAC round trip, prune by age then size, clear),
  `test_live.py` maintainer cases, off-screen settings render. **Not verified:** a live take.

### Maintainer tab (1.044, 2026-11-23; the 1.043 tag failed CI on this test, CI has no soundfile, so no release came from it)

Daniel, 2026-11-23: "a maintainer page that shows current storage used in gigabytes. You can change
the capacity and we can start recording." Reason: today's Bamba Bench scored Sabich-Rolling well
(full-precision `.nemo` on GPU, short read clips) while his real dictation (int8 on CPU, long
spontaneous takes) felt poor, so real takes are being collected again to annotate and replay.

- Settings window, tab **Maintainer** (`hebrish/ui/maintainer_page.py`, `MaintainerPage`): the
  `maintainer_mode` switch (moved off the Settings tab, which now points here), storage used now
  (`maintainer.usage()`: bytes, takes, seconds of audio, first and last day, measured from the
  folder, refreshed every 5 s while shown), a bar against the capacity, and spin boxes for
  `maintainer_max_gb` (0.5 to 500) and `maintainer_keep_days` (1 to 3650). Changing either runs
  `prune()` at once, so lowering the capacity deletes the oldest takes immediately.
- **Verified:** `tests/test_maintainer.py::test_usage_counts_bytes_takes_and_seconds`; the page
  rendered off-screen against a temp folder. **Not verified:** a live take from the installed build.

### Renamed Ticked, and a tab on the main window (1.045, 2026-11-23)

Daniel, 2026-11-23: "give maintainer mode a new name, like just call it ticked, and let's show it
on the main page of the app as well. Just on desktop versions, just on Ubuntu for now."

- The UI says **Ticked** everywhere it said Maintainer mode / Maintainer: the Settings tab, the
  page's card title, its status lines, and the pointer on the Settings tab. The code
  (`maintainer.py`, `MaintainerPage`), config keys (`maintainer_mode`, `maintainer_max_gb`,
  `maintainer_keep_days`) and the folder `DATA_DIR/maintainer/` keep the old name, so existing
  settings and kept takes carry over.
- On Linux (`sys.platform.startswith("linux")`) `MAIN_TABS` in `ui/window.py` gains
  `("ticked", "Ticked")` after History: a second `MaintainerPage` instance
  (`pages["ticked"]`). Both copies read `cfg` and refresh on show, so a switch flipped in one is
  shown in the other. Windows keeps it in Settings only.
- **Verified:** off-screen render of the page as a main-window tab, and two instances agreeing
  after one is toggled; desktop tests pass except `test_cleanup.py::test_utilities_rows_and_choice`,
  which fails the same way without this change. **Not verified:** the full MainWindow on the
  installed build.

## Stray words at the start (2026-11-05)

**What was broken:** live takes could open with a stock phrase nobody said ("I'm sorry.", "Hi."). `live_split` treated the quiet before speech as a pause, cut inside it, and sent a piece of pure silence to Parakeet, which turned it into words. The same could happen right after a cut, because the second half of that pause opens the next buffer. The model was not at fault.

**The fix:** `live_split` skips the quiet a buffer opens with, so it stays attached to the speech that follows. Both cut paths now need `has_speech` before the cut; up to 1.023 the interval path had no such check, and the long-pause path only had `a > 0`. Forced cuts are unchanged. Tests: `tests/test_live.py`.

This is one cause of stray words, and room noise passing voice detection is another; the Noise filter below covers that. The fix was started in an earlier session on 2026-11-05 and finished without its author, so this records the code and tests, not that session's measurements. It has not been measured on real takes.

### Again: breath and murmur (1.046, 2026-11-23)

**Symptom:** "My mother's mother", "My name is Mr. ...", "My mother's maiden." at the start, at pauses and at the end of takes (Daniel, Sabich v5.3 and v5.4). A 30 s silent take wrote nothing.

**Cause:** two opening pieces kept by maintainer mode (1.1 s and 2.7 s) held a breath or murmur and no words. `has_speech` passed them: Silero heard 0.68 s and 0.48 s of speech (limit 0.25 s), because each piece is scaled to `PEAK` by itself. The Noise filter does not fix it: at 100 the first reads 0.00 s and the second still 0.46 s. Whole-take decodes of both are clean, and v5.3, v5.4 and stock v2 all invent text for speech-free heads (the fine-tunes in sentences, stock in "Huh."/"Okay.").

**Fix:** `live_split` cuts at a pause only with `LIVE_CUT_SPEECH_S` (1.0 s) of speech before it, so a breath stays with the words after it and nothing is dropped. `faint()` in `transcribe_after` skips a piece after speech with under 1 s of speech frames and under 0.06 s within 18 dB of the take's speech level (the end-of-take case).

**Measured** (62 takes, replaying `live_cut` at a 6 s interval and 0.5 s steps): live pieces 134 to 112, pieces with under 1 s of speech 25 to 0, mean 4.5 to 5.2 s, longest 16.4 to 21.0 s. `faint()` on the app's recorded pieces skips 4, all of which had decoded to nothing. The two failed openings are no longer cut alone. **Not measured:** word errors, live latency, and the end-of-take case on a real recording (no audio of one was kept).

**Wrong turns:** a breath added in front of a sentence does not trigger it (54 takes, 0 hits); raising the Noise filter; a training fix.

### Again: a take with no speech, and the first piece (1.047, 2026-11-27)

**Symptom:** after 1.046 the opening hallucination was rarer (history audit, rate per 1,000 takes: Sabich v5.3 14.6 and v5.4 17.8 on 1.042; v5.5 6.5, v5.6 and v5.7 0, v5.8 7.0 on 1.046) but not gone. The 1.046 cases left: a 19.5 s take whose whole text was "My mother's mother", a 6-minute take of no speech that wrote it four times, and one at the start of a real take.

**Cause:** `faint()` compares a piece with the take's speech level so far, so it only ever applied *after* speech. A take's first piece, and every piece of a take with no speech in it, had nothing to be compared with (`ref` empty, or `ref` all room noise, whose 95th percentile is the noise itself). Silero still passed breath and room noise there, because each piece is scaled to `PEAK` by itself.

**Fix:** the app remembers the user's usual speech level per microphone (`LEVELS_PATH`, `levels.json` in the data folder: mic name to the running mean of `take_level` of pieces that gave text, `engine.usual_update`, weight `USUAL_ALPHA` 0.2; English takes only; written by the live worker at the end of a take). Until a take has given text, `transcribe_after` also skips a piece that `faint_level` finds faint against that usual level: under 1 s of speech frames and almost nothing within 18 dB of the usual level. With nothing remembered yet (a new install or a new mic) the rule is off, as before. `FAINT_LOUD_S` went from 0.06 to 0.08 s (3 to 4 frames): one known breath opening had exactly 3 loud frames.

**Measured** (the 62 maintainer takes of 2026-11-23, usual level = their median, -17.7 dBFS; Silero at Noise filter 60; replay scripts not kept, they read private audio):
- Pieces skipped: 4 with 1.046 (all had decoded to nothing anyway), 6 with 1.047. The 2 new ones are the two known breath openings ("My mother's mother", 1.1 s; "My mother's majority of the majority", 2.7 s). No piece that gave real text is skipped.
- Not caught: two openings decoded "Mm-hmm." and "My name is Rem", within 6-15 dB of the usual level with 0.6-0.8 s of speech frames. A real short opening ("Yes, that's a ripoff.", 0.9 s of speech, 0.2 s loud) sits in the same range, so no level rule separates them; left alone.
- Silent takes: the quiet stretches (20 dB+ under the take's speech level) of the same takes, 224 s, cut into eleven 20 s takes and run through `live_split`: 5 of 11 reached the decoder with 1.046, 2 with 1.047. Of the 2, one had 2.0 s of Silero "speech" with every frame 24 dB+ under the usual level (the per-piece `PEAK` scaling; not changed, see below).

**Not measured:** word errors (no ASR is run on the maintainer laptop), real silent takes (no audio of one was kept: maintainer mode was off), a mic swap or gain change in real use. **Risk:** a short reply ("Okay.") said much more quietly than usual into a mic whose gain dropped by 18 dB or more, as the first words of a take, would be skipped; any piece with 1 s or more of speech is never skipped.

**Considered, not done:** feeding Silero the usual level as its scaling floor (`speech_frames(floor=...)`) would catch the remaining silent takes, but it changes voice detection for every piece and needs a decode run to check against quiet real speech. A text filter for the known phrases: never, some are real sentences. Android: the same rule (1.038, `VoiceDetection.usualLevel`).

## Noise filter (B-92, 2026-11-05)

Voice Typing tab, under Voice detection: a 0-100 slider, config `vad_noise_filter`, default 60 (Daniel: room noise was coming out as stray words; start a little more aggressive and let people adjust it). `vad.threshold()` maps it to Silero's speech probability: 0 = 0.2, 50 = 0.5 (the fixed value up to 1.023), 100 = 0.8, so the default is 0.56. `Controller.apply_vad` calls `Silero.set_level`, which rebuilds the detector on next use. It also changes what `auto_enter` counts as speech, because that shares the detector.

Not touched: the energy rule (`vad_silero` off), and live cuts, which stay on energy. Why the threshold bites: Silero sees each take scaled to `PEAK`, so noise in a quiet take is scaled up too.

The default of 60 is a judgement call, not a measurement: no benchmark of noise rejection against missed quiet speech has been run (2026-11-05).

## Noise filter calibration (B-93, 2026-11-05)

Voice Typing tab, **Calibrate…** beside the Noise filter (Daniel: the right setting depends on the mic and the room, so measure it). `hebrish/calibrate.py` has the method, `ui/calibrate.py` the dialog. Five seconds of quiet, then ten of speech. Both go through a separate Silero at positions 0, 5, ... 100, as a take would, so it tests the real setting; a loudness figure can't give the dial position, because Silero scales each take first.

`keep_limit` is the highest position keeping 98% of the speech, `noise_limit` the lowest at which the quiet recording stays under `VAD_MIN_SPEECH_S`. **Safe is the lower, Optimized the higher.** If `noise_limit <= keep_limit` a range does both jobs (`clean`), and both options sit 10 inside it, Safe no lower than 30. If not, the gap is the trade-off. Nothing is applied until the user picks. Audio is thrown away; each usable run is one row in `calibrations` (history.db: date, mic, room and speech dB, both suggestions, what was applied). Per-room profiles and switching by mic are deliberately left for later.

**Wrong turns, found by running real speech through it:**
- Reference = frames twice the room level: in a silent room that takes in breaths. Now also within 20 dB of the speech level.
- Counting frames kept: silent rooms got the lowest suggestions, since every word tail counted as lost speech. Now whole bursts (`bursts`, `kept_share`): a word either survives or doesn't.
- Offering 100 when no position beats the room: now no suggestion at all.

**Measured (2026-11-05, bundled voice sample plus synthetic noise, not a real room):** pink noise from -67 to -36 dB gives Safe 30 and Optimized 45 to 90, with all speech kept and no noise heard. Optimized moves that much between two 10-second clips of one voice, because one soft word sets `keep_limit`. A faint second voice is heard as speech at every position, down to a -56 dB room. Below about 10 dB of speech over room it reports that it can't hear enough speech. Not yet run on a real mic, and the crossed-limits path has only run with a fake detector.

**Known gap:** Silero's scaling is why a faint voice gets through. `speech_frames(floor=...)` can already judge a take at a given level (`auto_enter` uses it), so the calibrated speech level could stop this. Not done: it changes every take and needs real recordings first.

## Benchmarks window (B-94, 1.025, 2026-11-05)

Diagnostics > Benchmarks… opens `ui/benchmark.py`, a separate non-modal window; the method is in `benchmark.py` (no Qt). The older Run benchmark button stays: it is a 10-second check that feeds the Diagnostics averages, and nothing it does is saved.

- **Sources:** `reference`, `file`, `recording`. The reference file is podcast episode 1, `benchmark.REFERENCE`: `https://cdn.hebrish.app/site/updates/2026-10-22/hebrish-update-2026-10-22.mp3`, 48,271,999 bytes, SHA-256 `38db0f57…946ce19`, 4022.577 s (ffprobe; decoded to 16 kHz it is 4022.5771875 s, checked 2026-11-05). A chosen file is hashed, and an exact match takes the known length. If that file is ever replaced, results stop being comparable: treat it as frozen.
- **What is timed:** `inference_s` is `Engine.transcribe_chunks` from samples to the last text, so it includes normalising, pause stretching and splitting, and excludes file reading (`read_s`) and model load (`model_load_s`). Voice detection is off, and `record=False` keeps a long file from flushing the Diagnostics records. Clean-up, paragraphs and transforms don't run.
- **Resources:** `benchmark.Sampler`, every 0.25 s, standard library only. RAM is this process's resident memory: it includes the model and the audio held in memory, so a long file reads higher than dictation, and the peak is sampled because the OS high-water mark covers the process's whole life. `cpu_avg_pct` is the process as a share of all logical CPUs, from start and stop totals, and includes the idle UI; `system_cpu_avg_pct` is the whole machine (`/proc/stat`, `GetSystemTimes`).
- **GPU:** `gpu_accel` comes from `Engine.device` (default CPU), so it is honestly 0 while `Engine.load` passes `provider="cpu"`. `gpu_name` reports the hardware present, whether used or not.
- **Disturbed runs:** the window refuses to start unless the Controller is idle. The decode lock is per piece, so a dictation can still slip in: `measure` compares the newest `Engine.stats` record and sets `disturbed`, and the report says so. A streaming live take doesn't always add a stats record, so this check can miss one (inferred, not tested).
- **Storage:** table `benchmarks` in the history database, made by `CREATE TABLE IF NOT EXISTS` like `calibrations`, so no schema bump. Figures only: never the transcript or audio. `file_name` is stored, but the Markdown report leaves it out, as people paste it elsewhere. Clearing history leaves benchmarks.
- **Why no benchmark CLI:** see D-2026-11-05-05.
- **Verified (V), 2026-11-05:** real engine through the window off-screen, Sabich v3.0 int8, sherpa-onnx 2.0.1, 4 threads, AMD Ryzen 7 5700U: the 52.86 s `test-codeswitch.flac` took 4.93 s (10.72× real time), peak 1552 MB. The real reference MP3's hash and length match. **Not verified:** the 67-minute reference run end to end, the Record path with a real mic (Stop, Cancel and the 10-minute limit are not tested), Windows, Shakshuka. Tests: `tests/test_benchmark.py`.

## Opening spin and the download bar (1.026, 2026-11-07)

Daniel, 2026-11-07: "the logo kind of just turns round for a second", and download progress that
is "a little bit smoother". Same design on Android (`android/docs/maintaining.md`, same heading).

- **Opening spin** (`ui/splash.py`): the mark turns once in `SPIN_S` (0.9 s, ease in and out) during
  its pop-in, and the rings start after that. `MIN_S` went from 0.9 to 1.1 s so the turn finishes.
- **Download bar** (`ui/glidebar.py`, `GlideBar`): 6 px rounded track, the fill eases 350 ms to each
  new value, a sheen crosses it every 1.6 s. It replaces `QProgressBar` on the model cards and the
  paragraph model download in Transcription; the other `QProgressBar`s are job progress, not
  downloads, and are unchanged. Hiding the bar resets it. The figures moved out of the bar to the
  status line: "Downloading… 120 / 640 MB · 18%", or "verifying" while a file is hashed.

(V) `tests/test_glidebar.py`; splash frames and the bar rendered off-screen and looked at.
(I) Not watched live on a desktop or on Windows.

Tidy-up in the same release: the About tagline is `TAGLINE`, as on Android and the splash; About
has a Privacy link, which Android already had; `save_wav` and two unused imports are gone; the
`/proc` reads in `benchmark.py` close their files.

## Window layout (2026-11-12, D-2026-11-12-02)

- The main window's tabs are `MAIN_TABS` (Voice Typing, Transcription, History). The other pages
  (`SETTINGS_TABS`: Settings, Dictionary, Updates, Diagnostics, About) live in
  `SettingsWindow`, a separate top-level window. **Models is a window of its own** since 1.034
  (2026-11-13, Daniel: the model manager is too important to sit inside Settings): `ModelsWindow`
  (a `SettingsWindow` subclass with its tab bar hidden) holds `pages["model"]` (the Models /
  Utilities sub-tabs). It opens from the first header button, "Models", from the tray's "Models…"
  and from `present_tab("model")` (first run, no model). A UI move only: the model code is unchanged. They are still built by `MainWindow` and kept in
  `MainWindow.pages`. `present_tab(key)` opens that window for those keys, and `_shown(page)` checks
  the page's own window, so Models and History still refresh only when they can be seen. The
  "Settings saved" toast shows on whichever of the three windows is active. `status()` writes to
  all three footers.
- Transcription (`ui/transcribe.py`) is a `QSplitter`. On the left is the Audio file pane (open,
  drop zone, Try a sample). On the right is the Notepad: the Record card over the transcript box.
  A drop anywhere on the tab still works. Test mic (`self.monitor`, an `audio.Recorder(max_s=0)`)
  opens the tab's mic for the meter only. It stops on Record, on a hide (another tab, or the
  window to the tray) and when switched off. The levels panel shows while it runs.

## No full stop at the end (B-105, 1.033, 2026-11-13)

Daniel, 2026-11-13 (R-2026-11-13-2): a lookup in an inventory system or a search title doesn't want the
model's final period. Setting `no_final_stop` (default off): Settings, beside ALL CAPS, and a quick switch
in the tray under Output. Read once per take, like ALL CAPS.

- `engine.drop_final_stop(text)` removes one trailing `.` (and keeps a trailing space after it). An
  ellipsis, `?` and `!` stay; full stops inside the take stay.
- Insert as you go: the last piece's own stop is dropped after the personal dictionary; when the last piece
  is empty and the piece before held its stop back (`held_mark`), that held `.` is simply never pasted. A
  held `?`/`!` still goes out.
- Press Enter after silence (`auto_enter`): the held `.` before the Enter is dropped too, because that is
  where the message ends.
- Shakshuka: only the stop in the final stream piece is dropped; a stop already released at a pause
  mid-take can't be taken back.
- History gets the take as pasted (without the stop). Tests: `test_live.py`, `test_no_final_stop_*`,
  `test_drop_final_stop_*`.

## Live draft in the overlay (I-4, 1.033, 2026-11-13, experimental)

D-2026-11-13-01: words that revise themselves while you speak, the way Claude Code's and Deepgram's
interim results do, built by re-decoding with Parakeet rather than a streaming model. Setting
`live_draft` (default off): Voice Typing, under Insert as you go, and the tray under Output. Needs
Insert as you go (it rides on `_live_tick`, every 500 ms); not with Shakshuka.

- Each live tick with no cut, when no decode is waiting and no draft pass is running, queues a
  `"draft"` job with the newest `LIVE_DRAFT_MAX_S` (8 s) of the unconsumed audio (at least 0.6 s). The
  worker decodes it with `Engine.transcribe(record=False)`, applies the personal dictionary, strips the
  closing mark (`engine.draft_text`: punctuation at the end is decided at commit) and emits `sig.draft`.
- The overlay shows it dimmed and italic in a fixed 340 px field before the timer, newest words at the
  edge, older ones elided. Each pass *replaces* the draft. What is pasted is unchanged: pieces still go
  in at pauses. When a piece is cut or the take leaves recording, the draft is cleared and
  `_draft_gen` goes up, so a pass already running can't put stale words back.
- Draft passes run on the same worker as the pieces (the engine is single-threaded), so a piece cut
  just after a pass started waits for that pass, up to about 0.7 s on a laptop CPU.
- Measured 2026-11-13, Sabich v4.3 int8, sherpa-onnx, 4 threads, laptop CPU, one pass each: 5 s of audio
  0.49 s, 10 s 0.86 s, 15 s 1.5 s. A 500 ms tick can't keep up past ~6 s, so passes skip ticks (never
  queue) and the 8 s cap holds a pass near 0.7 s. The overlay only shows about the last 4 s of words.
- Not measured yet: erasure and flicker (the research folder's Normalized Erasure / UPWR), or whether a
  stability rule (LocalAgreement) is needed. Not run live on a desktop (agents don't drive the mic and
  paste on Daniel's machine); the overlay was rendered offscreen with a draft.

## Model updates every 6 hours (R-2026-11-13-4, 1.034)

Daniel, 2026-11-13: new weights should be picked up in the background on their own. The desktop already
did this (`auto_update`, on by default since 0.5.1: `_checked` downloads a newer version without asking,
`_downloaded` reloads it, and `load_model` defers the reload while a take is in flight via
`reload_pending`), but checked only every 24 h, while Sabich now has rolling updates. `update_check_hours`
defaults to 6; `config.upgrade` moves a stored 24 (the old default) to 6 once (marker `model_check_6h`);
any other value the user chose stays. The 10-minute `_periodic_check` timer is unchanged. Test:
`test_config_outputs.py::test_model_check_moves_from_24_to_6_hours_once`.

## Hebrew switching (2026-11-16, unreleased)

Daniel (D-2026-11-16-01): a Hebrew-only model, used when the user dictates in Hebrew. The catalogue line `hebrew`
(variant `hebrew-zipformer-66m`, Zipformer2 66M by Yakov Kolani, ivrit.ai data, CC BY 4.0, 72 MB) carries
`language: "he"`; see its `_doc` and `shared/update-protocol.md` (2026-11-16). Android's side: a0695a6.

- **Not a dictation model.** `model_store.Model.language` marks it. `listed_lines()` (the family tabs),
  `dictation_models()` (About's list), `current_id()`'s fallback, `select()` (raises), bundles (`bundles.items`) and
  the local API's `models/select` (400) all leave it out. It has its own **Hebrew** card on the Models tab
  (`MainWindow._hebrew_section`): the usual row with Download / Delete and no *Use this one*, no speed/accuracy dots,
  no "non-commercial terms" line, and the catalogue `credit` (`about.credit_html`: text, model, original and licence
  links). About has a *Model credits* card with the same text. CC BY 4.0 requires the credit wherever it is listed.
  Updates: it is an installed model, so *Check for updates* / *Update all* (`bundles.check`) cover it; a new version
  reloads it (`Controller._reload_hebrew`, deferred while a take runs).
- **Input language.** Config `input_language`: `auto` (Follow the keyboard), `en` (default since 2026-11-17; was `auto`), `he`.
  Saved configs keep their value; only a fresh config gets `en`. Set from three
  buttons under the record button (Auto / EN / עב, Voice Typing tab), Settings → Voice Typing → *Input language*, or
  `POST /v1/app/language`; all go through `Controller.set_input_language`, which re-syncs the others.
- **Per take.** `Controller.start` calls `take_language()` once and stores the answer in `_take_info[take]`
  (dropped by `_finish_take` or `cancel`). `auto` asks `keyboard_layout.detect()`; Hebrew → the Hebrew model when it
  is installed, else the main model and a one-line hint on the Voice Typing tab with *Download it*. Anything but a
  Hebrew layout, and any failure ("unknown"), is English. The worker reads the take's engine through
  `_take_engine(ctl, job)` (a function so the worker tests' stand-in controllers need nothing new), and
  `_live_tick` asks `_take_streaming`: the Hebrew model is streaming, so a Hebrew take goes the Shakshuka way
  (`LiveStream`, phrase release) even when the main model is Sabich. Every route into a take goes through `start`:
  the hotkeys, the record button, the action keys and `POST /v1/app/dictation`.
- **Both models stay loaded.** `Controller.he_engine` is a second `Engine`, loaded in the background after the main
  model (`_loaded` → `load_hebrew`, also when no main model is installed) whenever the Hebrew model is installed and
  `input_language` isn't `en`; `en` unloads it. Chosen over lazy loading because a load takes about 3 s and the first
  Hebrew take would wait for it; the cost is about 300 MB of memory while switching is possible. A take that starts
  while the load is still running waits for it in the worker (`_he_ready`, up to `HE_LOAD_WAIT_S` = 30 s); a Hebrew
  model that is installed but not loaded (deferred or failed) gives the take to the main model, logged.
  `Engine.load` passes the variant's `engine_options.model_type` (`zipformer2`, as the upstream card does) and
  `feature_dim` 80.
- **What is skipped for Hebrew.** The disfluency chop: its fillers are English, and its repeated-word rule would eat
  Hebrew doubling ("מאוד מאוד", "לאט לאט"). Kept: the personal dictionary (user-written, may hold Hebrew), ALL CAPS
  (`str.upper` leaves Hebrew alone), B-105's final full stop, `drop_unk`, the seam rules (they act on marks and Latin
  case, so do nothing to Hebrew), the trailing space. Clean-up, paragraphs and titles are Transcription Mode only.
- **Transcription Mode stays on the main model.** The keyboard says where the user types, not what language a file
  or tape is in, and its clean-up, title and paragraph models are English. Not built: a per-transcript language choice
  there.
- **Local API.** `POST /v1/audio/transcriptions` takes OpenAI's `language` field: `he` (also `iw`, `he-il`, `heb`) uses
  the Hebrew model (409 when it isn't downloaded, 503 while it isn't loaded), `en` or none the main model; anything else
  400. The keyboard never decides for a file. `GET /v1/app/language` (setting, the Hebrew model's state, the last
  take's language and how it was decided), `POST /v1/app/language` `{"input_language": "auto"|"en"|"he"}`;
  `/v1/app/status` has `input_language`; `/v1/app/models` marks it with `"language": "he"`.
- **History.** A Hebrew take's row has `model` = the Hebrew model's id and version and its revision; `decode` gets
  `language` (what decoded it), `language_wanted`, `language_source` (`keyboard` | `manual`) and, for the keyboard,
  `layout_method` and `layout`. No schema change.
- **Pasting Hebrew.** Text leaves through the clipboard and a paste chord, never typed key by key (`inserter.py`), so
  Unicode and right-to-left text need nothing new: `wl-copy` / `xclip` get UTF-8, Windows' `pyperclip` uses
  `CF_UNICODETEXT`. One fix on Windows: the paste chord's letter went through pynput's `KeyCode.from_char`, which maps
  a character to a key with `VkKeyScan` on the current layout; a Hebrew layout has no "v", so Ctrl+V would have gone
  out as a Unicode "v" that pastes nothing. Letters and digits in a chord are now sent by virtual-key code
  (`inserter_win.parse_chord`). Found by reading pynput's `_win32.py`, not seen on a Windows machine (I).
  On Linux the chord is a uinput keycode, which apps read through the layout; Ctrl+V on a Hebrew layout pastes in
  KDE, GTK and Chromium-based apps through their Latin-layout shortcut fallback (I, not re-tested here).

Layout detection (`keyboard_layout.py`), first route that answers wins, 0.5 s timeout each; the log line
`take language: he (wanted he, keyboard via kde: il)` says which:

| Route | How | Status |
| --- | --- | --- |
| Windows | `GetKeyboardLayout(GetWindowThreadProcessId(GetForegroundWindow()))`: the window the take types into; LANGID primary language `0x0D` | unit-tested (`lang_from_hkl`); not run on Windows (I) |
| KDE Plasma (Wayland, X11) | `dbus-send` `org.kde.keyboard /Layouts` `getLayout` (index) + `getLayoutsList` (`a(sss)`: short name, variant, long name) | V, 2026-11-16, Plasma 6 Wayland: `gb` → en, `il` → he, about 10 ms |
| GNOME | `gsettings get org.gnome.desktop.input-sources mru-sources` (first entry), else `current` as an index into `sources` | parsers unit-tested; not run on GNOME (I). GNOME 4x often leaves `current` at 0, which is why `mru-sources` goes first |
| X11, any desktop | `setxkbmap -query` layouts, `XkbGetState` group (ctypes, libX11) | not run (I). Skipped under Wayland: XWayland's group doesn't follow the compositor |

Hebrew names: `il` (with any variant), `he`, `heb`, `Hebrew…`, IBus `m17n:he:…`.

**Verified (V, 2026-11-16, Ubuntu, KDE Plasma 6 Wayland, sherpa-onnx 2.0.1):** the real `Controller` off-screen with
an isolated HOME holding only the Hebrew model (downloaded from the CDN through `hebrish-model download`), the inserter
stubbed. The Hebrew model loaded at start; the KDE layout set to Hebrew over D-Bus for the detection (and set back at
once); a TTS Hebrew clip (edge-tts `he-IL-AvriNeural`, 16 kHz mono) fed to the worker as two live pieces came out as
`שלום, אני מכתיב עכשיו בעברית. זה עובד מאוד מאוד טוב` (pasted, the doubling kept), History named the Hebrew model with
`language: he, layout_method: kde, layout: il`; `api_transcribe(..., language="he")` gave the same text; `en` unloaded
the Hebrew model and `he` reloaded it. The Models tab's Hebrew card and the Voice Typing tab's toggle and hint were
rendered off-screen. Unit tests: `tests/test_keyboard_layout.py`, `tests/test_hebrew_switching.py`, the Hebrew cases in
`tests/test_live.py`, `test_model_store.py`, `test_bundles.py`, `test_local_api.py`. **Not run:** a live take with a
microphone and a real paste, Windows (detection and the chord fix), GNOME, plain X11, the installed .deb.

Found along the way: the CDN manifest's `version` is a display string ("Hebrew Zipformer 66M v1 (upstream, unchanged)"),
so the install folder is named after it, spaces and brackets included, and the Models tab shows "v1 (upstream,
unchanged)". It works on both OSes; a short `version` ("v1") in `latest.json` would give a tidier folder.

### Choosing the Hebrew model: Gefilte PoC (2026-11-17)

The `hebrew` line has a second variant, `gefilte` (Gefilte PoC-1, HF `Hebrish/Gefilte`, the Zipformer fine-tuned on
4.9 minutes of Daniel's voice), `cdn.hebrish.app/models/gefilte/latest.json` (schema 1, `type: streaming`, `version` "Gefilte PoC-1", `run` `gefilte-poc-1`), files byte-identical to `Hebrish/Gefilte` `sherpa-onnx/` at HF commit `861f5fa` (sha256 checked after upload, 2026-11-17). `model_store.language_model(lang)` now returns state.json
`language_models[lang]` if that variant is installed, else the first installed, else the first available;
`select_language_model(mid)` writes it. Models tab, Hebrew section: the row in use gets the **✓ In use** chip, other
downloaded rows show **Use for Hebrew** (`Controller.use_model` routes a language model to
`select_language_model` + `load_hebrew`, which loads the new folder because `he_engine.loaded_dir` differs).
Delete stays on the in-use Hebrew row. The local API still refuses to select a language model
(`POST /v1/app/model`). (V) `tests/test_model_store.py::test_hebrew_model_pick_needs_it_installed`.


## First piece held (1.054, 2026-12-03)

**What was broken:** live takes still opened, now and then, with a sentence nobody said ("My mother's mother", "My name is Mr. Harvard",
"My sister's."), about 8 per 1,000 dictations on the fine-tuned models, after the 1.046 and 1.047 fixes and with Silero on.

**How it was found:** a head-to-head replay (`scripts/replay_takes.py`): 62 kept takes (Ticked) played through the live path with the
cut points the app recorded, once per model (stock v2 and five fine-tunes), plus the whole take and speech-frames-only decodes. The replay
reproduced the app's own phantoms on the model those takes were dictated with. Every phantom came from a take's **first piece**: 1.1 to
3.2 s, cut before the words, holding 0.5 to 1.6 s of what Silero calls speech (a breath, a murmur), decoded with no context. On those
pieces stock writes "Mm-hmm." or nothing; the fine-tunes write a sentence. Decoded whole or speech-only, no model wrote one.

**The fix:** `live_split(..., first=True)` (nothing of the take consumed yet, `Controller._live_tick`) needs `FIRST_CUT_SPEECH_S` = 2.0 s
of speech before the cut, against `LIVE_CUT_SPEECH_S` = 1.0 s for later pieces. With less, the opening stays with what follows; nothing is
dropped. Replayed with the cuts redone (62 takes, v5.3 and v6.1): 1.0 s, 1 phantom each; 2.0 s, none, first piece median 7.3 s (max 12 s,
was 5.2 s); 3.0 s, none, median 10.7 s (max 20 s) and one real phrase lost. Cost: the first words of a take appear a little later.

**Also in 1.054:** disfluency rule 9 widened to the whole phrase family, with the setting `phantom_filter` (default on).
**Ruled out:** the 2026-11-17 tokenizer surgery (two weeks after onset, not in today's lineage); the app version (same app, same day,
Rolling r1 clean and v2.6 not). **Verified:** `tests/test_live.py::test_first_piece_needs_more_speech_to_go_alone`, the replay above.
**Not verified:** a live take on the installed 1.054. Android not changed (Daniel: no phantoms there).

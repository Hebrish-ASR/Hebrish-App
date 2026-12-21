# Debug log

One file per bug that took diagnosis: the symptom as reported, how the cause was found, the
wrong turns, the fix and how it was checked. Written for the next person (or agent) who hits the
same wall, so they start from what is known instead of re-deriving it.

What goes where:

- **Here:** the investigation. Commands run, what they showed, hypotheses ruled out and how,
  what is still unverified.
- **`desktop/docs/maintaining.md`, `android/docs/maintaining.md`:** the lasting rule the fix
  leaves behind ("wl-copy only where the compositor offers wlr data-control"), with a link to
  the entry here. Not the story.
- **`planning/decisions.md`:** only if fixing it meant choosing a behaviour (a default, a
  trade-off).

Agents: the maintainer's `debug-log` skill (private plugin) writes entries in this format.

## Format

File name `YYYY-MM-DD-<short-slug>.md` (the date the bug was diagnosed). Front matter, then the
sections in this order; omit a section only if it would be empty.

```markdown
---
date: 2026-10-22            # diagnosed
platform: desktop-linux     # desktop-linux | desktop-windows | android | website | models | shared
environment: KDE Plasma 6.6.6 Wayland, Ubuntu 26.04.1
component: desktop/hebrish/inserter_linux.py
affected: "<= 0.7.3"        # versions that have the bug
fixed_in: "0.7.4"           # or "unfixed"
status: fixed               # fixed | worked-around | unfixed | not-a-bug
---

# <the symptom, in the reporter's terms>

## Symptom
## Cause
## How it was found
## Ruled out
## Fix
## Verified / not verified
## Related
```

Mark every claim (V) verified or (I) inferred, as `maintaining.md` does. Absolute dates. Public
repo: no personal names beyond "Daniel" (the maintainer), no host names, account ids or
credentials; a user is "a user" unless they asked to be credited.

## Index

Newest first.

| Date | Platform | Symptom | Status | Entry |
| --- | --- | --- | --- | --- |
| 2026-12-21 | desktop-windows | Transcribing gets stuck behind "llama-server-impl.dll was not found" | fixed in 1.057 | [2026-12-21-llama-server-dll-missing.md](2026-12-21-llama-server-dll-missing.md) |
| 2026-12-06 | desktop-windows | Microsoft Store and installer builds crash at start: KeyError 'msix' in settings_page | fixed in 1.055 | [2026-12-06-windows-store-keyerror-msix.md](2026-12-06-windows-store-keyerror-msix.md) |
| 2026-11-27 | desktop, android | "My mother's mother" still from takes with no speech and from a take's first piece (nothing to compare it with) | fixed in desktop 1.047, Android 1.038 | [2026-11-27-silent-take-invented-phrases.md](2026-11-27-silent-take-invented-phrases.md) |
| 2026-11-26 | desktop-linux | "Model not loaded" on every take: a power cut 1 s after a verified download left the encoder truncated | fixed, unreleased | [2026-11-26-truncated-encoder-after-power-loss.md](2026-11-26-truncated-encoder-after-power-loss.md) |
| 2026-11-25 | desktop-linux | Every paste fails with "Install wl-clipboard and xclip" although both are installed (autostarted before the display variables existed) | fixed, unreleased | [2026-11-25-autostart-before-display.md](2026-11-25-autostart-before-display.md) |
| 2026-11-23 | desktop | Invented phrases ("My mother's mother") from breaths and pauses | fixed in 1.046 (Android port: 1.037) | [2026-11-23-breath-pieces-invented-phrases.md](2026-11-23-breath-pieces-invented-phrases.md) |
| 2026-11-17 | models | The app stopped recognising any audio input (Sabich v4.8, the first model after tokenizer surgery, decodes nothing or invents sentences) | fixed: CDN rolled back to v4.7, no app release | [2026-11-17-sabich-v4-8-no-speech.md](2026-11-17-sabich-v4-8-no-speech.md) |
| 2026-11-17 | desktop-windows | MSIX build: every SVG icon fails (packaged apps don't search PATH for qsvg.dll's Qt6Svg.dll) | fixed, unreleased; CI only | [2026-11-17-msix-svg-icons-fail.md](2026-11-17-msix-svg-icons-fail.md) |
| 2026-11-16 | android | Model downloads keep timing out on a Pixel (one attempt per download, no foreground service) | fixed, unreleased; not run on a device | [2026-11-16-model-downloads-time-out.md](2026-11-16-model-downloads-time-out.md) |
| 2026-11-12 | desktop-linux | Transcription: levels fine, but no transcript in the Notepad (Stop only held the audio; Voice Typing was kept out of the box) | fixed in 1.032 | [2026-11-12-transcription-nothing-in-notepad.md](2026-11-12-transcription-nothing-in-notepad.md) |
| 2026-11-10 | android | The app crashes when the floating mic is dragged (`place()` re-entered through the ACTION_CANCEL its own removeAllViews sends) | fixed, unreleased (1.029) | [2026-11-10-floating-mic-drag-crash.md](2026-11-10-floating-mic-drag-crash.md) |
| 2026-11-10 | desktop-linux | After an early Enter, Ctrl+V pasted the whole take instead of the late words (the whole-take clipboard copy landed 600 ms later) | fixed, unreleased | [2026-11-10-late-words-clipboard-overwritten.md](2026-11-10-late-words-clipboard-overwritten.md) |
| 2026-11-07 | android | Floating mic doesn't start recording while a keyboard take is open | fixed in 1.027; not run on a device | [2026-11-07-floating-mic-during-keyboard-take.md](2026-11-07-floating-mic-during-keyboard-take.md) |
| 2026-11-02 | desktop-linux | The transcript is pasted twice when something was on the clipboard (the user's clipboard was never restored; Klipper kept the transcript) | fixed, unreleased | [2026-11-02-transcript-pasted-twice.md](2026-11-02-transcript-pasted-twice.md) |
| 2026-10-31 | desktop-linux | Crash at start when /dev/uinput doesn't exist (evdev UInputError) | fixed, unreleased (1.017) | [2026-10-31-uinput-missing-crash.md](2026-10-31-uinput-missing-crash.md) |
| 2026-10-31 | desktop-windows | Local API reported success on a port another app held (SO_REUSEADDR on Windows) | fixed, unreleased | [2026-10-31-windows-local-api-port-reuse.md](2026-10-31-windows-local-api-port-reuse.md) |
| 2026-10-31 | desktop-linux | The title model's Download fails: a stale cached catalogue hid the bundled add-on (1.015) | fixed in 1.016 | [2026-10-31-title-model-download.md](2026-10-31-title-model-download.md) |
| 2026-10-31 | desktop-linux | A file transcribed with voice detection on loses its last ~15 s (a whole piece decoded to nothing) | fixed in 1.014 | [2026-10-31-empty-piece.md](2026-10-31-empty-piece.md) |
| 2026-10-28 | desktop-linux, android | Sentence breaks and capitals mid-sentence after a thinking pause, a filler or a stop and restart (what 0.7.6/0.8.2 left) | unfixed; options and base-model research logged | [2026-10-28-false-sentence-breaks-remain.md](2026-10-28-false-sentence-breaks-remain.md) |
| 2026-10-25 | desktop-linux, android | `<unk>` appears in dictated text at clause breaks (Sabich v2.0) | fixed (unreleased); training fix for next retrain | [2026-10-25-unk-in-dictation.md](2026-10-25-unk-in-dictation.md) |
| 2026-10-25 | desktop-linux | The last words of a take never arrive after Stop | fixed (gate); paste half mitigated, logged | [2026-10-25-last-words-lost-at-stop.md](2026-10-25-last-words-lost-at-stop.md) |
| 2026-10-24 | desktop-linux | Thinks it's recording when it isn't (record pressed while the last take was transcribing was ignored) | fixed in 1.001 | [2026-10-24-record-ignored-while-transcribing.md](2026-10-24-record-ignored-while-transcribing.md) |
| 2026-10-23 | android | Floating mic: the field jumps on insert and the line break before it is still deleted | fixed in 0.9.1 | [2026-10-23-overlay-paste-jumps.md](2026-10-23-overlay-paste-jumps.md) |
| 2026-10-23 | android | Capitals and full stops in the middle of sentences after a pause | fixed in 0.8.2 | [2026-10-23-android-mid-sentence-capitals.md](2026-10-23-android-mid-sentence-capitals.md) |
| 2026-10-23 | android | Floating mic deletes the line break before the dictated text | fixed in 0.7.6 | [2026-10-23-overlay-eats-line-break.md](2026-10-23-overlay-eats-line-break.md) |
| 2026-10-22 | desktop-linux | Title bar still flickers on every paste after 0.7.4 (Claude Code's wl-paste) | not-a-bug | [2026-10-22-paste-flicker-claude-code.md](2026-10-22-paste-flicker-claude-code.md) |
| 2026-10-22 | desktop-linux | Focused window's title bar flickers on every paste (KDE Wayland) | fixed in 0.7.4 | [2026-10-22-paste-flicker-kde.md](2026-10-22-paste-flicker-kde.md) |

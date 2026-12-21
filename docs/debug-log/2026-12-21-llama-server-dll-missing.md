---
date: 2026-12-21
platform: desktop-windows
environment: Windows, llama.cpp b11982 (clean-up / title / Transform runtime)
component: desktop/hebrish/cleanup.py
affected: "<= 1.056"
fixed_in: "1.057"
status: fixed
---

# Transcribing a recording gets stuck: "llama-server-impl.dll was not found"

## Symptom
A user transcribes a recording in the Transcription tab with a downloaded clean-up add-on. It sticks, a Windows
"System Error" box for llama-server.exe says "The code execution cannot proceed because llama-server-impl.dll was
not found", and they find no file in the folder.

## Cause
- The runtime folder `<models>/llama.cpp/b11982/` had lost `llama-server-impl.dll` (V, from the box).
- `_runtime_ok` looked only for `.complete` and `llama-server.exe`, so the damaged folder counted as installed and
  was never downloaded again (V, code).
- The box keeps the process alive, so `Server.start` waited out its 90 s, and clean-up runs before the transcript is
  shown and before Save audio moves the recording (V, code).
- What removed the DLL is unknown. An antivirus quarantine would fit (I).

## Ruled out
- The archive or our extraction: the pinned zip holds the DLL (10 MB) and the `_extract` pattern keeps every `.dll`.

## Fix
- `files.json` in the runtime folder lists each file and size. `Server.start` checks it and downloads the pinned
  archive again when something is missing, replacing only those files.
- Installs from before 1.057 have no list: the exit code (0xC0000135 on Windows, 127 on Linux) triggers the repair.
- The process starts under `SetErrorMode(SEM_FAILCRITICALERRORS)`, so there is no box and it exits at once.
- Once per build and app run, 120 s at most, giving up at once offline. On failure the transcript is kept uncleaned.

## Verified / not verified
- Windows CI, the real b11982 build with the DLL deleted (`test_real_windows_runtime_without_a_dll`, run 50800294571):
  started the old way the process was still held after 10 s; with the fix it exited with 0xC0000135 in 2.3 s, and the
  repair restored the DLL and the server ran (V).
- Not run: a whole transcription on Windows with a damaged runtime, or the reporter's own computer.

## Related
- `desktop/docs/maintaining.md`, "Clean-up model", Repair.
- Transcripts are written to the transcripts folder only on Save; that is by design and unchanged.

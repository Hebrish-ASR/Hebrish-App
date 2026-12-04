---
date: 2026-12-04
platform: android
environment: OnePlus CPH2493 (Nord 3), Android 16
component: android/app/src/main/java/app/hebrish/dictation/Mic.kt
affected: "<= 1.040"
fixed_in: "next Android release after 1.040 (compiled in CI only; not yet run on a device)"
status: fixed
---

# Music and podcasts keep playing while dictating with Hebrish

## Symptom

Reported by Daniel on 2026-12-04: with a podcast or other media playing, starting a Hebrish take (keyboard mic,
floating mic) leaves the media playing, so it plays into the dictation and over the user.

## Cause

The Android app never requested audio focus. Android does not pause other apps' playback because an app opens the
microphone. Players pause (or duck) only when another app takes audio focus, and Hebrish never did. `grep -rn
AudioFocus android` returned nothing before the fix.

## How it was found

- Over wireless adb: `dumpsys audio`'s RecordActivityMonitor showed `app.hebrish.dictation` recording with
  `src:VOICE_RECOGNITION` (10:44 that day), the take Daniel described.
- The focus stack held no Hebrish entry. In the code, `Recorder` (core) and `Mic` (app) open `AudioRecord` and
  Bluetooth routes, and no path calls `requestAudioFocus`.
- A live reproduction under logcat (`MediaFocusControl`) was started but cut short when the phone was restarted, so
  the missing focus request was confirmed from the code and dumpsys, not from a captured reproduction.

## Fix

`Mic` requests `AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE` (usage `USAGE_ASSISTANT`, content `CONTENT_TYPE_SPEECH`) in
`prepare` (keyboard, floating mic, Try it) and `routeFor` (Transcription Mode), and abandons it in `release`, which
every take end, pause and error path already calls. Media then pauses for the take and resumes after it. A mic switch
mid-take calls `release(keepFocus = true)` so playback doesn't blip back in between the close and the reopen.
The focus listener ignores loss: a call or alarm taking focus doesn't stop a take (the call takes the mic anyway).
Pausing a take gives focus back, so media resumes while paused.

## Ruled out

- Hebrish Keyboard (HeliBoard fork) shares `core/Recorder` but not `Mic`; the fix is app-side only, so `core` and
  the keyboard's minSdk 21 are untouched.

## Verified

- Not compiled locally (no builds on the maintainer laptop); CI compiles it on the release tag.
- Not yet run on a device: check that a podcast pauses at take start and resumes at stop, and that a mic switch
  mid-take doesn't resume it.

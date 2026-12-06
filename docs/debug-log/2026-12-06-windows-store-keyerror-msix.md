# Windows Store and installer builds crash at start: KeyError 'msix' (fixed in desktop 1.055)

**Date:** 2026-12-06. **Platform:** Windows (Microsoft Store MSIX; also the Velopack installer). **Fixed in:** desktop 1.055.

## Symptom

User report through the hebrish.app contact form (2026-12-05): the Microsoft Store install shows a PyInstaller dialog at every start and the app never opens:

```
Failed to execute script 'launcher' due to unhandled exception: 'msix'
  File "hebrish\ui\app.py", line 2291, in main
  File "hebrish\ui\app.py", line 303, in __init__
  File "hebrish\ui\window.py", line 214, in __init__
  File "hebrish\ui\window.py", line 2067, in settings_page
KeyError: 'msix'
```

## Cause

`window.settings_page` ("App updates" card) indexed a dict of per-install-method texts with `[self.ctl.app_method]`. The dict had `apt`, `deb-manual`, `windows`, `appimage`, `source`. 1.041 (2026-11-17, commit 813fb96) added the methods `velopack` and `msix` to `app_update.METHODS` but not to that dict, so every build whose `install_method()` returns either of them raised while building the main window. Only the portable zip (`windows`) and the Linux builds started.

Inferred, not confirmed on a machine: the Velopack installer crashes the same way (same lookup, same missing key). Nobody tested Windows by hand after 1.041; the maintainer is on Ubuntu.

## Fix

Texts for `velopack` and `msix` added, and the lookup is `.get(method, "")`, so a future method shows an empty line instead of stopping the app. Regression test `desktop/tests/test_app_method_texts.py` fails if any `app_update.METHODS` entry lacks a text.

## Verified

- Unit tests pass (`pytest tests/test_app_method_texts.py tests/test_app_update.py`).
- Not verified on Windows: needs the 1.055 Store or installer build started on a Windows machine.

## Lesson

A new install method must be added everywhere the method is switched on. `grep -n app_method desktop/hebrish` lists the places.

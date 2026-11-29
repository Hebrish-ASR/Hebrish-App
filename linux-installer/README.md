# Hebrish Installer for Ubuntu

A graphical installer for the Hebrish apps on **Ubuntu 26.04, amd64**, shipped as one file,
`Hebrish-Installer-x86_64.AppImage`. It is the point-and-click twin of the shell installer
`curl -fsSL <repo>/setup.sh | sudo sh` (`desktop/packaging/apt/setup.sh`), and installs through it.

Components (Debian packages in the Hebrish APT repository):

| Package | Shown as | Default |
| --- | --- | --- |
| `hebrish` | Hebrish: on-device dictation | ticked |
| `asr-mic-tuner` | ASR Mic Tuner: tunes the mic and gives Hebrish the noise-reduced input "ASR Mic" | ticked |
| `meorav` | Meorav: text-to-speech test app, labelled Experimental | not ticked |

The list is `hebrish_installer/components.json`. Adding a package means changing three allow-lists
together: `components.json`, `ALLOWED` in `hebrish_installer/helper.sh` and the `case "$p" in` line in
`desktop/packaging/apt/setup.sh` (plus `KNOWN` in `desktop/scripts/publish-apt.sh` to publish it).
`tests/test_core.py` and `--selftest` fail when the first three differ.

## Pages

1. **Welcome**: what Hebrish is; the system check (below).
2. **Choose your apps**: a row per component with its icon, a one-line description and its state from
   `dpkg-query` (not installed / installed version / "update available" when the repository has newer).
   Not installed: a checkbox. Installed: a menu, *Keep as it is* / *Update to X* (the default when an
   update exists) / *Remove*. A **Details** expander holds the technical part (repository URL, suite,
   key fingerprint, keyring and sources paths, the system found), so the page itself never says "APT".
3. **Installing**: progress bar and a collapsible log of everything the helper prints.
4. **All set**: what changed, **Open Hebrish**, and, when ASR Mic Tuner was installed in this run,
   **Set up the noise-reduced mic**, which runs `asr-mic-tuner --asr-mic-on --noise light` as the user
   (never root) and shows the `message` of the JSON it prints.

## How it installs (privilege)

The window runs as the user and reads only: `/etc/os-release`, `dpkg --print-architecture`, `dpkg-query`,
and the repository's `Packages` index over HTTPS (display only; apt verifies the signed index when it
installs). The one privileged step is **one `pkexec` call**:

```
pkexec /bin/sh <tmp>/helper.sh apply install hebrish asr-mic-tuner remove meorav
```

- `helper.sh` checks every name against its own allow-list (and refuses one name in both lists), then
  runs **`setup.sh` with the install names**: the same script as the shell installer, which checks the
  key fingerprint, writes `/etc/apt/keyrings/hebrish-archive-keyring.gpg` and
  `/etc/apt/sources.list.d/hebrish.sources`, runs `apt-get update` and `apt-get install -y` (which also
  updates an installed package). Remove is `apt-get remove -y` (settings kept, like apt's default).
  Nothing else on the system is touched.
- **Single source:** the repository URL, key fingerprint, keyring path and sources text live only in
  `desktop/packaging/apt/` (`setup.sh`, `hebrish.sources`). `build-appimage.sh` copies both into the
  AppImage at build time; running from a checkout reads them in place. So when the repository moves (to
  `https://ppa.hebrish.app`, 2026-11-29), rebuilding the installer is all it needs.
- The helper and `setup.sh` are copied to a private temp dir (0700) before `pkexec`: root can't read an
  AppImage's FUSE mount, which is mounted for the user only.
- `helper.sh` gives apt a temporary `APT_CONFIG` (read before the system's own config): `APT::Status-Fd 3`
  (fd 3 is stdout) for the progress bar's `dlstatus:`/`pmstatus:` lines, `DPkg::Lock::Timeout 20`,
  `--force-confdef --force-confold`, `DEBIAN_FRONTEND=noninteractive`.
- Apps started afterwards (Hebrish, ASR Mic Tuner) get the user's environment minus the AppImage's
  variables (`APPIMAGE`, `APPDIR`, ...; Hebrish reads those to decide how it was installed) and any
  `PYTHON*` (`core.child_env`). The launcher runs Python with `-I` for the same reason.

Errors (`core.classify`): pkexec exit 126/127 before the helper ran = the password prompt was cancelled
(Try again); "Could not get lock" and the like = another program is installing (Try again); resolver or
connection errors = no network (Try again); a fingerprint mismatch = refuse, no retry. With no network at
start, the components page says so and installing is disabled (removing still works).

System check (`core.check_system`): Ubuntu 26.04 amd64 goes ahead; a distribution with
`UBUNTU_CODENAME=resolute` (based on 26.04) gets a warning and may continue; any other release,
non-amd64, a system without dpkg/apt or without pkexec is blocked, with a pointer to the Hebrish AppImage.

## Layout

| Path | What |
| --- | --- |
| `hebrish_installer/core.py` | Everything without Qt: components, system check, versions (dpkg ordering), Packages index, progress, error classes |
| `hebrish_installer/ui.py` | The PySide6 window, `--selftest`, `--screenshots DIR` |
| `hebrish_installer/helper.sh` | The privileged helper (`check` validates only, `apply` needs root) |
| `hebrish_installer/components.json` | The component list |
| `hebrish_installer/assets/` | Wordmark (hebrish.app `img/brand/wordmark.svg`), mark (`desktop/hebrish/data/icons/hebrish.svg`), Meorav's mark (hebrish.app `img/meorav/meorav.svg`), an ASR Mic Tuner icon drawn for the installer |
| `run.py`, `packaging/AppRun`, `packaging/hebrish-installer.desktop` | AppImage launcher and desktop entry |
| `build-appimage.sh` | The AppImage build (CI only) |
| `tests/test_core.py` | Unit tests, plain `unittest`, no Qt |

Brand colours are those of hebrish.app's brand page: accent `#0f6b5c` on paper `#fbf8f2`, ink `#1d2422`,
muted `#5b6662`, gold `#c8901c` only for the "update available" line.

## Build and release (CI only)

Never build it locally. Workflow `.github/workflows/linux-installer.yml`:

- `test`: tag equals `installer-v<__version__>`, unit tests, `sh -n` of the helper and `setup.sh`.
- `appimage` (ubuntu:22.04): `./build-appimage.sh`, the same approach as Hebrish's own AppImage
  (`desktop/docs/maintaining.md`, "AppImage"): uv's python-build-standalone 3.12, PySide6-Essentials
  trimmed to QtCore/Gui/Widgets/Svg and the desktop plugins, appimagetool 1.9.0 and runtime 20251108
  pinned by sha256. Attested.
- `appimage-test` (ubuntu:26.04): `--appimage-extract-and-run --selftest` offscreen, then `--screenshots`.
- `release` (tags only): a GitHub release **not marked latest** with the AppImage, its `.sha256` and the
  screenshots (`installer-screenshot-*.png`). Notes: `.github/installer-release-notes.md`.

Release tier **small**: tags `installer-v1.0`, `installer-v1.1`, ... Bump `__version__` in
`hebrish_installer/__init__.py`, commit, then `git tag -a installer-v1.N -m "..." && git push origin main installer-v1.N`.
A failed tag is fixed forward with the next number; tags are never rewritten. `workflow_dispatch` builds
and tests without a release.

`--selftest` checks: the component list parses and its defaults are Hebrish and ASR Mic Tuner; the
bundled `setup.sh` and `hebrish.sources` are found and parse (URL, fingerprint); the three allow-lists
agree; `sh -n` of `setup.sh` and the helper; the helper's `check` accepts the components and refuses
`curl`; every SVG renders; all four pages build with a demo state and the default plan is
`install hebrish asr-mic-tuner`. It runs no pkexec, no apt and no network, and prints JSON ending
`"status": "ok"`.

**Not covered by CI:** the pkexec prompt, a real install, update or removal, the lock and offline
messages against a real apt, Open Hebrish and the ASR Mic setup. Test those on an Ubuntu 26.04 machine
(or VM) before announcing a release.

## Publishing on the CDN

The maintainer uploads the release asset to the CDN as `apps/linux/Hebrish-Installer-x86_64.AppImage`
(the same bucket and route as the other `apps/linux/` files; `desktop/docs/maintaining.md`, "Releasing"):
`gh release download installer-v<ver> -R Hebrish-ASR/Hebrish-App -p 'Hebrish-Installer-x86_64.AppImage*'`,
check the `.sha256`, upload both, then link it from hebrish.app's download page.

## Running from a checkout (development)

`python3 -m hebrish_installer` from `linux-installer/` with the distro's PySide6 (`python3-pyside6`) reads
`../desktop/packaging/apt` directly. Unit tests: `python3 -m unittest discover -s tests`. Pressing
Install on a real machine really installs.

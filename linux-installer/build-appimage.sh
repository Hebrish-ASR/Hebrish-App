#!/usr/bin/env bash
# Build dist/Hebrish-Installer-x86_64.AppImage, the graphical installer for the Hebrish apps on
# Ubuntu (linux-installer/README.md). CI only: job `appimage` in .github/workflows/linux-installer.yml
# runs it in an ubuntu:22.04 container. Never run it on a maintainer's laptop.
#
# Same approach as desktop/build-appimage.sh (Hebrish's own AppImage, see desktop/docs/maintaining.md,
# "AppImage"), much smaller: uv's python-build-standalone 3.12 copied whole into usr/python, PySide6-
# Essentials from PyPI trimmed to an allowlist (QtCore, QtGui, QtWidgets, QtSvg and the desktop
# plugins) plus the Qt libraries in their ldd closure. No PortAudio, no clipboard tools.
#
# Single source for the repository: desktop/packaging/apt/setup.sh (key fingerprint, keyring path,
# sources file text) and hebrish.sources (the URL the window reads versions from) are copied in
# here at build time, never kept in linux-installer/. Needs: curl, file, binutils, desktop-file-utils, uv.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' hebrish_installer/__init__.py)
PYVER=3.12
APT_SRC=../desktop/packaging/apt
# appimagetool and the type2 runtime: the same pinned releases as desktop/build-appimage.sh
TOOL_URL=https://github.com/AppImage/appimagetool/releases/download/1.9.0/appimagetool-x86_64.AppImage
TOOL_SHA=46fdd785094c7f6e545b61afcfb0f3d98d8eab243f644b4b17698c01d06083d1
RUNTIME_URL=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
RUNTIME_SHA=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

BUILD=$(mktemp -d)
trap 'rm -rf "$BUILD"' EXIT
APPDIR="$BUILD/Hebrish-Installer.AppDir"
LIB="$APPDIR/usr/lib/hebrish-installer"
mkdir -p "$LIB" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/scalable/apps"

# 1. Python
UV_PYTHON_INSTALL_DIR="$BUILD/pythons" uv python install --quiet "$PYVER"
src=$(ls -d "$BUILD"/pythons/cpython-"$PYVER".*-linux-x86_64-gnu | head -1)
cp -a "$src" "$APPDIR/usr/python"
PY="$APPDIR/usr/python/bin/python$PYVER"
rm -rf "$APPDIR"/usr/python/lib/python"$PYVER"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,pydoc_data} \
       "$APPDIR"/usr/python/lib/{libtcl,libtk,tcl,tk,itcl,thread}* "$APPDIR"/usr/python/share
find "$APPDIR/usr/python" -name EXTERNALLY-MANAGED -delete
# Debug sections only, libraries only (desktop/build-appimage.sh: more broke the interpreter)
find "$APPDIR/usr/python/lib" -type f -name "*.so*" -exec strip --strip-debug {} +

# 2. Qt (PySide6-Essentials), trimmed to an allowlist
uv pip install --quiet --python "$PY" --target "$LIB" "PySide6-Essentials>=6.8"
Q="$LIB/PySide6"
rm -rf "$Q"/{Qt/qml,Qt/translations,Qt/libexec,Qt/metatypes,assistant,designer,linguist,lrelease,lupdate,qmllint,qmlformat,qmlls,uic,rcc,examples,include,typesystems,glue,scripts} "$LIB"/bin
for f in "$Q"/Qt*.abi3.so "$Q"/Qt*.pyi; do
    case "$(basename "$f")" in QtCore.*|QtGui.*|QtWidgets.*|QtSvg.*) ;; *) rm -f "$f" ;; esac
done
for d in "$Q"/Qt/plugins/*; do
    case "$(basename "$d")" in
        platforms|iconengines|imageformats|platforminputcontexts|platformthemes|\
        xcbglintegrations|wayland-decoration-client|wayland-graphics-integration-client|wayland-shell-integration) ;;
        *) rm -rf "$d" ;;
    esac
done
find "$Q"/Qt/plugins/platforms -name '*.so' ! -name 'libqxcb.so' ! -name 'libqwayland*.so' ! -name 'libqoffscreen.so' -delete
keep=$(find "$Q" -maxdepth 1 -name '*.so*'; find "$Q"/Qt/plugins -name '*.so'; ls "$LIB"/shiboken6/*.so*)
need=$(for f in $keep; do ldd "$f"; done | awk '$3 ~ /^\// {print $3}' | xargs -r realpath | grep -F "$(realpath "$Q")/Qt/lib/" | xargs -rn1 basename | sort -u)
for f in "$Q"/Qt/lib/*.so*; do
    grep -qxF "$(basename "$f")" <<<"$need" || rm -f "$f"
done
if for f in $keep; do ldd "$f"; done | grep 'not found' | grep -q 'libQt6\|libicu\|libpyside\|libshiboken'; then
    for f in $keep; do ldd "$f" | grep 'not found' | grep 'libQt6\|libicu' | sed "s|^|$f: |"; done | sort -u >&2
    echo "a kept Qt module or plugin is missing a library" >&2; exit 1
fi

# 3. The installer, and the repository's setup script and sources file (single source)
cp -r hebrish_installer "$LIB/"
rm -rf "$LIB/hebrish_installer/apt"
mkdir -p "$LIB/hebrish_installer/apt"
install -m644 "$APT_SRC/setup.sh" "$APT_SRC/hebrish.sources" "$LIB/hebrish_installer/apt/"
install -m644 run.py "$LIB/run.py"
find "$LIB" -name '__pycache__' -type d -prune -exec rm -rf {} +
"$PY" -m compileall -q "$LIB/hebrish_installer" >/dev/null

# 4. Launcher and desktop integration
install -m755 packaging/AppRun "$APPDIR/AppRun"
install -m644 packaging/hebrish-installer.desktop "$APPDIR/usr/share/applications/"
cp packaging/hebrish-installer.desktop "$APPDIR/"
install -m644 hebrish_installer/assets/hebrish.svg "$APPDIR/usr/share/icons/hicolor/scalable/apps/hebrish-installer.svg"
cp hebrish_installer/assets/hebrish.svg "$APPDIR/hebrish-installer.svg"
ln -s hebrish-installer.svg "$APPDIR/.DirIcon"
desktop-file-validate "$APPDIR/hebrish-installer.desktop"

# 5. Pack
curl -fsSL -o "$BUILD/appimagetool" "$TOOL_URL"
curl -fsSL -o "$BUILD/runtime" "$RUNTIME_URL"
printf '%s  %s\n' "$TOOL_SHA" "$BUILD/appimagetool" "$RUNTIME_SHA" "$BUILD/runtime" | sha256sum -c --quiet -
chmod +x "$BUILD/appimagetool"
mkdir -p dist
OUT="dist/Hebrish-Installer-x86_64.AppImage"
ARCH=x86_64 "$BUILD/appimagetool" --appimage-extract-and-run --no-appstream --runtime-file "$BUILD/runtime" \
    "$APPDIR" "$OUT" >/dev/null
sha256sum "$OUT" | sed 's|dist/||' > "$OUT.sha256"
echo "Built: $OUT, installer $VERSION ($(du -h "$OUT" | cut -f1))"

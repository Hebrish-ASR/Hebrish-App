#!/bin/sh
# Add the Hebrish APT repository and install Hebrish apps (Ubuntu 26.04, amd64).
#   curl -fsSL https://ppa.hebrish.app/setup.sh | sudo sh
# With no package named and a terminal, it asks which components to install (default: Hebrish and
# its companion ASR Mic Tuner, 2026-11-29); with no terminal it installs both. Name packages to skip the question:
#   curl -fsSL https://ppa.hebrish.app/setup.sh | sudo sh -s hebrish
#   curl -fsSL https://ppa.hebrish.app/setup.sh | sudo sh -s asr-mic-tuner
#   curl -fsSL https://ppa.hebrish.app/setup.sh | sudo sh -s meorav    (the Meorav TTS test app, 2026-11-09)
#   curl -fsSL https://ppa.hebrish.app/setup.sh | sudo sh -s mic-profiler    (Microphone Profiler, 2026-12-08; formerly asr-bench-recorder)
# Source: https://github.com/Hebrish-ASR/Hebrish-App/blob/main/desktop/packaging/apt/setup.sh
set -eu
PKGS="$*"
if [ -z "$PKGS" ]; then
    PKGS="hebrish asr-mic-tuner"
    if [ -r /dev/tty ] && [ -w /dev/tty ] && (: < /dev/tty) 2>/dev/null; then
        cat > /dev/tty <<'ASK'
Which components do you want?
  1) Hebrish and ASR Mic Tuner (recommended: dictation, plus a noise-reduced mic input for it)
  2) Hebrish only (dictation)
  3) ASR Mic Tuner only (microphone tuning and noise reduction for any dictation app)
ASK
        printf 'Choose 1, 2 or 3 [1]: ' > /dev/tty
        read -r ans < /dev/tty || ans=1
        case "${ans:-1}" in
            1) ;;
            2) PKGS=hebrish ;;
            3) PKGS=asr-mic-tuner ;;
            *) echo "Unknown choice: $ans" >&2; exit 1 ;;
        esac
    fi
fi
for p in $PKGS; do
    case "$p" in hebrish|asr-mic-tuner|meorav|asr-bench-recorder|mic-profiler) ;; *) echo "Unknown package: $p (hebrish, asr-mic-tuner, meorav or mic-profiler)" >&2; exit 1 ;; esac
done
FPR=4745D63577C81400DBB743DFDBD1F5A22CA1B27B
KEYRING=/etc/apt/keyrings/hebrish-archive-keyring.gpg
[ "$(id -u)" = 0 ] || { echo "Run as root: curl -fsSL https://ppa.hebrish.app/setup.sh | sudo sh" >&2; exit 1; }
[ "$(dpkg --print-architecture)" = amd64 ] || { echo "Hebrish is packaged for amd64 only." >&2; exit 1; }
. /etc/os-release
if [ "${ID:-}" != ubuntu ] || [ "${VERSION_ID:-}" != 26.04 ]; then
    echo "Warning: the package is built for Ubuntu 26.04; this is ${PRETTY_NAME:-unknown}. apt may refuse it." >&2
fi
command -v curl >/dev/null || { apt-get update -q && apt-get install -y -q curl; }
command -v gpg >/dev/null || apt-get install -y -q gpg
tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
curl -fsSL https://ppa.hebrish.app/hebrish-archive-keyring.gpg -o "$tmp"
gpg --show-keys --with-colons "$tmp" | grep -q "^fpr:*$FPR:" || { echo "Keyring fingerprint mismatch; not installing." >&2; exit 1; }
install -d -m 0755 /etc/apt/keyrings
install -m 0644 "$tmp" "$KEYRING"
# Byte-identical to the conffile the package ships, so installing it raises no conffile prompt.
cat > /etc/apt/sources.list.d/hebrish.sources <<'SRC'
Types: deb
URIs: https://ppa.hebrish.app
Suites: stable
Components: main
Architectures: amd64
Signed-By: /etc/apt/keyrings/hebrish-archive-keyring.gpg
SRC
apt-get update -q
# shellcheck disable=SC2086
apt-get install -y $PKGS
echo "Installed: $PKGS. Start them from the app menu; updates arrive with your normal system updates."

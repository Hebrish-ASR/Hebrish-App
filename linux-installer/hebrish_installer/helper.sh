#!/bin/sh
# Privileged helper of the Hebrish installer (linux-installer/). The GUI runs it once, through pkexec:
#   pkexec /bin/sh <copy of this file> apply install hebrish asr-mic-tuner remove meorav
#   sh helper.sh check install hebrish        (validates only; no root, changes nothing: --selftest)
# "install" names are installed or updated, "remove" names are removed (apt-get remove; config kept).
#
# It does not know the repository's address or key: installs go through setup.sh, the same script
# as `curl -fsSL .../apt/setup.sh | sudo sh` (desktop/packaging/apt/setup.sh, copied beside this
# file when the AppImage is built). setup.sh checks the key fingerprint, writes the keyring
# (/etc/apt/keyrings/hebrish-archive-keyring.gpg) and /etc/apt/sources.list.d/hebrish.sources, runs
# apt-get update and installs. Nothing else on the system is touched.
#
# For the GUI's progress bar, apt's machine-readable status (dlstatus:/pmstatus: lines) goes to
# stdout via APT_CONFIG (read before the system's own config, which still applies).
set -eu
ALLOWED="hebrish asr-mic-tuner meorav"
usage() { echo "usage: helper.sh check|apply [install NAME...] [remove NAME...]" >&2; exit 2; }

action=${1:-}
case "$action" in check|apply) shift ;; *) usage ;; esac
INSTALL=""; REMOVE=""; mode=""
for arg in "$@"; do
    case "$arg" in
        install|remove) mode=$arg; continue ;;
    esac
    case " $ALLOWED " in *" $arg "*) ;; *) echo "Unknown package: $arg (allowed: $ALLOWED)" >&2; exit 2 ;; esac
    case "$mode" in
        install) INSTALL="$INSTALL $arg" ;;
        remove) REMOVE="$REMOVE $arg" ;;
        *) usage ;;
    esac
done
[ -n "$INSTALL$REMOVE" ] || usage
for p in $INSTALL; do
    case " $REMOVE " in *" $p "*) echo "Both install and remove: $p" >&2; exit 2 ;; esac
done

if [ "$action" = check ]; then
    echo "ok: install:${INSTALL:- none} remove:${REMOVE:- none}"
    exit 0
fi
[ "$(id -u)" = 0 ] || { echo "The helper must run as root (through pkexec)." >&2; exit 1; }

HERE=$(dirname "$(readlink -f "$0")")
[ -r "$HERE/setup.sh" ] || { echo "setup.sh is missing beside the helper." >&2; exit 1; }
CONF=$(mktemp)
trap 'rm -f "$CONF"' EXIT
cat > "$CONF" <<'APTCONF'
APT::Status-Fd "3";
DPkg::Lock::Timeout "20";
Dpkg::Use-Pty "0";
Dpkg::Options { "--force-confdef"; "--force-confold"; };
APTCONF
chmod 0644 "$CONF"
export APT_CONFIG="$CONF" DEBIAN_FRONTEND=noninteractive
exec 3>&1

if [ -n "$INSTALL" ]; then
    echo "@@ step install$INSTALL"
    # shellcheck disable=SC2086
    sh "$HERE/setup.sh" $INSTALL
fi
if [ -n "$REMOVE" ]; then
    echo "@@ step remove$REMOVE"
    # shellcheck disable=SC2086
    apt-get remove -y $REMOVE
fi
echo "@@ done"

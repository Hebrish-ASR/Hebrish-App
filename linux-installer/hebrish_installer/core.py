"""Logic of the Hebrish installer that needs no Qt: the component list, the system check,
installed and available versions, the progress of an apt run and the meaning of its errors.

Everything here is read-only. The only thing that changes the system is helper.sh, run through
pkexec by the GUI (ui.py). Tests: linux-installer/tests/test_core.py (plain unittest).
"""
from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
ASSETS = PKG_DIR / "assets"
HELPER = PKG_DIR / "helper.sh"
UBUNTU_VERSION = "26.04"
UBUNTU_CODENAME = "resolute"      # what 26.04-based distributions carry as UBUNTU_CODENAME
ARCH = "amd64"
APPIMAGE_URL = "https://hebrish.app/download#appimage"

# Variables an AppImage runtime (or a Python launcher) sets that must not reach the apps we start:
# Hebrish reads $APPIMAGE/$APPDIR to decide how it was installed, and PYTHON* would point the
# system python3 at the installer's bundled packages.
_CHILD_ENV_DROP = ("APPDIR", "APPIMAGE", "ARGV0", "OWD", "PYTHONPATH", "PYTHONHOME",
                   "PYTHONNOUSERSITE", "PYTHONSAFEPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH")


# ---------------------------------------------------------------- components

@dataclass
class Component:
    id: str
    name: str
    summary: str
    icon: str
    default: bool
    experimental: bool
    launch: str
    installed: str | None = None      # version dpkg has, or None
    available: str | None = None      # newest version in the repository, or None (unknown)

    @property
    def icon_path(self) -> Path:
        return ASSETS / self.icon

    @property
    def update_available(self) -> bool:
        return bool(self.installed and self.available
                    and compare_versions(self.available, self.installed) > 0)


_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]+$")


def load_components(path: Path | None = None) -> list[Component]:
    data = json.loads((path or PKG_DIR / "components.json").read_text(encoding="utf-8"))
    if data.get("schema") != 1:
        raise ValueError(f"components.json: unknown schema {data.get('schema')!r}")
    out, seen = [], set()
    for row in data["components"]:
        c = Component(id=row["id"], name=row["name"], summary=row["summary"], icon=row["icon"],
                      default=bool(row.get("default")), experimental=bool(row.get("experimental")),
                      launch=row.get("launch", row["id"]))
        if not _NAME_RE.match(c.id) or c.id in seen:
            raise ValueError(f"components.json: bad or repeated package name {c.id!r}")
        seen.add(c.id)
        out.append(c)
    return out


# ---------------------------------------------------------------- apt files (single source)

def apt_dir() -> Path:
    """Where setup.sh and hebrish.sources are: copied into the package by build-appimage.sh, or,
    running from a checkout, desktop/packaging/apt itself. Never a copy kept in git."""
    for d in (PKG_DIR / "apt", PKG_DIR.parent.parent / "desktop" / "packaging" / "apt"):
        if (d / "setup.sh").is_file() and (d / "hebrish.sources").is_file():
            return d
    raise FileNotFoundError("setup.sh and hebrish.sources not found (build-appimage.sh copies them)")


def parse_sources(text: str) -> dict[str, str]:
    """The first stanza of a deb822 .sources file, as a dict."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            if out:
                break
            continue
        if line.startswith("#") or line[0] in " \t" or ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = v.strip()
    return out


def repo_info(text: str | None = None) -> dict[str, str]:
    """URI, suite, component, architecture and keyring path, read from hebrish.sources."""
    s = parse_sources(text if text is not None else (apt_dir() / "hebrish.sources").read_text())
    uri = s["URIs"].split()[0].rstrip("/")
    return {"uri": uri, "suite": s.get("Suites", "stable").split()[0],
            "component": s.get("Components", "main").split()[0],
            "arch": s.get("Architectures", ARCH).split()[0], "signed_by": s.get("Signed-By", "")}


def fingerprint(setup_text: str | None = None) -> str | None:
    text = setup_text if setup_text is not None else (apt_dir() / "setup.sh").read_text()
    m = re.search(r"^FPR=([0-9A-F]{40})\s*$", text, re.M)
    return m.group(1) if m else None


def setup_allowed(setup_text: str) -> set[str]:
    """The package names setup.sh's own allow-list accepts (its `case "$p" in a|b|c)` line)."""
    m = re.search(r'case "\$p" in ([a-z0-9|+.-]+)\)', setup_text)
    return set(m.group(1).split("|")) if m else set()


def helper_allowed(helper_text: str | None = None) -> set[str]:
    text = helper_text if helper_text is not None else HELPER.read_text()
    m = re.search(r'^ALLOWED="([^"]*)"', text, re.M)
    return set(m.group(1).split()) if m else set()


# ---------------------------------------------------------------- Debian versions

def _order(c: str) -> int:
    if c == "~":
        return -1
    if c.isdigit():
        return 0
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a: str, b: str) -> int:
    """dpkg's verrevcmp for an upstream version or a revision."""
    i = j = 0
    while i < len(a) or j < len(b):
        first_diff = 0
        while (i < len(a) and not a[i].isdigit()) or (j < len(b) and not b[j].isdigit()):
            ac = _order(a[i]) if i < len(a) else 0
            bc = _order(b[j]) if j < len(b) else 0
            if ac != bc:
                return -1 if ac < bc else 1
            i += 1
            j += 1
        while i < len(a) and a[i] == "0":
            i += 1
        while j < len(b) and b[j] == "0":
            j += 1
        while i < len(a) and a[i].isdigit() and j < len(b) and b[j].isdigit():
            if not first_diff:
                first_diff = ord(a[i]) - ord(b[j])
            i += 1
            j += 1
        if i < len(a) and a[i].isdigit():
            return 1
        if j < len(b) and b[j].isdigit():
            return -1
        if first_diff:
            return -1 if first_diff < 0 else 1
    return 0


def _split(v: str) -> tuple[int, str, str]:
    epoch = 0
    if ":" in v:
        e, v = v.split(":", 1)
        epoch = int(e or 0)
    up, _, rev = v.rpartition("-") if "-" in v else (v, "", "")
    return epoch, up, rev


def compare_versions(a: str, b: str) -> int:
    """-1, 0 or 1, as `dpkg --compare-versions` orders Debian versions."""
    ea, ua, ra = _split(a)
    eb, ub, rb = _split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)


def display_version(v: str | None) -> str:
    """1.051-1 -> 1.051 (the Debian revision means nothing to a user)."""
    if not v:
        return ""
    v = v.split(":", 1)[-1]
    return re.sub(r"-\d+$", "", v)


# ---------------------------------------------------------------- the system

@dataclass
class SystemCheck:
    ok: bool                  # may install at all
    warning: str = ""         # shown, but the user may continue
    error: str = ""           # blocks installing
    pretty: str = ""
    details: dict = field(default_factory=dict)


def read_os_release(text: str | None = None) -> dict[str, str]:
    if text is None:
        for p in ("/etc/os-release", "/usr/lib/os-release"):
            try:
                text = Path(p).read_text()
                break
            except OSError:
                continue
        else:
            text = ""
    out = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def check_system(os_release: dict[str, str], arch: str | None, have_apt: bool,
                 have_pkexec: bool) -> SystemCheck:
    pretty = os_release.get("PRETTY_NAME") or os_release.get("NAME") or "this system"
    details = {"os": pretty, "id": os_release.get("ID", ""), "version": os_release.get("VERSION_ID", ""),
               "ubuntu_codename": os_release.get("UBUNTU_CODENAME", ""), "arch": arch or "unknown"}
    other = (f"For other Linux systems, the Hebrish AppImage runs without installing: {APPIMAGE_URL}")
    if not have_apt:
        return SystemCheck(False, error="This installer is for Ubuntu, and this system has no Ubuntu "
                           f"package manager. {other}", pretty=pretty, details=details)
    if arch != ARCH:
        return SystemCheck(False, error=f"Hebrish's packages are for 64-bit Intel and AMD computers "
                           f"(amd64); this one is {arch or 'unknown'}.", pretty=pretty, details=details)
    if not have_pkexec:
        return SystemCheck(False, error="pkexec is missing, so the installer can't ask for your "
                           "password. Install the package \"pkexec\" and open the installer again.",
                           pretty=pretty, details=details)
    if os_release.get("ID") == "ubuntu" and os_release.get("VERSION_ID") == UBUNTU_VERSION:
        return SystemCheck(True, pretty=pretty, details=details)
    if os_release.get("UBUNTU_CODENAME") == UBUNTU_CODENAME:
        return SystemCheck(True, warning=f"{pretty} is based on Ubuntu {UBUNTU_VERSION}, which Hebrish "
                           "is built for. It should work, but it is only tested on Ubuntu itself.",
                           pretty=pretty, details=details)
    return SystemCheck(False, error=f"Hebrish's packages are built for Ubuntu {UBUNTU_VERSION}, and "
                       f"this is {pretty}. {other}", pretty=pretty, details=details)


def probe_system() -> SystemCheck:
    arch = None
    if shutil.which("dpkg"):
        try:
            arch = subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True,
                                  timeout=10).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            arch = None
    return check_system(read_os_release(), arch, bool(shutil.which("apt-get") and shutil.which("dpkg")),
                        bool(shutil.which("pkexec")))


def parse_dpkg_query(out: str) -> dict[str, str]:
    """Lines of `dpkg-query -W -f '${Package}\\t${db:Status-Abbrev}\\t${Version}\\n'`: installed
    packages only (status ii, or iU/iF half-configured, which still have files)."""
    res = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[1].startswith("i") and parts[2]:
            res[parts[0]] = parts[2]
    return res


def installed_versions(names: list[str]) -> dict[str, str]:
    if not shutil.which("dpkg-query"):
        return {}
    try:
        p = subprocess.run(["dpkg-query", "-W", "-f", "${Package}\t${db:Status-Abbrev}\t${Version}\n", *names],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return {}
    return parse_dpkg_query(p.stdout)       # exit 1 just means one isn't known


def parse_packages_index(text: str) -> dict[str, str]:
    """Newest version of each package in an APT Packages index (the pool keeps three)."""
    best: dict[str, str] = {}
    for stanza in re.split(r"\n\s*\n", text):
        pkg = ver = None
        for line in stanza.splitlines():
            if line.startswith("Package:"):
                pkg = line.split(":", 1)[1].strip()
            elif line.startswith("Version:"):
                ver = line.split(":", 1)[1].strip()
        if pkg and ver and (pkg not in best or compare_versions(ver, best[pkg]) > 0):
            best[pkg] = ver
    return best


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats().get("x509_ca"):
        # A bundled (relocated) Python may not know where this distribution keeps its CA list
        for f in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                  "/etc/ssl/cert.pem"):
            if os.path.isfile(f):
                ctx.load_verify_locations(cafile=f)
                break
    return ctx


def fetch_available(info: dict[str, str] | None = None, timeout: float = 15) -> dict[str, str]:
    """Newest version per package in the Hebrish repository, read over HTTPS (display only: apt
    itself verifies the signed index when installing). Raises OSError when offline."""
    info = info or repo_info()
    base = f"{info['uri']}/dists/{info['suite']}/{info['component']}/binary-{info['arch']}/Packages"
    ctx = _ssl_context()
    last: Exception | None = None
    for url, gz in ((base + ".gz", True), (base, False)):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hebrish-installer"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                data = r.read()
            text = (gzip.decompress(data) if gz else data).decode("utf-8", "replace")
            return parse_packages_index(text)
        except (OSError, ValueError, EOFError) as e:      # URLError is an OSError
            last = e
    raise OSError(f"Could not read the Hebrish repository: {last}")


# ---------------------------------------------------------------- the plan and the helper

def plan_args(install: list[str], remove: list[str]) -> list[str]:
    args = ["apply"]
    if install:
        args += ["install", *install]
    if remove:
        args += ["remove", *remove]
    return args


def stage_helper() -> Path:
    """Copy helper.sh and setup.sh to a private temp dir and return the helper's path. pkexec's
    root process can't read an AppImage's FUSE mount (it is mounted for this user only), so it
    runs these copies."""
    d = Path(tempfile.mkdtemp(prefix="hebrish-installer-"))
    os.chmod(d, 0o700)
    for src in (HELPER, apt_dir() / "setup.sh"):
        dst = d / src.name
        shutil.copyfile(src, dst)
        os.chmod(dst, 0o600)
    return d / "helper.sh"


def pkexec_command(helper: Path, install: list[str], remove: list[str]) -> list[str]:
    return ["pkexec", "/bin/sh", str(helper), *plan_args(install, remove)]


def child_env(env: dict[str, str] | None = None) -> dict[str, str]:
    e = dict(os.environ if env is None else env)
    for k in _CHILD_ENV_DROP:
        e.pop(k, None)
    return e


# ---------------------------------------------------------------- progress and errors

class Progress:
    """Turns the helper's output into a 0-100 value that only moves forward:
    preparing (key, sources) 0-10, reading the package lists 10-25, downloading 25-50,
    unpacking and setting up 50-100. dlstatus/pmstatus lines are apt's Status-Fd output."""

    def __init__(self) -> None:
        self.value = 0
        self.label = "Getting ready"
        self._phase = "prepare"

    def _set(self, v: float, label: str | None = None) -> None:
        v = int(max(0, min(100, v)))
        if v >= self.value:
            self.value = v
            if label:
                self.label = label

    def feed(self, line: str) -> bool:
        """Returns True when the line is machine status that the log can hide."""
        line = line.rstrip("\n")
        if line.startswith("dlstatus:") or line.startswith("pmstatus:"):
            parts = line.split(":", 3)
            try:
                pct = float(parts[2])
            except (IndexError, ValueError):
                return True
            if line.startswith("dlstatus:"):
                if self._phase in ("prepare", "update"):
                    self._phase = "update"
                    self._set(10 + 0.15 * pct, "Checking for the latest versions")
                else:
                    self._set(25 + 0.25 * pct, "Downloading")
            else:
                self._phase = "dpkg"
                self._set(50 + 0.5 * pct, "Installing" if "remov" not in parts[-1].lower() else "Removing")
            return True
        if line.startswith("@@ "):
            if line.startswith("@@ step remove") and self._phase == "prepare":
                self._set(50, "Removing")
            elif line == "@@ done":
                self._set(100, "Done")
            return True
        if line.startswith("Reading package lists") and self._phase == "update":
            self._phase = "resolve"
            self._set(25, "Getting the apps")
        elif line.startswith(("Get:", "Hit:")) and self._phase == "prepare":
            self._set(10, "Checking for the latest versions")
        return False


LOCK_PATTERNS = ("Could not get lock", "Unable to acquire the dpkg frontend lock", "Unable to lock",
                 "is held by process", "Waiting for cache lock")
NET_PATTERNS = ("Could not resolve", "Temporary failure resolving", "Failed to connect",
                "Connection timed out", "Network is unreachable", "curl: (6)", "curl: (7)",
                "curl: (28)", "curl: (35)", "Failed to fetch")


@dataclass
class Outcome:
    kind: str           # ok | cancelled | lock | network | failed
    message: str
    retry: bool


def classify(exit_code: int, log: str) -> Outcome:
    if exit_code == 0:
        return Outcome("ok", "Done.", False)
    if exit_code in (126, 127) and "@@ step" not in log:
        # pkexec: 126 = the password dialog was dismissed, 127 = not authorised
        return Outcome("cancelled", "Nothing was changed: the password request was cancelled. "
                       "Press Try again when you're ready.", True)
    if any(p in log for p in LOCK_PATTERNS):
        return Outcome("lock", "Another program is installing or updating software right now "
                       "(often Software Updater). Wait for it to finish, then press Try again.", True)
    if any(p in log for p in NET_PATTERNS):
        return Outcome("network", "The download failed. Check your internet connection, then "
                       "press Try again.", True)
    if "fingerprint mismatch" in log:
        return Outcome("failed", "The Hebrish signing key didn't match, so nothing was installed. "
                       "Please report this at hebrish.app/contact.", False)
    return Outcome("failed", f"Something went wrong (exit code {exit_code}). Open Details to see "
                   "what happened; Try again often helps.", True)


def parse_json_message(out: str) -> dict | None:
    """The last JSON object printed (asr-mic-tuner --asr-mic-on prints one line)."""
    for line in reversed(out.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                v = json.loads(line)
                return v if isinstance(v, dict) else None
            except ValueError:
                continue
    return None

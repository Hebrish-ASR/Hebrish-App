"""Microphones by identity, and the order to use them in (R-2026-10-25-2, Daniel 2026-10-25: "the
app stores ... microphones it's seen, vendor ID, product ID; the user can assign each a nickname
... and then ... input microphone preference ... the order to use upon which are available").

Every input the app sees is remembered in config `mics` under a stable key, with the user's alias
and mic type. With the Microphone setting on "Preferred order" (config `audio_device` ==
PREFERRED), each take opens the first mic in `mic_order` that is connected, else the system
default. The list is read again at every take, so plugging a headset in between takes is enough.

Linux: the sound server's sources (`pactl -f json list sources`) give vendor and product id,
serial and bus; the key is `<bus>:<vendor>:<product>:<serial>` (Bluetooth: `bluetooth:<address>`),
so a mic keeps its key across USB ports and card profiles. PortAudio opens it by the source name,
which its PulseAudio host API lists as a device; without that host API, by the ALSA card
(`(hw:<card>,<device>)`). Elsewhere (Windows, or no pactl), the key is `name:<device name>`: no
ids, and a renamed device counts as a new mic.

Blocked mics (2026-11-28, Daniel: "the ability for the user to blacklist a microphone and set their
default preferred microphone"): an entry with `blocked: true` is never picked by Preferred order,
is left out of the mic boxes and the tray menu, and when the system default is a blocked mic the take
uses the first unblocked connected mic in `mic_order` instead. A mic chosen by name is still
opened (blocking the chosen one switches the setting to Preferred order). The default mic is the
first in `mic_order`: "Make default" moves it there and turns Preferred order on."""

import json
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass

import sounddevice as sd

PREFERRED = "@preferred"           # config audio_device / tm_audio_device: use mic_order
# Mic types, a label for the user (Daniel listed internal, shotgun, wireless headset, dynamic and
# lav). Nothing in the app depends on the type yet.
TYPES = [("", "Not set"), ("internal", "Built-in"), ("headset", "Headset"),
         ("wireless-headset", "Wireless headset"), ("earbuds", "Earbuds"), ("usb-desk", "USB desk mic"),
         ("condenser", "Condenser"), ("dynamic", "Dynamic"), ("shotgun", "Shotgun"),
         ("lavalier", "Lav (lavalier)"), ("wireless-lav", "Wireless lav"), ("handheld", "Handheld"),
         ("boundary", "Boundary / conference"), ("webcam", "Webcam"), ("interface", "Audio interface"),
         ("other", "Other")]
_KEEP = ("label", "device", "vendor_id", "product_id", "serial", "bus")


@dataclass
class Mic:
    key: str
    device: str             # the sounddevice name to open it with; "" = can't be opened by name
    label: str              # what the system calls it
    vendor_id: str = ""     # USB/PCI ids, lower-case hex without 0x
    product_id: str = ""
    serial: str = ""
    bus: str = ""           # usb | pci | bluetooth | ...
    type_guess: str = ""    # a TYPES key, from the bus and form factor
    source: str = ""        # the sound server's source name (Linux), to match the system default
    volume: str = ""        # the sound server's input volume, e.g. "20%" ("" = unknown)


def _hex(v) -> str:
    return str(v or "").lower().removeprefix("0x")


def _guess(props: dict) -> str:
    form, bus = props.get("device.form_factor") or "", props.get("device.bus") or ""
    if bus == "bluetooth":
        return "wireless-headset"
    if form in ("headset", "headphone", "handset"):
        return "headset"
    if form == "webcam":
        return "webcam"
    if form == "internal" or bus in ("pci", "platform"):
        return "internal"
    return ""


def _pactl_sources() -> list[dict] | None:
    if not (sys.platform.startswith("linux") and shutil.which("pactl")):
        return None
    try:
        out = subprocess.run(["pactl", "-f", "json", "list", "sources"], capture_output=True,
                             text=True, timeout=2).stdout
        return json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def input_names() -> list[str]:
    seen, out = set(), []
    for d in sd.query_devices():
        if d["max_input_channels"] > 0 and d["name"] not in seen:
            seen.add(d["name"])
            out.append(d["name"])
    return out


def _from_sources(sources: list[dict], names: list[str]) -> list[Mic]:
    mics = []
    for s in sources:
        p = s.get("properties") or {}
        if p.get("device.class") == "monitor" or s.get("name", "").endswith(".monitor"):
            continue
        name, bus = s.get("name", ""), p.get("device.bus") or ""
        vid, pid, serial = _hex(p.get("device.vendor.id")), _hex(p.get("device.product.id")), p.get("device.serial") or ""
        if p.get("api.bluez5.address"):
            key = f"bluetooth:{p['api.bluez5.address'].lower()}"
        elif vid and pid:
            key = f"{bus or 'dev'}:{vid}:{pid}:{serial}"
        else:
            key = f"name:{name}"
        device = name if name in names else ""
        if not device and p.get("alsa.card") is not None:
            hw = f"(hw:{p['alsa.card']},{p.get('alsa.device', 0)})"
            device = next((n for n in names if hw in n), "")
        vol = next(iter((s.get("volume") or {}).values()), {})
        mics.append(Mic(key, device, s.get("description") or p.get("device.product.name") or name,
                        vid, pid, serial, bus, _guess(p), name,
                        vol.get("value_percent", "") if isinstance(vol, dict) else ""))
    return mics


_VIRTUAL = {"default", "pipewire", "pulse", "sysdefault", "Default Source", "dmix", "dsnoop"}


def list_mics() -> list[Mic]:
    """The microphones connected now. Re-reads the device list (refresh), so a mic plugged in
    since the app started is found."""
    refresh()
    names = input_names()
    sources = _pactl_sources()
    if sources is not None:
        return _from_sources(sources, names)
    return [Mic(f"name:{n}", n, n) for n in names if n not in _VIRTUAL]


# Streams open right now (Recorder, TapeRecorder): PortAudio can only be re-initialised without one.
OPEN: set = set()


def refresh():
    """Re-initialise PortAudio so its device list includes mics plugged in since it started
    (sounddevice's documented way). Skipped while a stream is open."""
    if OPEN:
        return
    try:
        sd._terminate()
        sd._initialize()
    except Exception:
        pass


def remember(known: dict, mics: list[Mic], now: float | None = None) -> bool:
    """Add newly seen mics to config `mics` (in place) and refresh what the system says about
    known ones; last_seen is a date, so a take doesn't rewrite the config every time. True if
    anything changed."""
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    changed = False
    for m in mics:
        e = known.get(m.key)
        if e is None:
            known[m.key] = e = {"alias": "", "type": m.type_guess, "first_seen": day}
            changed = True
        fresh = {k: v for k, v in asdict(m).items() if k in _KEEP}
        fresh["last_seen"] = day
        if any(e.get(k) != v for k, v in fresh.items()):
            e.update(fresh)
            changed = True
    return changed


def ordered(known: dict, order: list[str]) -> list[str]:
    """Every known key, in the user's order first, then the rest as first seen."""
    head = [k for k in order if k in known]
    return head + [k for k in known if k not in head]


def blocked(known: dict, key: str) -> bool:
    return bool(known.get(key, {}).get("blocked"))


def pick(order: list[str], mics: list[Mic], known: dict | None = None) -> Mic | None:
    """The first mic in order that is connected, can be opened and isn't blocked in `known`."""
    here = {m.key: m for m in mics if m.device and not blocked(known or {}, m.key)}
    return next((here[k] for k in order if k in here), None)


def _default_source() -> str:
    if not (sys.platform.startswith("linux") and shutil.which("pactl")):
        return ""
    try:
        return subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True,
                              timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def default_key(found: list[Mic]) -> str:
    """The key of the mic the system default opens now, "" if it can't be told."""
    src = _default_source()
    if src:
        return next((m.key for m in found if m.source == src), "")
    try:
        dev = sd.query_devices(kind="input")["name"]
    except Exception:
        return ""
    return next((m.key for m in found if m.device == dev), "")


def set_default(cfg, key: str):
    """Make `key` the default mic: first in the order, unblocked, Preferred order on."""
    known = cfg["mics"]
    if known.get(key, {}).pop("blocked", None) is not None:
        cfg.set("mics", known)
    cfg.set("mic_order", [key] + [k for k in ordered(known, cfg["mic_order"]) if k != key])
    cfg.set("audio_device", PREFERRED)


def set_blocked(cfg, key: str, on: bool):
    """Block or unblock a known mic. Blocking the mic a setting names switches that setting to
    Preferred order, so the block takes effect."""
    known = cfg["mics"]
    if key not in known:
        return
    if on:
        known[key]["blocked"] = True
    else:
        known[key].pop("blocked", None)
    cfg.set("mics", known)
    dev = known[key].get("device")
    for setting in ("audio_device", "tm_audio_device"):
        if on and dev and cfg.get(setting) == dev:
            cfg.set(setting, PREFERRED)


# ASR Mic (2026-11-29, Daniel: the laptop's internal mic in a noisy room, and the companion app
# ASR Mic Tuner, Hebrish-ASR/ASR-Mic-Tuner, publishes a noise-reduced copy of the mic as its own input).
# Hebrish opens it like any mic (by source name, PortAudio's PulseAudio host API); these helpers only
# find it and ask the Tuner to create it. Its CLI: --asr-mic-on [--noise off|light|strong], JSON out.
ASR_MIC_SOURCE = "asr-mic-tuner.asr-mic"
TUNER = "asr-mic-tuner"
TUNER_URL = "https://github.com/Hebrish-ASR/ASR-Mic-Tuner"


def tuner_installed() -> bool:
    return bool(sys.platform.startswith("linux") and shutil.which(TUNER))


def asr_mic(found: list[Mic]) -> Mic | None:
    return next((m for m in found if m.source == ASR_MIC_SOURCE and m.device), None)


def asr_mic_on_cmd(noise: str = "light") -> list[str]:
    """The Tuner command that creates ASR Mic with a denoiser over the bound chain."""
    return [TUNER, "--asr-mic-on", "--noise", noise]


def asr_mic_advice(cfg, found: list[Mic], setting: str = "audio_device") -> str:
    """Why dictation isn't on ASR Mic although ASR Mic is running (2026-12-02: the saved mic was the raw
    internal mic at 20% volume, so every take bypassed the Tuner's clean-up and auto gain, silently, all
    day). "" when ASR Mic is in use, or when there is no ASR Mic to recommend."""
    asr = asr_mic(found)
    if asr is None:
        return ""
    dev, known = cfg[setting], cfg.get("mics", {})
    if dev == asr.device:
        return ""
    if dev == PREFERRED:
        m = pick(ordered(known, cfg["mic_order"]), found, known)
        if m and m.key == asr.key:
            return ""
        what = name(known.get(m.key, {"label": m.label})) if m else "the system default"
        return f"Preferred order picks {what}, not ASR Mic."
    if not dev:
        return "" if default_key(found) == asr.key else "System default is the raw microphone, not ASR Mic."
    here = next((m for m in found if m.device == dev), None)
    if here is None:
        return f"The saved microphone ({dev}) isn't connected."
    return (f"{name(known.get(here.key, {'label': here.label}))} is the raw microphone: it bypasses "
            "ASR Mic's clean-up and auto gain.")


def use_asr_mic(cfg, setting: str = "audio_device") -> dict:
    """Point a mic setting at ASR Mic (tray, Dictate tab, `hebrish --use-asr-mic`, the Tuner's
    "Use in Hebrish"). Unblocks it if it was blocked. JSON-ready result."""
    found = list_mics()
    known = cfg.get("mics", {})
    if remember(known, found):
        cfg.set("mics", known)
    asr = asr_mic(found)
    if asr is None:
        hint = ("turn it on in ASR Mic Tuner (asr-mic-tuner --asr-mic-on)" if tuner_installed()
                else f"install ASR Mic Tuner ({TUNER_URL})")
        return {"ok": False, "device": cfg[setting], "message": f"ASR Mic isn't running: {hint}."}
    if known.get(asr.key, {}).pop("blocked", None) is not None:
        cfg.set("mics", known)
    if cfg[setting] != asr.device:
        cfg.set(setting, asr.device)
    return {"ok": True, "device": asr.device, "message": "Hebrish now dictates from ASR Mic."}


def name(entry: dict) -> str:
    """How a known mic is shown: its alias, else what the system calls it."""
    return entry.get("alias") or entry.get("label") or "Microphone"


def resolve(cfg, setting: str = "audio_device") -> tuple[str, str]:
    """(device to open, how to name it) for a mic setting: "" (system default), PREFERRED, or a
    device name. PREFERRED also records the mics it sees in cfg["mics"]. With "" and a blocked
    mic as the system default, the first unblocked connected mic in the order is used."""
    dev = cfg[setting]
    known = cfg.get("mics", {})
    if dev and dev != PREFERRED:
        return dev, dev
    if not dev and not any(e.get("blocked") for e in known.values()):
        return "", ""                    # no blocks: nothing to check, no device scan per take
    found = list_mics()
    if remember(known, found):
        cfg.set("mics", known)
    if not dev and not blocked(known, default_key(found)):
        return "", ""
    m = pick(ordered(known, cfg["mic_order"]), found, known)
    return (m.device, name(known[m.key])) if m else ("", "")

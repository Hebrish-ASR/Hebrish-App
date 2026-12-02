"""R-2026-10-25-2 (Daniel, 2026-10-25): remembered microphones with an alias and a type, used in
a preferred order when connected. pactl output and PortAudio names are faked: nothing opens a mic."""

import os

import pytest

from hebrish import mics

# The shape of `pactl -f json list sources` (PipeWire 1.4, Ubuntu 26.04), trimmed to what is read.
JABRA = {"name": "alsa_input.usb-GN_Audio_A_S_Jabra_EVOLVE_30_II_00034A1A775E08-00.mono-fallback",
         "description": "Jabra EVOLVE 30 II Mono",
         "properties": {"device.vendor.id": "0x0b0e", "device.product.id": "0x0314",
                        "device.serial": "GN_Audio_A_S_Jabra_EVOLVE_30_II_00034A1A775E08", "device.bus": "usb",
                        "device.class": "sound", "alsa.card": "2", "alsa.device": "0"}}
LAPTOP = {"name": "alsa_input.pci-0000_04_00.6.analog-stereo", "description": "Laptop internal mic",
          "properties": {"device.vendor.id": "0x1022", "device.product.id": "0x15e3", "device.bus": "pci",
                         "device.class": "sound", "alsa.card": "1", "alsa.device": "0"}}
MONITOR = {"name": "alsa_output.pci-0000_04_00.6.analog-stereo.monitor", "description": "Monitor of Ryzen",
           "properties": {"device.class": "monitor", "device.bus": "pci"}}
BT = {"name": "bluez_input.AA_BB_CC_DD_EE_FF.0", "description": "WH-1000XM4",
      "properties": {"api.bluez5.address": "AA:BB:CC:DD:EE:FF", "device.bus": "bluetooth"}}
NAMES = [JABRA["name"], LAPTOP["name"], MONITOR["name"], BT["name"], "default", "pulse"]


def test_sources_become_mics_by_identity():
    got = {m.key: m for m in mics._from_sources([JABRA, LAPTOP, MONITOR, BT], NAMES)}
    assert set(got) == {"usb:0b0e:0314:GN_Audio_A_S_Jabra_EVOLVE_30_II_00034A1A775E08",
                        "pci:1022:15e3:", "bluetooth:aa:bb:cc:dd:ee:ff"}      # no monitor
    j = got["usb:0b0e:0314:GN_Audio_A_S_Jabra_EVOLVE_30_II_00034A1A775E08"]
    assert (j.device, j.label, j.vendor_id, j.product_id, j.bus) == (JABRA["name"], "Jabra EVOLVE 30 II Mono",
                                                                    "0b0e", "0314", "usb")
    assert got["pci:1022:15e3:"].type_guess == "internal"
    assert got["bluetooth:aa:bb:cc:dd:ee:ff"].type_guess == "wireless-headset"


def test_alsa_only_portaudio_opens_by_card():
    # PortAudio without its PulseAudio host API lists "<card>: <pcm> (hw:N,M)" names
    m, = mics._from_sources([JABRA], ["Jabra EVOLVE 30 II: USB Audio (hw:2,0)", "HD-Audio (hw:1,0)"])
    assert m.device == "Jabra EVOLVE 30 II: USB Audio (hw:2,0)"


def test_remember_keeps_alias_and_type():
    known = {}
    found = mics._from_sources([JABRA, LAPTOP], NAMES)
    assert mics.remember(known, found, now=0)
    key = found[0].key
    known[key].update(alias="Desk headset", type="headset")
    assert not mics.remember(known, found, now=0)                 # same day, nothing new
    assert mics.remember(known, found, now=86400 * 3)             # a later day: last_seen moves
    assert known[key]["alias"] == "Desk headset" and known[key]["type"] == "headset"
    assert known[key]["first_seen"] == "1970-01-01"


def test_pick_follows_the_order_and_skips_what_is_gone():
    found = mics._from_sources([JABRA, LAPTOP, BT], NAMES)
    keys = [m.key for m in found]
    order = [keys[2], keys[0], keys[1]]
    assert mics.pick(order, found).key == keys[2]
    assert mics.pick(order, found[:2]).key == keys[0]              # Bluetooth headset off
    assert mics.pick(order, []) is None
    assert mics.ordered({k: {} for k in keys}, [keys[1]]) == [keys[1], keys[0], keys[2]]


class Cfg(dict):
    def set(self, k, v):
        self[k] = v


def test_resolve(monkeypatch):
    found = mics._from_sources([JABRA, LAPTOP], NAMES)
    monkeypatch.setattr(mics, "list_mics", lambda: found)
    cfg = Cfg(audio_device=mics.PREFERRED, mics={}, mic_order=[found[1].key, found[0].key])
    assert mics.resolve(cfg) == (LAPTOP["name"], "Laptop internal mic")
    assert set(cfg["mics"]) == {found[0].key, found[1].key}       # seen, so remembered
    cfg["mics"][found[0].key]["alias"] = "Jabra"
    cfg["mic_order"] = [found[0].key]
    assert mics.resolve(cfg) == (JABRA["name"], "Jabra")
    monkeypatch.setattr(mics, "list_mics", lambda: [])
    assert mics.resolve(cfg) == ("", "")                          # nothing connected: system default
    cfg["audio_device"] = "some device"
    assert mics.resolve(cfg) == ("some device", "some device")


def test_refresh_waits_for_open_streams(monkeypatch):
    calls = []
    monkeypatch.setattr(mics.sd, "_terminate", lambda: calls.append("t"))
    monkeypatch.setattr(mics.sd, "_initialize", lambda: calls.append("i"))
    mics.OPEN.add("stream")
    try:
        mics.refresh()
        assert calls == []
    finally:
        mics.OPEN.discard("stream")
    mics.refresh()
    assert calls == ["t", "i"]


def test_settings_card_orders_names_and_switches(monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hebrish.ui.mics import MicsCard, in_use
    found = mics._from_sources([JABRA, LAPTOP], NAMES)
    monkeypatch.setattr(mics, "list_mics", lambda: found)
    cfg = Cfg(audio_device="", mics={}, mic_order=[])
    changed = []
    card = MicsCard(cfg, lambda: changed.append(1))
    assert card.table.rowCount() == 2 and card.table.item(0, 4).text() == "Connected"
    card.table.item(1, 1).setText("Built-in")                      # alias for the laptop mic
    assert cfg["mics"][found[1].key]["alias"] == "Built-in"
    card.table.selectRow(1)
    card._move(-1)
    assert cfg["mic_order"] == [found[1].key, found[0].key]
    card.table.cellWidget(1, 2).setCurrentIndex(card.table.cellWidget(1, 2).findData("headset"))
    assert cfg["mics"][found[0].key]["type"] == "headset"
    card.use.setChecked(True)
    assert cfg["audio_device"] == mics.PREFERRED and changed
    assert in_use(cfg) == "Built-in (preferred order)"
    card.table.selectRow(0)
    card._forget()                                                 # connected: stays
    assert found[1].key in cfg["mics"]


def test_blocked_mics_are_skipped_and_default_moves_first(monkeypatch):
    # 2026-11-28 (Daniel): block a mic, set a default one
    found = mics._from_sources([JABRA, LAPTOP], NAMES)
    jabra, laptop = found[0].key, found[1].key
    monkeypatch.setattr(mics, "list_mics", lambda: found)
    cfg = Cfg(audio_device=mics.PREFERRED, tm_audio_device="", mics={}, mic_order=[jabra, laptop])
    assert mics.resolve(cfg)[0] == JABRA["name"]
    mics.set_blocked(cfg, jabra, True)
    assert mics.resolve(cfg)[0] == LAPTOP["name"]                  # blocked: skipped in the order
    # system default on a blocked mic: the first unblocked connected one is used instead
    cfg["audio_device"] = ""
    monkeypatch.setattr(mics, "_default_source", lambda: JABRA["name"])
    assert mics.resolve(cfg)[0] == LAPTOP["name"]
    monkeypatch.setattr(mics, "_default_source", lambda: LAPTOP["name"])
    assert mics.resolve(cfg) == ("", "")
    # blocking the mic a setting names moves that setting to Preferred order
    cfg["tm_audio_device"] = LAPTOP["name"]
    mics.set_blocked(cfg, laptop, True)
    assert cfg["tm_audio_device"] == mics.PREFERRED
    mics.set_default(cfg, jabra)                                   # default: unblocked, first, Preferred on
    assert not mics.blocked(cfg["mics"], jabra) and cfg["mic_order"][0] == jabra
    assert cfg["audio_device"] == mics.PREFERRED
    mics.set_blocked(cfg, laptop, False)
    assert "blocked" not in cfg["mics"][laptop]


def test_no_blocks_no_scan_for_system_default(monkeypatch):
    monkeypatch.setattr(mics, "list_mics", lambda: pytest.fail("scanned"))
    assert mics.resolve(Cfg(audio_device="", mics={"k": {}}, mic_order=[])) == ("", "")


def test_settings_card_block_and_default(monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QComboBox
    QApplication.instance() or QApplication([])
    from hebrish.ui.mics import MicsCard, fill_combo
    found = mics._from_sources([JABRA, LAPTOP], NAMES)
    monkeypatch.setattr(mics, "list_mics", lambda: found)
    cfg = Cfg(audio_device="", tm_audio_device="", mics={}, mic_order=[])
    card = MicsCard(cfg)
    card.table.selectRow(0)
    card._toggle_block()
    assert cfg["mics"][found[0].key]["blocked"] and card.table.item(0, 4).text() == "Blocked · Connected"
    box = QComboBox()
    fill_combo(box, cfg, "audio_device")
    assert box.findData(JABRA["name"]) < 0 and box.findData(LAPTOP["name"]) >= 0
    card.table.selectRow(1)
    card._make_default()
    assert cfg["mic_order"][0] == found[1].key and cfg["audio_device"] == mics.PREFERRED
    assert card.use.isChecked()


def test_tray_microphone_menu(monkeypatch):
    # 2026-11-28 (Daniel): pick, default and block a mic from the tray menu
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMenu
    QApplication.instance() or QApplication([])
    from hebrish.ui.app import Controller
    found = mics._from_sources([JABRA, LAPTOP], NAMES)
    monkeypatch.setattr(mics, "list_mics", lambda: found)

    class Win:
        refills = 0

        def mics_changed(self):
            Win.refills += 1

    class Monitor:
        active = False

    class Ctl:
        _build_mic_menu = Controller._build_mic_menu
        _mics_changed = Controller._mics_changed
        set_mic = Controller.set_mic
        set_default_mic = Controller.set_default_mic
        block_mic = Controller.block_mic
        _asr_mic_items = Controller._asr_mic_items
        create_asr_mic = Controller.create_asr_mic
        _run_detached = Controller._run_detached
        use_asr_mic = Controller.use_asr_mic

        def notify(self, *a, **k):
            pass

        def __init__(self):
            self.cfg = Cfg(audio_device="", tm_audio_device="", mics={}, mic_order=[])
            self.win, self.monitor = Win(), Monitor()

    monkeypatch.setattr(mics, "tuner_installed", lambda: True)
    ctl = Ctl()
    menu = ctl.menu = QMenu()
    ctl._build_mic_menu(menu)
    menu.aboutToShow.emit()
    acts = {a.text(): a for a in menu.actions()}
    assert acts["System default"].isChecked()
    assert "Create ASR Mic (noise-reduced input)" in acts      # Tuner installed, no ASR Mic yet
    acts["Laptop internal mic"].trigger()
    assert ctl.cfg["audio_device"] == LAPTOP["name"] and Win.refills == 1
    menu.aboutToShow.emit()
    block = {a.text(): a for a in menu.actions()}["Block"].menu()
    next(a for a in block.actions() if a.text() == "Laptop internal mic").trigger()
    assert ctl.cfg["mics"][found[1].key]["blocked"] and ctl.cfg["audio_device"] == mics.PREFERRED
    menu.aboutToShow.emit()
    texts = [a.text() for a in menu.actions()]
    assert "Laptop internal mic" not in texts and "Preferred order: Jabra EVOLVE 30 II Mono" in texts
    dflt = {a.text(): a for a in menu.actions()}["Default microphone"].menu()
    assert [a.text() for a in dflt.actions()] == ["Jabra EVOLVE 30 II Mono"]
    dflt.actions()[0].trigger()
    assert ctl.cfg["mic_order"][0] == found[0].key


def test_asr_mic_found_by_source_name():
    """ASR Mic (companion ASR Mic Tuner) is found by its source name, and only when it can be opened."""
    from hebrish import mics
    raw = mics.Mic("pci:1022:15e3:", "alsa_input.pci", "Laptop mic", source="alsa_input.pci")
    asr = mics.Mic("name:asr-mic-tuner.asr-mic", "asr-mic-tuner.asr-mic", "ASR Mic", source=mics.ASR_MIC_SOURCE)
    assert mics.asr_mic([raw, asr]) is asr
    assert mics.asr_mic([raw]) is None
    closed = mics.Mic("name:asr-mic-tuner.asr-mic", "", "ASR Mic", source=mics.ASR_MIC_SOURCE)
    assert mics.asr_mic([raw, closed]) is None
    assert mics.asr_mic_on_cmd() == ["asr-mic-tuner", "--asr-mic-on", "--noise", "light"]


# ASR Mic made obvious (2026-12-02: dictation ran all day from the raw internal mic at 20% volume while
# ASR Mic was running, and nothing said so).
ASR = {"name": "asr-mic-tuner.asr-mic", "description": "ASR Mic",
       "volume": {"mono": {"value_percent": "100%"}}, "properties": {"media.class": "Audio/Source"}}
LAPTOP_20 = dict(LAPTOP, volume={"front-left": {"value_percent": "20%"}, "front-right": {"value_percent": "20%"}})
NAMES_ASR = NAMES + [ASR["name"]]


def test_volume_is_read_from_the_source():
    raw, asr = mics._from_sources([LAPTOP_20, ASR], NAMES_ASR)
    assert (raw.volume, asr.volume, asr.source) == ("20%", "100%", mics.ASR_MIC_SOURCE)


def test_asr_mic_advice(monkeypatch):
    found = mics._from_sources([LAPTOP_20, ASR], NAMES_ASR)
    cfg = Cfg(audio_device=LAPTOP["name"], mics={}, mic_order=[])
    mics.remember(cfg["mics"], found)
    assert "raw microphone" in mics.asr_mic_advice(cfg, found)
    assert mics.asr_mic_advice(cfg, found[:1]) == ""                      # no ASR Mic: nothing to say
    cfg["audio_device"] = ASR["name"]
    assert mics.asr_mic_advice(cfg, found) == ""
    cfg["audio_device"] = "alsa_input.usb-gone"
    assert "isn't connected" in mics.asr_mic_advice(cfg, found)
    monkeypatch.setattr(mics, "_default_source", lambda: LAPTOP["name"])
    cfg["audio_device"] = ""
    assert "System default" in mics.asr_mic_advice(cfg, found)
    monkeypatch.setattr(mics, "_default_source", lambda: ASR["name"])
    assert mics.asr_mic_advice(cfg, found) == ""
    cfg.update(audio_device=mics.PREFERRED, mic_order=[found[0].key, found[1].key])
    assert "Preferred order picks Laptop internal mic" in mics.asr_mic_advice(cfg, found)
    cfg["mic_order"].reverse()
    assert mics.asr_mic_advice(cfg, found) == ""


def test_use_asr_mic(monkeypatch):
    found = mics._from_sources([LAPTOP_20, ASR], NAMES_ASR)
    monkeypatch.setattr(mics, "list_mics", lambda: found)
    cfg = Cfg(audio_device=LAPTOP["name"], mics={}, mic_order=[])
    mics.remember(cfg["mics"], found)
    cfg["mics"][found[1].key]["blocked"] = True
    res = mics.use_asr_mic(cfg)
    assert res["ok"] and cfg["audio_device"] == ASR["name"] and not mics.blocked(cfg["mics"], found[1].key)
    monkeypatch.setattr(mics, "list_mics", lambda: found[:1])
    monkeypatch.setattr(mics, "tuner_installed", lambda: True)
    res = mics.use_asr_mic(cfg)
    assert not res["ok"] and "--asr-mic-on" in res["message"]


def test_in_use_names_volume_asr_mic_and_missing(monkeypatch):
    pytest.importorskip("PySide6")
    from hebrish.ui.mics import in_use
    found = mics._from_sources([LAPTOP_20, ASR], NAMES_ASR)
    cfg = Cfg(audio_device=LAPTOP["name"], mics={}, mic_order=[])
    mics.remember(cfg["mics"], found)
    assert in_use(cfg, found=found) == "Laptop internal mic · input volume 20%"
    cfg["audio_device"] = ASR["name"]
    assert in_use(cfg, found=found) == "ASR Mic, processed by ASR Mic Tuner · input volume 100%"
    cfg["audio_device"] = "alsa_input.usb-gone"
    assert "not connected" in in_use(cfg, found=found)


def test_tray_menu_puts_asr_mic_first(monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMenu
    QApplication.instance() or QApplication([])
    from hebrish.ui.app import Controller
    found = mics._from_sources([LAPTOP_20, ASR], NAMES_ASR)
    monkeypatch.setattr(mics, "list_mics", lambda: found)

    class Win:
        def mics_changed(self):
            pass

    class Ctl:
        _build_mic_menu = Controller._build_mic_menu
        _mics_changed = Controller._mics_changed
        set_mic = Controller.set_mic
        _asr_mic_items = Controller._asr_mic_items
        use_asr_mic = Controller.use_asr_mic
        monitor = type("M", (), {"active": False})()

        def __init__(self):
            self.cfg = Cfg(audio_device=LAPTOP["name"], tm_audio_device="", mics={}, mic_order=[])
            self.win = Win()

        def notify(self, *a, **k):
            pass

    ctl = Ctl()
    menu = QMenu()
    ctl._build_mic_menu(menu)
    menu.aboutToShow.emit()
    texts = [a.text() for a in menu.actions() if a.text()]
    assert texts[0] == "In use: Laptop internal mic · input volume 20%"
    assert texts[1] == "Use ASR Mic (recommended for dictation)"
    assert texts.index("ASR Mic (recommended for dictation)") < texts.index("Laptop internal mic")
    next(a for a in menu.actions() if a.text() == texts[1]).trigger()
    assert ctl.cfg["audio_device"] == ASR["name"]
    menu.aboutToShow.emit()
    texts = [a.text() for a in menu.actions() if a.text()]
    assert "Use ASR Mic (recommended for dictation)" not in texts
    assert texts[0].startswith("In use: ASR Mic, processed by ASR Mic Tuner")

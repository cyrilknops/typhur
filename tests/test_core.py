"""Tests for the API signing and the message parser (no Home Assistant needed)."""

import hashlib
import importlib.util
import sys
from pathlib import Path

BASE = Path(__file__).parents[1] / "custom_components" / "typhur"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"typhur_{name}", BASE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"typhur_{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


api = _load("api")
parser = _load("parser")


def test_signature_matches_the_layout():
    h = api.sign_headers("none", "{}", region="BE", device_sn="sn1", nonce="n1", timestamp="1700")
    raw = (api.SIGN_KEY + "|x-appId=" + api.APP_ID + ";x-appVersion=" + api.APP_VERSION
           + ";x-deviceSn=sn1;x-lang=en_US;x-nonce=n1;x-region=BE;x-timestamp=1700;x-token=none|{}")
    assert h["x-sign"] == hashlib.md5(raw.encode()).hexdigest()
    assert h["x-token"] == "none" and h["x-region"] == "BE"


def test_empty_token_is_signed_but_not_sent():
    h = api.sign_headers("", "{}", region="BE", device_sn="sn1", nonce="n", timestamp="1")
    assert "x-token" not in h and "x-sign" in h


def test_topic_candidates():
    dev = {"deviceId": 42, "deviceModel": "WT03", "subTopics": ["device/thermometer/42/pub"]}
    assert api.topic_candidates(dev) == ["device/thermometer/42/pub", "device/WT03/42/pub"]
    assert api.topic_candidates({"deviceId": 7})[-1] == "device/thermometer/7/pub"
    assert api.topic_candidates(dev, known="device/WT03/42/pub")[0] == "device/WT03/42/pub"


DUAL = {
    "cmdType": "status:report",
    "cmdData": {
        "batteryValue": 88, "wifiRssi": -58,
        "probes": [
            {"probeColor": "dark", "curTemperature": 1310, "curAmbientTemperature": 2120, "batteryValue": 90,
             "cookingState": "cooking", "setParams": [{"setTemperature": 1350}]},
            {"probeColor": "bright", "curTemperature": 680, "curAmbientTemperature": 700, "batteryValue": 100,
             "cookingState": "idle", "setParams": []},
        ],
    },
}


def test_parse_dual():
    v = parser.parse_status(DUAL)
    assert parser.is_status(DUAL)
    assert v["device"] == {"battery": 88, "wifi_rssi": -58}
    dark = v["probes"]["dark"]
    assert dark["temperature"] == 55.0 and dark["target"] == 57.2 and dark["ambient"] == 100.0
    assert dark["state"] == "cooking"
    assert v["probes"]["bright"]["target"] is None


def test_f10_to_c():
    assert parser.f10_to_c(320) == 0.0
    assert parser.f10_to_c(2120) == 100.0
    assert parser.f10_to_c("x") is None


def test_eta_rising():
    t = parser.EtaTracker()
    for i in range(10):  # +0.5 °C per minute
        t.add(i * 40.0, 40 + i * 40 / 60 * 0.5)
    left = t.minutes_left(9 * 40.0, 50.0)
    temp_now = 40 + 9 * 40 / 60 * 0.5
    assert abs(left - (50 - temp_now) / 0.5) < 0.1


def test_eta_none_when_flat_or_no_target():
    t = parser.EtaTracker()
    for i in range(10):
        t.add(i * 40.0, 40.0)
    assert t.minutes_left(360.0, 50.0) is None
    assert t.minutes_left(360.0, None) is None


def test_eta_resets_on_new_meat():
    t = parser.EtaTracker()
    for i in range(5):
        t.add(i * 60.0, 70 + i)
    t.add(300.0, 20.0)
    assert len(t.samples) == 1


def test_probe_label():
    assert parser.probe_label("dark", "nl") == "Donker"
    assert parser.probe_label("probe3", "en") == "Probe 3"

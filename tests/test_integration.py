"""Typhur in a test Home Assistant with a fake cloud (no network)."""

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.typhur.api import TyphurAuthError
from custom_components.typhur.const import DOMAIN, EVENT_TARGET_REACHED

DEV = {"deviceId": 4711, "deviceName": "Typhur Sync Dual - 8AWA", "deviceModel": "WT03"}
DATA = {"email": "a@b.be", "password_md5": "x", "region": "eu", "country": "BE", "device_sn": "sn"}


def status(dark_f10, target_f10=1350):
    return {"cmdType": "status:report", "cmdData": {"batteryValue": 88, "wifiRssi": -58, "probes": [
        {"probeColor": "dark", "curTemperature": dark_f10, "curAmbientTemperature": 2120, "batteryValue": 90,
         "cookingState": "cooking", "setParams": [{"setTemperature": target_f10}]},
        {"probeColor": "bright", "curTemperature": 680, "curAmbientTemperature": 700, "batteryValue": 100,
         "cookingState": "idle", "setParams": []}]}}


@pytest.fixture
def fake_cloud():
    captured = {}

    class FakeStream:
        def __init__(self, hass, **kw):
            captured.update(kw)

        async def async_start(self):
            pass

        async def async_stop(self):
            pass

    with patch("custom_components.typhur.api.TyphurApi.login", AsyncMock(return_value="tok")), \
         patch("custom_components.typhur.api.TyphurApi.devices", AsyncMock(return_value=[DEV])), \
         patch("custom_components.typhur.api.TyphurApi.broker", AsyncMock(return_value=("x.iot.amazonaws.com", 8883))), \
         patch("custom_components.typhur.api.TyphurApi.certificate", AsyncMock(return_value=("cid", b"p12", "pw"))), \
         patch("custom_components.typhur.p12_to_pem", return_value=(b"CERT", b"KEY")), \
         patch("custom_components.typhur.CloudStream", FakeStream):
        yield captured


async def test_setup_and_values(hass, fake_cloud):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="a@b.be", data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert fake_cloud["client_id"] == "cid" and fake_cloud["broker"] == "x.iot.amazonaws.com"

    events = []
    hass.bus.async_listen(EVENT_TARGET_REACHED, lambda e: events.append(e))
    fake_cloud["on_status"]("4711", status(1310))
    await hass.async_block_till_done()

    temp = hass.states.get("sensor.typhur_sync_dual_8awa_dark_temperature")
    assert temp is not None and float(temp.state) == 55.0
    assert float(hass.states.get("sensor.typhur_sync_dual_8awa_dark_target_temperature").state) == 57.2
    assert hass.states.get("sensor.typhur_sync_dual_8awa_bright_target_temperature").state == "unknown"
    assert hass.states.get("binary_sensor.typhur_sync_dual_8awa_dark_target_reached").state == "off"
    assert float(hass.states.get("sensor.typhur_sync_dual_8awa_base_battery").state) == 88
    assert not events

    fake_cloud["on_status"]("4711", status(1360))
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.typhur_sync_dual_8awa_dark_target_reached").state == "on"
    assert len(events) == 1 and events[0].data["probe"] == "dark"
    # Once only
    fake_cloud["on_status"]("4711", status(1370))
    await hass.async_block_till_done()
    assert len(events) == 1


async def test_ready_at(hass, fake_cloud):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="a@b.be", data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    t = [1000.0]
    with patch("custom_components.typhur.time.monotonic", side_effect=lambda: t[0]):
        for i in range(10):  # +1 °F per 10 s
            t[0] = 1000.0 + i * 30
            fake_cloud["on_status"]("4711", status(1200 + i * 30, target_f10=2000))
        await hass.async_block_till_done()
        st = hass.states.get("sensor.typhur_sync_dual_8awa_dark_ready_at")
        assert st is not None and st.state not in ("unknown", "unavailable")


async def test_flow_ok(hass):
    with patch("custom_components.typhur.config_flow.TyphurApi.login", AsyncMock(return_value="tok")), \
         patch("custom_components.typhur.config_flow.TyphurApi.devices", AsyncMock(return_value=[DEV])), \
         patch("custom_components.typhur.async_setup_entry", AsyncMock(return_value=True)):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"email": "A@B.be", "password": "pw", "region": "eu", "country": "be"})
    assert r["type"] == "create_entry"
    assert r["data"]["email"] == "a@b.be" and r["data"]["country"] == "BE"
    assert "password" not in r["data"] and len(r["data"]["password_md5"]) == 32


@pytest.mark.parametrize(("patch_kw", "error"), [
    ({"login": AsyncMock(side_effect=TyphurAuthError("x"))}, "invalid_auth"),
    ({"devices": AsyncMock(return_value=[])}, "no_devices"),
])
async def test_flow_errors(hass, patch_kw, error):
    login = patch_kw.get("login", AsyncMock(return_value="tok"))
    devices = patch_kw.get("devices", AsyncMock(return_value=[DEV]))
    with patch("custom_components.typhur.config_flow.TyphurApi.login", login), \
         patch("custom_components.typhur.config_flow.TyphurApi.devices", devices):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"email": "a@b.be", "password": "pw", "region": "eu", "country": "BE"})
    assert r["type"] == "form" and r["errors"] == {"base": error}


async def test_probe_attribute(hass, fake_cloud):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="a@b.be", data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    fake_cloud["on_status"]("4711", status(1310))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.typhur_sync_dual_8awa_bright_temperature").attributes["probe"] == "bright"

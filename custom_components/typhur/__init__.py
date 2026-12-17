"""Typhur Sync thermometers, straight from the Typhur cloud."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
import os
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .api import TyphurApi, TyphurAuthError, TyphurError, p12_to_pem
from .cloud import CloudStream
from .const import (
    CONF_COUNTRY,
    CONF_DEVICE_SN,
    CONF_PASSWORD_MD5,
    CONF_REGION,
    DOMAIN,
    EVENT_TARGET_REACHED,
    STALE_AFTER,
)
from .parser import EtaTracker, is_status, parse_status

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]
STORE_VERSION = 1


@dataclass
class ProbeState:
    values: dict[str, Any] = field(default_factory=dict)
    eta: EtaTracker = field(default_factory=EtaTracker)
    minutes_left: float | None = None
    reached: bool = False


@dataclass
class DeviceState:
    info: dict[str, Any]
    values: dict[str, Any] = field(default_factory=dict)
    probes: dict[str, ProbeState] = field(default_factory=dict)
    last_seen: float = 0.0

    @property
    def fresh(self) -> bool:
        return self.last_seen > 0 and time.monotonic() - self.last_seen < STALE_AFTER


class TyphurHub:
    """The account: login, certificate, live stream and the latest values per thermometer."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        d = entry.data
        self.api = TyphurApi(async_get_clientsession(hass), d[CONF_REGION], d.get(CONF_COUNTRY), d[CONF_DEVICE_SN])
        self.store = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}", private=True)
        self.devices: dict[str, DeviceState] = {}
        self.stream: CloudStream | None = None
        self.signal_update = f"{DOMAIN}_{entry.entry_id}_update"
        self.signal_probe = f"{DOMAIN}_{entry.entry_id}_probe"
        self._data: dict[str, Any] = {}
        self._unsub_timer = None

    async def async_setup(self) -> None:
        self._data = await self.store.async_load() or {}
        try:
            await self.api.login(self.entry.data[CONF_EMAIL], self.entry.data[CONF_PASSWORD_MD5])
            devices = await self.api.devices()
            broker, port = await self.api.broker()
            if not self._data.get("cert_pem"):
                client_id, p12, password = await self.api.certificate()
                cert, key = await self.hass.async_add_executor_job(p12_to_pem, p12, password)
                self._data.update(client_id=client_id, cert_pem=cert.decode(), key_pem=key.decode())
                await self.store.async_save(self._data)
        except TyphurAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except TyphurError as err:
            raise ConfigEntryNotReady(str(err)) from err
        if not devices:
            raise ConfigEntryNotReady("No Typhur devices on this account (check the country code)")
        for dev in devices:
            self.devices[str(dev["deviceId"])] = DeviceState(info=dev)
        cert_file, key_file = await self.hass.async_add_executor_job(self._write_pem)
        self.stream = CloudStream(
            self.hass, client_id=self._data["client_id"], broker=broker, port=port, cert_file=cert_file,
            key_file=key_file, devices=devices, known_topics=self._data.get("topics", {}),
            on_status=self._status, on_topic=self._topic_found,
        )
        await self.stream.async_start()
        self._unsub_timer = async_track_time_interval(self.hass, self._tick, timedelta(seconds=60))

    def _write_pem(self) -> tuple[str, str]:
        folder = self.hass.config.path(".storage", DOMAIN)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        cert_file = os.path.join(folder, f"{self.entry.entry_id}.crt")
        key_file = os.path.join(folder, f"{self.entry.entry_id}.key")
        for path, text in ((cert_file, self._data["cert_pem"]), (key_file, self._data["key_pem"])):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(text)
        return cert_file, key_file

    async def async_unload(self) -> None:
        if self._unsub_timer:
            self._unsub_timer()
        if self.stream:
            await self.stream.async_stop()

    async def async_forget_certificate(self) -> None:
        for key in ("client_id", "cert_pem", "key_pem"):
            self._data.pop(key, None)
        await self.store.async_save(self._data)

    @callback
    def _topic_found(self, dev_id: str, topic: str) -> None:
        self._data.setdefault("topics", {})[dev_id] = topic
        self.store.async_delay_save(lambda: self._data, 5)

    @callback
    def _tick(self, _now) -> None:
        now = time.monotonic()
        for dev in self.devices.values():
            for probe in dev.probes.values():
                probe.minutes_left = probe.eta.minutes_left(now, probe.values.get("target"))
        async_dispatcher_send(self.hass, self.signal_update)

    @callback
    def _status(self, dev_id: str, msg: dict[str, Any]) -> None:
        dev = self.devices.get(dev_id)
        if dev is None or not is_status(msg):
            return
        parsed = parse_status(msg)
        now = time.monotonic()
        dev.last_seen = now
        dev.values.update(parsed["device"])
        new: list[str] = []
        for color, values in parsed["probes"].items():
            probe = dev.probes.get(color)
            if probe is None:
                probe = dev.probes[color] = ProbeState()
                new.append(color)
            probe.values = values
            temp, target = values.get("temperature"), values.get("target")
            probe.eta.add(now, temp)
            probe.minutes_left = probe.eta.minutes_left(now, target)
            reached = temp is not None and target is not None and temp >= target
            if reached and not probe.reached:
                self.hass.bus.async_fire(EVENT_TARGET_REACHED, {
                    "device_id": dev_id, "device_name": dev.info.get("deviceName") or "Typhur",
                    "probe": color, "temperature": temp, "target": target,
                })
            # Stays "reached" until the probe is 2 °C under the target or the target is gone
            probe.reached = reached or (probe.reached and target is not None and temp is not None and temp > target - 2)
        if new:
            async_dispatcher_send(self.hass, self.signal_probe, dev_id, new)
        async_dispatcher_send(self.hass, self.signal_update)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hub = TyphurHub(hass, entry)
    await hub.async_setup()
    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_unload()
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the stored certificate and its files."""
    await Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()

    def _rm() -> None:
        for ext in ("crt", "key"):
            path = hass.config.path(".storage", DOMAIN, f"{entry.entry_id}.{ext}")
            if os.path.exists(path):
                os.remove(path)

    await hass.async_add_executor_job(_rm)

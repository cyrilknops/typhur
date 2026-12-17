"""Typhur sensors: per thermometer, and per probe (made when the probe sends data)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import TyphurEntity

TEMP = {"device_class": SensorDeviceClass.TEMPERATURE, "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "precision": 1}
PROBE_SENSORS: dict[str, dict[str, Any]] = {
    "temperature": TEMP,
    "ambient": TEMP,
    "target": {**TEMP, "state_class": None},
    "battery": {"device_class": SensorDeviceClass.BATTERY, "unit": PERCENTAGE, "state_class": SensorStateClass.MEASUREMENT, "diagnostic": True},
    "state": {},
    "ready_at": {"device_class": SensorDeviceClass.TIMESTAMP},
}
DEVICE_SENSORS: dict[str, dict[str, Any]] = {
    "battery": {"device_class": SensorDeviceClass.BATTERY, "unit": PERCENTAGE, "state_class": SensorStateClass.MEASUREMENT, "diagnostic": True},
    "wifi_rssi": {"device_class": SensorDeviceClass.SIGNAL_STRENGTH, "unit": SIGNAL_STRENGTH_DECIBELS_MILLIWATT, "state_class": SensorStateClass.MEASUREMENT, "diagnostic": True},
}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    async_add_entities(TyphurSensor(hub, dev_id, key, spec) for dev_id in hub.devices for key, spec in DEVICE_SENSORS.items())

    @callback
    def _new_probes(dev_id: str, colors: list[str]) -> None:
        async_add_entities(TyphurSensor(hub, dev_id, key, spec, probe=c) for c in colors for key, spec in PROBE_SENSORS.items())

    entry.async_on_unload(async_dispatcher_connect(hass, hub.signal_probe, _new_probes))
    # Probes that were already seen before the platform was ready
    for dev_id, dev in hub.devices.items():
        if dev.probes:
            _new_probes(dev_id, list(dev.probes))


class TyphurSensor(TyphurEntity, SensorEntity):
    def __init__(self, hub, dev_id: str, key: str, spec: dict[str, Any], probe: str | None = None) -> None:
        super().__init__(hub, dev_id, key, probe)
        self._key = key
        self._attr_device_class = spec.get("device_class")
        self._attr_native_unit_of_measurement = spec.get("unit")
        self._attr_state_class = spec.get("state_class")
        if spec.get("precision") is not None:
            self._attr_suggested_display_precision = spec["precision"]
        if spec.get("diagnostic"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return self.device_state.fresh

    @property
    def native_value(self) -> Any:
        if self.probe is None:
            return self.device_state.values.get(self._key)
        p = self.probe_state
        if p is None:
            return None
        if self._key == "ready_at":
            if p.minutes_left is None or p.reached:
                return None
            # Whole minutes, so the state does not change at every message
            return (dt_util.utcnow() + timedelta(minutes=round(p.minutes_left))).replace(second=0, microsecond=0)
        return p.values.get(self._key)

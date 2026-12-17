"""Per probe: on when the probe has reached its target temperature."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import TyphurEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data

    @callback
    def _new_probes(dev_id: str, colors: list[str]) -> None:
        async_add_entities(TargetReached(hub, dev_id, "target_reached", probe=c) for c in colors)

    entry.async_on_unload(async_dispatcher_connect(hass, hub.signal_probe, _new_probes))
    for dev_id, dev in hub.devices.items():
        if dev.probes:
            _new_probes(dev_id, list(dev.probes))


class TargetReached(TyphurEntity, BinarySensorEntity):
    _attr_icon = "mdi:food-steak"

    @property
    def available(self) -> bool:
        return self.device_state.fresh

    @property
    def is_on(self) -> bool | None:
        p = self.probe_state
        if p is None or p.values.get("target") is None:
            return False if p else None
        return p.reached

"""Base entity: one thermometer (device), optionally one probe of it."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from . import TyphurHub
from .const import DOMAIN
from .parser import probe_label


class TyphurEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: TyphurHub, dev_id: str, key: str, probe: str | None = None) -> None:
        self.hub = hub
        self.dev_id = dev_id
        self.probe = probe
        info = hub.devices[dev_id].info
        self._attr_translation_key = f"probe_{key}" if probe else key
        if probe:
            self._attr_translation_placeholders = {"probe": probe_label(probe, hub.hass.config.language or "en")}
        self._attr_unique_id = f"{dev_id}_{probe}_{key}" if probe else f"{dev_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, dev_id)},
            name=info.get("deviceName") or "Typhur Sync",
            manufacturer="Typhur",
            model=info.get("deviceModel") or "Typhur Sync",
        )

    @property
    def extra_state_attributes(self):
        # The raw probe name (dark, bright, probe1 ...), for dashboards
        return {"probe": self.probe} if self.probe else None

    @property
    def device_state(self):
        return self.hub.devices[self.dev_id]

    @property
    def probe_state(self):
        return self.device_state.probes.get(self.probe) if self.probe else None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, self.hub.signal_update, self.async_write_ha_state))

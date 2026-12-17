"""Config flow: log in with the Typhur account."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
import uuid

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode

from .api import DEFAULT_COUNTRY, TyphurApi, TyphurAuthError, TyphurError, client_sn, md5_hex
from .const import CONF_COUNTRY, CONF_DEVICE_SN, CONF_PASSWORD_MD5, CONF_REGION, DOMAIN


def _schema(values: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_EMAIL, default=values.get(CONF_EMAIL, "")): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_REGION, default=values.get(CONF_REGION, "eu")): SelectSelector(
            SelectSelectorConfig(options=["eu", "us"], mode=SelectSelectorMode.LIST, translation_key="region")),
        vol.Optional(CONF_COUNTRY, default=values.get(CONF_COUNTRY, DEFAULT_COUNTRY["eu"])): str,
    })


class TyphurConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _check(self, data: dict[str, Any], device_sn: str) -> tuple[str | None, int]:
        api = TyphurApi(async_get_clientsession(self.hass), data[CONF_REGION], data.get(CONF_COUNTRY), device_sn)
        try:
            await api.login(data[CONF_EMAIL].strip(), md5_hex(data[CONF_PASSWORD]))
            devices = await api.devices()
        except TyphurAuthError:
            return "invalid_auth", 0
        except TyphurError:
            return "cannot_connect", 0
        if not devices:
            return "no_devices", 0
        return None, len(devices)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip().lower()
            await self.async_set_unique_id(email)
            self._abort_if_unique_id_configured()
            device_sn = client_sn(uuid.uuid4().hex)
            error, _n = await self._check(user_input, device_sn)
            if error:
                errors["base"] = error
            else:
                return self.async_create_entry(title=f"Typhur ({email})", data={
                    CONF_EMAIL: email,
                    # Only the MD5 hash: that is what the API takes, the password itself is not kept
                    CONF_PASSWORD_MD5: md5_hex(user_input[CONF_PASSWORD]),
                    CONF_REGION: user_input[CONF_REGION],
                    CONF_COUNTRY: (user_input.get(CONF_COUNTRY) or DEFAULT_COUNTRY[user_input[CONF_REGION]]).upper(),
                    CONF_DEVICE_SN: device_sn,
                })
        return self.async_show_form(step_id="user", data_schema=_schema(user_input or {}), errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            error, _n = await self._check(data, entry.data[CONF_DEVICE_SN])
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data={**entry.data, CONF_PASSWORD_MD5: md5_hex(user_input[CONF_PASSWORD])})
        return self.async_show_form(step_id="reauth_confirm", data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
                                    errors=errors, description_placeholders={"email": entry.data[CONF_EMAIL]})

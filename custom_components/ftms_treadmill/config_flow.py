"""Config flow: Bluetooth discovery or pick from nearby FTMS treadmills."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers import selector

from . import CONF_POWER_SENSOR, CONF_POWER_SWITCH, DOMAIN, FTMS_SERVICE


def _is_treadmill(info: BluetoothServiceInfoBleak) -> bool:
    """FTMS service data (flags, uint16 machine type; bit 0 = treadmill) is optional."""
    data = info.service_data.get(FTMS_SERVICE)
    return not data or len(data) < 3 or bool(int.from_bytes(data[1:3], "little") & 0x01)


class FtmsTreadmillConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return FtmsTreadmillOptionsFlow()

    def __init__(self) -> None:
        self._name = ""
        self._discovered: dict[str, str] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if not _is_treadmill(discovery_info):
            return self.async_abort(reason="not_treadmill")
        self._name = discovery_info.name
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title=self._name, data={})
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm", description_placeholders={"name": self._name}
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=self._discovered[address], data={})

        configured = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=True):
            if (
                FTMS_SERVICE in info.service_uuids
                and _is_treadmill(info)
                and info.address not in configured
            ):
                self._discovered[info.address] = info.name
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_ADDRESS): vol.In(
                    {a: f"{n} ({a})" for a, n in self._discovered.items()}
                )}
            ),
        )


class FtmsTreadmillOptionsFlow(OptionsFlow):
    """The smart plug the treadmill is powered from (optional)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        schema = vol.Schema({
            vol.Optional(CONF_POWER_SWITCH, description={"suggested_value": opts.get(CONF_POWER_SWITCH)}):
                selector.EntitySelector(selector.EntitySelectorConfig(domain=["switch", "light", "input_boolean"])),
            vol.Optional(CONF_POWER_SENSOR, description={"suggested_value": opts.get(CONF_POWER_SENSOR)}):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", device_class="power")),
        })
        return self.async_show_form(step_id="init", data_schema=schema)

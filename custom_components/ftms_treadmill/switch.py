"""Treadmill power switch: the configured smart plug, with a safe power-off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TreadmillConfigEntry, TreadmillEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TreadmillConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if entry.runtime_data.power_switch:
        async_add_entities([PowerSwitch(entry.runtime_data, "power", "Power")])


class PowerSwitch(TreadmillEntity, SwitchEntity):
    """Mirrors the plug. Off stops the belt and waits for it to be idle first."""

    _attr_device_class = SwitchDeviceClass.OUTLET
    _attr_icon = "mdi:power"

    @property
    def available(self) -> bool:
        # Follows the plug, not Bluetooth: it is how the treadmill gets switched on.
        return self._treadmill.power_is_on is not None

    @property
    def is_on(self) -> bool | None:
        return self._treadmill.power_is_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._treadmill.power_on()

    async def async_turn_off(self, **kwargs: Any) -> None:
        # Stopping and waiting for the deck can take a minute: do it in the background.
        self._treadmill.entry.async_create_background_task(
            self.hass, self._treadmill.power_off(), "ftms_treadmill_power_off"
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tm = self._treadmill
        return {
            "source": tm.power_switch,
            "power_sensor": tm.power_sensor,
            "shutting_down": tm.shutting_down,
            "last_shutdown": tm.last_shutdown,
        }

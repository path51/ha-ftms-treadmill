"""Treadmill start, stop, pause and reset buttons."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TreadmillConfigEntry, TreadmillEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TreadmillConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    tm = entry.runtime_data
    async_add_entities([
        StartButton(tm, "start", "Start"),
        StopButton(tm, "stop", "Stop"),
        PauseButton(tm, "pause", "Pause"),
        ResetButton(tm, "reset", "Reset"),
    ])


class StartButton(TreadmillEntity, ButtonEntity):
    _control = True
    _attr_icon = "mdi:play"

    async def async_press(self) -> None:
        await self._treadmill.start()


class StopButton(TreadmillEntity, ButtonEntity):
    _control = True
    _attr_icon = "mdi:stop"

    async def async_press(self) -> None:
        await self._treadmill.stop()


class PauseButton(TreadmillEntity, ButtonEntity):
    _control = True
    _attr_icon = "mdi:pause"

    async def async_press(self) -> None:
        await self._treadmill.pause()


class ResetButton(TreadmillEntity, ButtonEntity):
    _control = True
    _attr_icon = "mdi:restore"

    async def async_press(self) -> None:
        await self._treadmill.reset()

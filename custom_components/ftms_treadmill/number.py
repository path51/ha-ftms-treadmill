"""Treadmill speed and incline controls."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, UnitOfSpeed
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from . import TreadmillConfigEntry, TreadmillEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TreadmillConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    tm = entry.runtime_data
    async_add_entities([SpeedNumber(tm, "target_speed", "Target speed"),
                        InclineNumber(tm, "target_incline", "Target incline")])


class TreadmillNumber(TreadmillEntity, NumberEntity):
    _attr_mode = NumberMode.BOX
    _control = True
    _data_key: str

    @property
    def native_value(self) -> float | None:
        # Reflect what the treadmill reports, so the control follows changes made on its console.
        return self._treadmill.data.get(self._data_key)


KMH_PER_MPH = 1.609344


class SpeedNumber(TreadmillNumber):
    """FTMS speaks km/h; show mph when Home Assistant uses US customary units."""

    _attr_device_class = NumberDeviceClass.SPEED
    _data_key = "speed"

    @property
    def _imperial(self) -> bool:
        return self.hass.config.units is US_CUSTOMARY_SYSTEM

    def _from_kmh(self, kmh: float) -> float:
        # Imperial treadmills step in tenths of mph but report km/h, so round back.
        return round(kmh / KMH_PER_MPH, 1) if self._imperial else round(kmh, 2)

    @property
    def native_unit_of_measurement(self) -> str:
        return UnitOfSpeed.MILES_PER_HOUR if self._imperial else UnitOfSpeed.KILOMETERS_PER_HOUR

    @property
    def native_value(self) -> float | None:
        kmh = super().native_value
        return None if kmh is None else self._from_kmh(kmh)

    @property
    def native_min_value(self) -> float:
        return self._from_kmh(self._treadmill.speed_range[0])

    @property
    def native_max_value(self) -> float:
        return self._from_kmh(self._treadmill.speed_range[1])

    @property
    def native_step(self) -> float:
        return max(self._from_kmh(self._treadmill.speed_range[2]), 0.1 if self._imperial else 0.01)

    async def async_set_native_value(self, value: float) -> None:
        await self._treadmill.set_speed(value * KMH_PER_MPH if self._imperial else value)


class InclineNumber(TreadmillNumber):
    _attr_native_unit_of_measurement = PERCENTAGE
    _data_key = "incline"

    @property
    def native_min_value(self) -> float:
        return self._treadmill.incline_range[0]

    @property
    def native_max_value(self) -> float:
        return self._treadmill.incline_range[1]

    @property
    def native_step(self) -> float:
        return self._treadmill.incline_range[2]

    async def async_set_native_value(self, value: float) -> None:
        await self._treadmill.set_incline(value)

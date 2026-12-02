"""Treadmill sensors."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfLength, UnitOfSpeed, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TreadmillConfigEntry, TreadmillEntity

M = SensorStateClass.MEASUREMENT
T = SensorStateClass.TOTAL_INCREASING

# key, name, device class, unit, state class
SENSORS = [
    ("speed", "Speed", SensorDeviceClass.SPEED, UnitOfSpeed.KILOMETERS_PER_HOUR, M),
    ("average_speed", "Average speed", SensorDeviceClass.SPEED, UnitOfSpeed.KILOMETERS_PER_HOUR, M),
    ("incline", "Incline", None, PERCENTAGE, M),
    ("distance", "Distance", SensorDeviceClass.DISTANCE, UnitOfLength.METERS, T),
    ("elevation_gain", "Elevation gain", SensorDeviceClass.DISTANCE, UnitOfLength.METERS, T),
    ("energy", "Calories", None, "kcal", T),
    ("heart_rate", "Heart rate", None, "bpm", M),
    ("elapsed_time", "Elapsed time", SensorDeviceClass.DURATION, UnitOfTime.SECONDS, M),
    ("remaining_time", "Remaining time", SensorDeviceClass.DURATION, UnitOfTime.SECONDS, M),
    ("power", "Power", SensorDeviceClass.POWER, "W", M),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TreadmillConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        TreadmillSensor(entry.runtime_data, *s) for s in SENSORS
    )


class TreadmillSensor(TreadmillEntity, SensorEntity):
    def __init__(self, treadmill, key, name, device_class, unit, state_class) -> None:
        super().__init__(treadmill, key, name)
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = state_class

    @property
    def native_value(self) -> float | None:
        return self._treadmill.data.get(self._key)

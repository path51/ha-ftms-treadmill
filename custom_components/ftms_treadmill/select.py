"""Who is on the treadmill: workouts are recorded for this person."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import TreadmillConfigEntry, TreadmillEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TreadmillConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([PersonSelect(entry.runtime_data, "person", "Person")])


class PersonSelect(TreadmillEntity, SelectEntity, RestoreEntity):
    """Options are the names of Home Assistant's people (Settings → People)."""

    _attr_icon = "mdi:account"

    @property
    def available(self) -> bool:
        return True

    def _people(self) -> dict[str, str]:
        return {s.name: s.entity_id for s in self.hass.states.async_all("person")}

    @property
    def options(self) -> list[str]:
        return sorted(self._people())

    @property
    def current_option(self) -> str | None:
        st = self.hass.states.get(self._treadmill.person or "")
        return st.name if st else None

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {"person": self._treadmill.person}

    async def async_select_option(self, option: str) -> None:
        self._treadmill.person = self._people()[option]
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) and self._treadmill.person is None:
            self._treadmill.person = last.attributes.get("person")

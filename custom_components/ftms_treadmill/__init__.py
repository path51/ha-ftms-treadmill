"""Bluetooth FTMS treadmill integration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
import hashlib
import logging
from pathlib import Path

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from bluetooth_data_tools import monotonic_time_coarse
import voluptuous as vol

from homeassistant.components import bluetooth, websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_ON, Platform
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import DistanceConverter, SpeedConverter

_LOGGER = logging.getLogger(__name__)

DOMAIN = "ftms_treadmill"
PLATFORMS = [Platform.BUTTON, Platform.NUMBER, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]

# Options: the smart plug the treadmill is powered from, and its power meter.
CONF_POWER_SWITCH = "power_switch"
CONF_POWER_SENSOR = "power_sensor"
# Power-off waits for: belt stopped, incline 0 and, with a power sensor, the plug
# drawing less than this (the incline motor keeps lowering after it reports 0 %).
POWER_IDLE_W = 10
POWER_OFF_TIMEOUT = 90
# Workout history: a workout starts when the belt moves and ends when the treadmill
# disconnects or the belt has been stopped this long; shorter ones are not kept.
WORKOUT_IDLE_END = 300
WORKOUT_MIN_TIME = 120
# Lowest speed and incline count only values held for this long in total: the belt starts
# and stops through its minimum speed, and the deck moves at the start and end.
WORKOUT_MIN_HELD = 30
COUNTERS = ("distance", "energy", "elevation_gain")
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARD_FILE = Path(__file__).parent / "frontend" / "ftms-treadmill-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE.name}"

FTMS_SERVICE = "00001826-0000-1000-8000-00805f9b34fb"
TREADMILL_DATA = "00002acd-0000-1000-8000-00805f9b34fb"
SPEED_RANGE = "00002ad4-0000-1000-8000-00805f9b34fb"
INCLINE_RANGE = "00002ad5-0000-1000-8000-00805f9b34fb"
CONTROL_POINT = "00002ad9-0000-1000-8000-00805f9b34fb"
# bleak_retry_connector waits a fixed 20 s per attempt; a stuck attempt is better cut
# short and retried. 12 s still leaves room for a first connect without cached services.
ATTEMPT_TIMEOUT = 12
CONNECT_ATTEMPTS = 3
MANUFACTURER_NAME = "00002a29-0000-1000-8000-00805f9b34fb"
MODEL_NUMBER = "00002a24-0000-1000-8000-00805f9b34fb"

type TreadmillConfigEntry = ConfigEntry[Treadmill]


def parse_treadmill_data(d: bytes) -> dict[str, float]:
    """Parse an FTMS Treadmill Data (0x2ACD) notification."""
    flags = int.from_bytes(d[:2], "little")
    i = 2
    out: dict[str, float] = {}

    def take(n: int, signed: bool = False) -> int:
        nonlocal i
        if i + n > len(d):
            raise ValueError(f"truncated treadmill data: {d.hex()}")
        i += n
        return int.from_bytes(d[i - n : i], "little", signed=signed)

    if not flags & 0x0001:  # bit 0 clear means speed is present
        out["speed"] = take(2) / 100
    if flags & 0x0002:
        out["average_speed"] = take(2) / 100
    if flags & 0x0004:
        out["distance"] = take(3)
    if flags & 0x0008:
        out["incline"] = take(2, True) / 10
        take(2, True)  # ramp angle
    if flags & 0x0010:
        out["elevation_gain"] = take(2) / 10
        take(2)  # negative elevation gain
    if flags & 0x0020:
        take(1)  # instantaneous pace
    if flags & 0x0040:
        take(1)  # average pace
    if flags & 0x0080:
        out["energy"] = take(2)
        take(2)  # energy per hour
        take(1)  # energy per minute
    if flags & 0x0100:
        out["heart_rate"] = take(1)
    if flags & 0x0200:
        take(1)  # metabolic equivalent
    if flags & 0x0400:
        out["elapsed_time"] = take(2)
    if flags & 0x0800:
        out["remaining_time"] = take(2)
    if flags & 0x1000:
        take(2, True)  # force on belt
        out["power"] = take(2, True)
    return out


class Workout:
    """Sums one workout from treadmill data.

    Counters are added up from their increments: the treadmill zeroes them a few seconds
    after it stops, and sometimes mid-run (seen: elapsed time), so their last value is not
    the workout's total. Moving time is measured here for the same reason.
    """

    def __init__(self, data: dict[str, float], now: float, when: datetime) -> None:
        self.start = self.end = when
        self.seen = self.last_moving = now
        self.moving = 0.0
        self.last = {k: data[k] for k in COUNTERS if k in data}
        self.totals = dict.fromkeys(COUNTERS, 0.0)
        self.max_speed = self.max_incline = 0.0
        self.held: dict[str, dict[float, float]] = {"speed": {}, "incline": {}}  # value: seconds
        self.incline_time = 0.0  # incline × seconds, for the time-weighted average
        self.hr: list[float] = []

    def update(self, data: dict[str, float], now: float, when: datetime) -> None:
        speed = data.get("speed", 0)
        if speed > 0:
            dt = min(now - self.seen, 5)  # a gap in notifications is not movement
            incline = data.get("incline", 0)
            self.moving += dt
            self.incline_time += incline * dt
            self.last_moving = now
            self.end = when
            self.max_speed, self.max_incline = max(self.max_speed, speed), max(self.max_incline, incline)
            for k, v in (("speed", speed), ("incline", incline)):
                self.held[k][v] = self.held[k].get(v, 0) + dt
            if data.get("heart_rate"):
                self.hr.append(data["heart_rate"])
        self.seen = now
        for k in COUNTERS:
            if k in data:
                prev = self.last.get(k, 0)
                self.totals[k] += data[k] - prev if data[k] >= prev else data[k]
                self.last[k] = data[k]

    def summary(self) -> dict[str, float | str | None]:
        # None for counters this treadmill does not report.
        total = lambda k, nd=None: round(self.totals[k], nd) if k in self.last else None
        lowest = lambda k: min(
            [v for v, t in self.held[k].items() if t >= WORKOUT_MIN_HELD] or self.held[k] or [0]
        )
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "duration": round(self.moving),
            "distance": total("distance"),
            "calories": total("energy"),
            "elevation_gain": total("elevation_gain", 1),
            "min_speed": round(lowest("speed"), 2),
            # Time-weighted like min and max (the distance counter lags the belt speed).
            "average_speed": round(sum(v * t for v, t in self.held["speed"].items()) / self.moving, 2),
            "max_speed": round(self.max_speed, 2),
            "min_incline": round(lowest("incline"), 1),
            "average_incline": round(self.incline_time / self.moving, 1),
            "max_incline": round(self.max_incline, 1),
            "average_heart_rate": round(sum(self.hr) / len(self.hr)) if self.hr else None,
        }


def track_workout(
    w: Workout | None, data: dict[str, float], now: float, when: datetime
) -> tuple[Workout | None, Workout | None]:
    """Feed one sample; returns the workout in progress and one that just ended."""
    if w is None:
        return (Workout(data, now, when) if data.get("speed", 0) > 0 else None), None
    w.update(data, now, when)
    return (None, w) if now - w.last_moving > WORKOUT_IDLE_END else (w, None)


# Recorded sensor states are in display units; workouts use the treadmill's own.
HISTORY_KEYS = {
    "speed": (SpeedConverter, "km/h"),
    "incline": None,
    "distance": (DistanceConverter, "m"),
    "energy": None,
    "elevation_gain": (DistanceConverter, "m"),
    "heart_rate": None,
}


def workouts_from_history(states: dict[str, list], keys: dict[str, str]) -> list[Workout]:
    """Replay recorded sensor states (entity id -> states, keys: entity id -> data key)."""
    events = sorted(
        ((st.last_updated, keys[eid], st) for eid, sts in states.items() for st in sts),
        key=lambda e: e[0],
    )
    found: list[Workout] = []
    data: dict[str, float] = {}
    w: Workout | None = None
    t = events[0][0] if events else None
    for when, key, st in events:
        # Step through each second of movement, as live notifications would.
        while data.get("speed", 0) > 0 and t < when:
            w, done = track_workout(w, data, t.timestamp(), t)
            found += [done] if done else []
            t += timedelta(seconds=1)
        t = when
        if st.state == "unavailable":  # disconnected: the workout ends
            data.clear()
            found += [w] if w else []
            w = None
            continue
        try:
            value = float(st.state)
        except ValueError:
            continue
        if conv := HISTORY_KEYS[key]:
            value = conv[0].convert(value, st.attributes.get("unit_of_measurement", conv[1]), conv[1])
        data[key] = value
        w, done = track_workout(w, data, when.timestamp(), when)
        found += [done] if done else []
    return [x for x in [*found, w] if x and x.moving >= WORKOUT_MIN_TIME]


class Treadmill:
    """Holds the BLE connection to one treadmill."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        assert entry.unique_id is not None
        self.hass = hass
        self.entry = entry
        self.address = entry.unique_id
        self.name = entry.title
        self.data: dict[str, float] = {}
        # (min, max, step); replaced by the treadmill's own ranges on connect.
        self.speed_range = (0.8, 16.0, 0.1)
        self.incline_range = (0.0, 15.0, 1.0)
        self._client: BleakClient | None = None
        self._listeners: set[Callable[[], None]] = set()
        self._lock = asyncio.Lock()
        self._cp_future: asyncio.Future[int] | None = None
        self._has_control = False
        self._can_control = False
        self._write_response = True
        self._cache_cleared = False
        # Also at startup: only connect on an advertisement seen after setup, not on a
        # stale one from before Home Assistant (re)started.
        self._disconnected_at = monotonic_time_coarse()
        self.power_switch: str | None = entry.options.get(CONF_POWER_SWITCH) or None
        self.power_sensor: str | None = entry.options.get(CONF_POWER_SENSOR) or None
        self.shutting_down = False
        self.last_shutdown: str | None = None
        # Advertising nearby, so a command can connect on demand.
        self.in_range = bluetooth.async_address_present(hass, self.address, connectable=True)
        self.workouts: list[dict] = []
        # Who is on the treadmill: a person entity id, set by the Person select.
        self.person: str | None = None
        self._workout: Workout | None = None
        self._store: Store[list[dict]] = Store(
            hass, 1, f"{DOMAIN}.workouts_{self.address.replace(':', '').lower()}"
        )

    async def load_workouts(self) -> None:
        workouts = await self._store.async_load()
        if workouts is None:  # first start: recover what the recorder still holds
            workouts = [{**w.summary(), "person": None} for w in await self._recorded_workouts()]
            self._store.async_delay_save(lambda: self.workouts, 1)
        self.workouts = workouts

    async def _recorded_workouts(self) -> list[Workout]:
        if "recorder" not in self.hass.config.components:
            return []
        from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415

        reg = er.async_get(self.hass)
        keys = {
            eid: k for k in HISTORY_KEYS
            if (eid := reg.async_get_entity_id("sensor", DOMAIN, f"{self.address}_{k}"))
        }
        if "speed" not in keys.values():
            return []
        states = await get_instance(self.hass).async_add_executor_job(
            partial(
                history.get_significant_states, self.hass, dt_util.utcnow() - timedelta(days=30),
                None, list(keys), significant_changes_only=False,
            )
        )
        return await self.hass.async_add_executor_job(workouts_from_history, states, keys)

    def _track_workout(self) -> None:
        self._workout, done = track_workout(
            self._workout, self.data, monotonic_time_coarse(), dt_util.utcnow()
        )
        if done:
            self._end_workout(done)

    def _end_workout(self, w: Workout | None = None) -> None:
        if w is None:
            w, self._workout = self._workout, None
        if w is not None and w.moving >= WORKOUT_MIN_TIME:
            self.workouts.append({**w.summary(), "person": self.person})
            self.save_workouts()

    def save_workouts(self) -> None:
        self._store.async_delay_save(lambda: self.workouts, 1)

    @property
    def available(self) -> bool:
        return self._client is not None and self._client.is_connected

    def set_in_range(self, in_range: bool) -> None:
        if in_range != self.in_range:
            self.in_range = in_range
            self._update_listeners()

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    def _update_listeners(self) -> None:
        for cb in list(self._listeners):
            cb()

    async def try_connect(self) -> None:
        """Connect if possible; failures are expected while the treadmill is off."""
        if self.available or self._lock.locked():
            return
        # Wait for an advertisement newer than the last disconnect. A connect started
        # while the treadmill is still off or booting can hang for bleak's full 20 s
        # timeout before retrying; one started after it advertises takes under a second.
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
        if info is None or info.time <= self._disconnected_at:
            return
        try:
            await self.connect()
        except (BleakError, TimeoutError, HomeAssistantError) as err:
            _LOGGER.debug("Could not connect to %s: %s", self.address, err)

    async def connect(self) -> None:
        async with self._lock:
            if self.available:
                return
            device = bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            if device is None:
                raise HomeAssistantError(f"Treadmill {self.address} is not in range")
            for attempt in range(1, CONNECT_ATTEMPTS + 1):
                try:
                    async with asyncio.timeout(ATTEMPT_TIMEOUT):
                        client = await establish_connection(
                            BleakClientWithServiceCache,
                            device,
                            self.name,
                            disconnected_callback=self._on_disconnect,
                            max_attempts=1,
                        )
                    break
                except (BleakError, TimeoutError) as err:
                    if attempt == CONNECT_ATTEMPTS:
                        raise
                    _LOGGER.debug("Connect attempt %s to %s failed: %r", attempt, self.address, err)
                    device = bluetooth.async_ble_device_from_address(
                        self.hass, self.address, connectable=True
                    ) or device
            char = client.services.get_characteristic(CONTROL_POINT)
            if (char is None or client.services.get_characteristic(TREADMILL_DATA) is None) and not self._cache_cleared:
                # A connection cut off during discovery can leave an incomplete cached
                # GATT table (seen: control point missing). Rediscover once.
                _LOGGER.debug(
                    "%s: incomplete GATT table (%s characteristics), clearing cache",
                    self.address, len(client.services.characteristics),
                )
                self._cache_cleared = True
                await client.clear_cache()
                await client.disconnect()
                raise BleakError("Incomplete GATT services; cleared cache, reconnecting")
            try:
                await self._read_ranges(client)
                await self._read_device_info(client)
                # The spec says write-with-response, but some treadmills (e.g. Wellfit
                # TM029) only accept write-without-response: follow what it declares.
                self._can_control = char is not None
                self._write_response = char is None or "write" in char.properties
                await client.start_notify(TREADMILL_DATA, self._on_data)
                if self._can_control:
                    await client.start_notify(CONTROL_POINT, self._on_control_point)
            except BleakError:
                await client.disconnect()
                raise
            self._client = client
            self._has_control = False
        _LOGGER.debug("Connected to %s", self.address)
        self._update_listeners()

    async def _read_ranges(self, client: BleakClient) -> None:
        try:
            r = await client.read_gatt_char(SPEED_RANGE)
            self.speed_range = (
                int.from_bytes(r[0:2], "little") / 100,
                int.from_bytes(r[2:4], "little") / 100,
                int.from_bytes(r[4:6], "little") / 100 or 0.1,
            )
        except (BleakError, IndexError) as err:
            _LOGGER.debug("No supported speed range: %s", err)
        try:
            r = await client.read_gatt_char(INCLINE_RANGE)
            self.incline_range = (
                int.from_bytes(r[0:2], "little", signed=True) / 10,
                int.from_bytes(r[2:4], "little", signed=True) / 10,
                int.from_bytes(r[4:6], "little") / 10 or 1.0,
            )
        except (BleakError, IndexError) as err:
            _LOGGER.debug("No supported incline range: %s", err)

    async def _read_device_info(self, client: BleakClient) -> None:
        info = {}
        for key, uuid in (("manufacturer", MANUFACTURER_NAME), ("model", MODEL_NUMBER)):
            try:
                if value := (await client.read_gatt_char(uuid)).decode(errors="ignore").strip("\x00 "):
                    info[key] = value
            except BleakError:
                pass
        dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.entry.entry_id,
            connections={(CONNECTION_BLUETOOTH, self.address)},
            **info,
        )

    async def disconnect(self) -> None:
        if self._client is not None:
            await self._client.disconnect()

    def _on_disconnect(self, _client: BleakClient) -> None:
        _LOGGER.debug("Disconnected from %s", self.address)
        self._disconnected_at = monotonic_time_coarse()
        self._client = None
        self._end_workout()
        self._update_listeners()

    def _on_data(self, _char, data: bytearray) -> None:
        try:
            self.data.update(parse_treadmill_data(bytes(data)))
        except ValueError as err:
            _LOGGER.warning("%s", err)
            return
        self._track_workout()
        self._update_listeners()

    def _on_control_point(self, _char, data: bytearray) -> None:
        # Response indication: 0x80, request opcode, result code (0x01 = success).
        if len(data) >= 3 and data[0] == 0x80 and self._cp_future and not self._cp_future.done():
            self._cp_future.set_result(data[2])

    async def _write(self, payload: bytes) -> None:
        assert self._client is not None
        self._cp_future = self.hass.loop.create_future()
        await self._client.write_gatt_char(CONTROL_POINT, payload, response=self._write_response)
        try:
            async with asyncio.timeout(5):
                result = await self._cp_future
        except TimeoutError as err:
            raise HomeAssistantError("Treadmill did not answer the command") from err
        if result != 0x01:
            self._has_control = False
            raise HomeAssistantError(
                f"Treadmill rejected command 0x{payload[0]:02x} (result code {result})"
            )

    async def _command(self, payload: bytes) -> None:
        try:
            await self.connect()
            if not self._can_control:
                raise HomeAssistantError("This treadmill does not accept remote control")
            if not self._has_control:
                await self._write(b"\x00")  # Request Control
                self._has_control = True
            await self._write(payload)
        except (BleakError, TimeoutError) as err:
            raise HomeAssistantError(f"Treadmill command failed: {err}") from err

    async def set_speed(self, kmh: float) -> None:
        await self._command(b"\x02" + round(kmh * 100).to_bytes(2, "little"))

    async def set_incline(self, percent: float) -> None:
        await self._command(b"\x03" + round(percent * 10).to_bytes(2, "little", signed=True))

    async def start(self) -> None:
        await self._command(b"\x07")  # Start or Resume

    async def stop(self) -> None:
        await self._command(b"\x08\x01")  # Stop or Pause: 0x01 = stop

    # -- Power (smart plug) -------------------------------------------------

    @property
    def power_is_on(self) -> bool | None:
        st = self.hass.states.get(self.power_switch) if self.power_switch else None
        return None if st is None or st.state in ("unavailable", "unknown") else st.state == STATE_ON

    def _plug_watts(self) -> float | None:
        st = self.hass.states.get(self.power_sensor) if self.power_sensor else None
        try:
            return float(st.state) if st else None
        except ValueError:
            return None

    def _idle(self) -> bool:
        """Belt stopped, deck down and (with a power sensor) the motors quiet."""
        if self.available and (self.data.get("speed", 0) > 0 or self.data.get("incline", 0) > 0):
            return False
        if self.power_sensor:
            watts = self._plug_watts()
            return watts is not None and watts < POWER_IDLE_W
        return True

    async def _switch_plug(self, service: str) -> None:
        if not self.power_switch:
            raise HomeAssistantError("No power switch configured for this treadmill")
        await self.hass.services.async_call(
            "homeassistant", service, {ATTR_ENTITY_ID: self.power_switch}, blocking=True
        )

    async def power_on(self) -> None:
        if self.shutting_down:
            raise HomeAssistantError("The treadmill is powering off")
        await self._switch_plug("turn_on")

    async def power_off(self) -> None:
        """Stop the belt, wait until it is idle, then cut the power. Runs in the background."""
        if self.shutting_down:
            return
        self.shutting_down = True
        self._update_listeners()
        try:
            if self.available:
                try:
                    await self.stop()
                except HomeAssistantError as err:
                    _LOGGER.warning("Power-off: Stop failed (%s), waiting for the belt anyway", err)
            try:
                async with asyncio.timeout(POWER_OFF_TIMEOUT):
                    while not self._idle():
                        await asyncio.sleep(1)
            except TimeoutError:
                self.last_shutdown = "aborted: still moving"
                _LOGGER.warning(
                    "Power-off aborted: treadmill not idle after %s s (speed %s, incline %s, %s W)",
                    POWER_OFF_TIMEOUT, self.data.get("speed"), self.data.get("incline"), self._plug_watts(),
                )
                return
            await self._switch_plug("turn_off")
            self.last_shutdown = "ok"
        finally:
            self.shutting_down = False
            self._update_listeners()

    @callback
    def _power_changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if event.data["entity_id"] == self.power_switch and new and new.state == "off":
            # Unpowered: show it offline now instead of after Bluetooth's ~6 s
            # supervision timeout, and wait for a fresh advertisement to reconnect.
            self._disconnected_at = monotonic_time_coarse()
            self.in_range = False
            if (client := self._client) is not None:
                # Drop it now; the disconnect call itself waits on the dead link.
                self._client = None
                self.entry.async_create_background_task(
                    self.hass, client.disconnect(), f"{DOMAIN}_power_off_disconnect"
                )
        self._update_listeners()

    async def pause(self) -> None:
        await self._command(b"\x08\x02")  # Stop or Pause: 0x02 = pause

    async def reset(self) -> None:
        await self._command(b"\x01")
        self._has_control = False  # Reset releases control


class TreadmillEntity(Entity):
    """Base for entities fed by a Treadmill."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    # Controls stay usable while the treadmill is in range but not yet connected:
    # Home Assistant skips service calls to unavailable entities, which would stop
    # a command from triggering the on-demand connect.
    _control = False

    def __init__(self, treadmill: Treadmill, key: str, name: str) -> None:
        self._treadmill = treadmill
        self._key = key
        self._attr_name = name
        self._attr_unique_id = f"{treadmill.address}_{key}"
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, treadmill.address)},
            name=treadmill.name,
        )

    @property
    def available(self) -> bool:
        return self._treadmill.available or (self._control and self._treadmill.in_range)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._treadmill.add_listener(self.async_write_ha_state))


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the dashboard card and load it on every frontend page."""
    # The URL carries a content hash, so the file can be cached and still updates on change.
    tag = await hass.async_add_executor_job(
        lambda: hashlib.sha256(CARD_FILE.read_bytes()).hexdigest()[:8]
    )
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_FILE), cache_headers=True)]
    )
    add_extra_js_url(hass, f"{CARD_URL}?v={tag}")
    websocket_api.async_register_command(hass, ws_workouts)
    websocket_api.async_register_command(hass, ws_assign)
    websocket_api.async_register_command(hass, ws_delete)
    return True


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/workouts", vol.Required("device_id"): str}
)
@callback
def ws_workouts(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Return a treadmill's workout history, oldest first."""
    if tm := _ws_treadmill(hass, connection, msg):
        connection.send_result(msg["id"], tm.workouts)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/workouts/assign",
        vol.Required("device_id"): str,
        vol.Required("start"): str,
        vol.Required("person"): vol.Any(None, cv.entity_domain("person")),
    }
)
@callback
def ws_assign(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Set who did a workout, identified by its start time."""
    if not (tm := _ws_treadmill(hass, connection, msg)):
        return
    for w in tm.workouts:
        if w["start"] == msg["start"]:
            w["person"] = msg["person"]
            tm.save_workouts()
            tm._update_listeners()
            connection.send_result(msg["id"], w)
            return
    connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "No workout with this start time")


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/workouts/delete", vol.Required("device_id"): str, vol.Required("start"): str}
)
@websocket_api.require_admin
@callback
def ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Remove a workout, identified by its start time (e.g. a test run)."""
    if not (tm := _ws_treadmill(hass, connection, msg)):
        return
    kept = [w for w in tm.workouts if w["start"] != msg["start"]]
    if len(kept) == len(tm.workouts):
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "No workout with this start time")
        return
    tm.workouts[:] = kept
    tm.save_workouts()
    tm._update_listeners()
    connection.send_result(msg["id"])


def _ws_treadmill(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> Treadmill | None:
    device = dr.async_get(hass).async_get(msg["device_id"])
    for entry in hass.config_entries.async_entries(DOMAIN):
        if device and entry.entry_id in device.config_entries and entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "No treadmill with this device id")
    return None


async def async_setup_entry(hass: HomeAssistant, entry: TreadmillConfigEntry) -> bool:
    treadmill = entry.runtime_data = Treadmill(hass, entry)
    await treadmill.load_workouts()
    address = treadmill.address

    @callback
    def _reconnect(*_args) -> None:
        if not treadmill.available:
            entry.async_create_background_task(
                hass, treadmill.try_connect(), f"{DOMAIN}_connect"
            )

    @callback
    def _advertised(
        _info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange
    ) -> None:
        treadmill.set_in_range(True)
        _reconnect()

    # Home Assistant does not repeat callbacks for identical advertisements, so after
    # the treadmill is power-cycled the callback above may stay silent for minutes.
    # The check is cheap: try_connect only connects once a fresh advertisement exists.
    entry.async_on_unload(
        async_track_time_interval(hass, _reconnect, timedelta(seconds=2))
    )

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _advertised,
            bluetooth.BluetoothCallbackMatcher(address=address, connectable=True),
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
    )
    entry.async_on_unload(
        bluetooth.async_track_unavailable(
            hass, lambda _info: treadmill.set_in_range(False), address, connectable=True
        )
    )
    if watched := [e for e in (treadmill.power_switch, treadmill.power_sensor) if e]:
        entry.async_on_unload(
            async_track_state_change_event(hass, watched, treadmill._power_changed)
        )
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, treadmill.try_connect(), f"{DOMAIN}_connect")
    return True


async def _async_options_updated(hass: HomeAssistant, entry: TreadmillConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: TreadmillConfigEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.disconnect()
    return unloaded

"""Bluetooth FTMS treadmill integration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
import hashlib
import logging
from pathlib import Path

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from bluetooth_data_tools import monotonic_time_coarse

from homeassistant.components import bluetooth
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

DOMAIN = "ftms_treadmill"
PLATFORMS = [Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]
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
        # Also at startup: only connect on an advertisement seen after setup, not on a
        # stale one from before Home Assistant (re)started.
        self._disconnected_at = monotonic_time_coarse()
        # Advertising nearby, so a command can connect on demand.
        self.in_range = bluetooth.async_address_present(hass, self.address, connectable=True)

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
            try:
                await self._read_ranges(client)
                await self._read_device_info(client)
                # The spec says write-with-response, but some treadmills (e.g. Wellfit
                # TM029) only accept write-without-response: follow what it declares.
                char = client.services.get_characteristic(CONTROL_POINT)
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
        self._update_listeners()

    def _on_data(self, _char, data: bytearray) -> None:
        try:
            self.data.update(parse_treadmill_data(bytes(data)))
        except ValueError as err:
            _LOGGER.warning("%s", err)
            return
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
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TreadmillConfigEntry) -> bool:
    treadmill = entry.runtime_data = Treadmill(hass, entry)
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
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, treadmill.try_connect(), f"{DOMAIN}_connect")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TreadmillConfigEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.disconnect()
    return unloaded

# SPDX-License-Identifier: GPL-3.0-only
"""The PM5 for Concept2 apps (ErgData, EXR, ErgZone, Kinomap): a persona on the apps' radio.

The services and the advertisement follow Open Rowing Monitor's Pm5Peripheral.js and
app/peripherals/ble/pm5 (GPL-3.0), rewritten; the messages are in protocols/pm5.py.

- With the dongle (sets), the PM5 is a device of its own with its own Generic Access
  service, so an app that reads the device name after connecting sees "PM5 <serial>".
- Each connection gets each message the way it asked for it: on the message's own
  characteristic when it subscribed to that, else on the multiplexed one (0x0080).
- Status goes out on the rate the app chose (0x0034); stroke and end-of-workout messages
  go out when they happen.
- CSAFE commands on 0x0021 are answered on 0x0022, per connection. A workout the app
  programs (intervals, rests, splits) is rowed by the PM5's tracker (pm5_workout.py); "prepare
  to row" starts it, "terminate" ends it.
- Heart rate that an app writes to 0x0041 (from the strap paired with the phone) goes to
  `on_heart_rate`, so FTMS, ANT+, the session and the PM5 itself all see it.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from bumble.core import UUID
from bumble.device import Connection
from bumble.gatt import Characteristic, CharacteristicValue, Service
from bumble.profiles.gap import GenericAccessService

from ..metrics import Metrics
from ..protocols import advertising, pm5, pm5_workout
from ..protocols.pm5 import Char, Message
from ..waiting import within

if TYPE_CHECKING:
    from .ble import BleOutput

log = logging.getLogger(__name__)

PAYLOADS_LOGGED = 3  # the first messages of each kind to each app go in the log, then one in PAYLOADS_EVERY
PAYLOADS_EVERY = 50
DEFAULT_ADDRESS = "F2:C0:57:00:00:12"  # random static, next to the FTMS rower and the copy
MANUFACTURER = "Oarlink"

_READ = Characteristic.Properties.READ
_NOTIFY = Characteristic.Properties.NOTIFY
_WRITE = Characteristic.Properties.WRITE | Characteristic.Properties.WRITE_WITHOUT_RESPONSE


def _c2(short: int) -> UUID:
    return UUID(pm5.uuid(short))


def _padded(text: str, size: int) -> bytes:
    return text.encode("ascii")[:size].ljust(size, b"\0")


def advertisement(name: str) -> tuple[bytes, bytes]:
    """As a PM5: its name ("PM5 <serial> Row") and, in the scan response, its discovery UUID."""
    adv = advertising.GENERAL_DISCOVERABLE + advertising.ad(0x09, name.encode("ascii")[:26])
    scan_rsp = advertising.ad(0x07, _c2(Char.DISCOVERY_SERVICE).to_bytes(force_128=True))
    return adv, scan_rsp


class Pm5Persona:
    label = "PM5"
    priority = 2  # after the copy and the FTMS rower
    single = False

    def __init__(
        self,
        serial: str = pm5.DEFAULT_SERIAL,
        address: str = DEFAULT_ADDRESS,
        wall_clock: Callable[[], dt.datetime] = dt.datetime.now,
        end_after_s: float = pm5_workout.END_AFTER_S,
        min_strokes: int = pm5_workout.MIN_STROKES,
        on_heart_rate: Callable[[int], None] | None = None,
    ) -> None:
        self.serial = serial
        self.name = f"PM5 {serial}"
        self.address = address
        self.on_heart_rate = on_heart_rate
        self.own_gap = False
        self.services: list[Service] = []
        self.host: BleOutput | None = None
        self.tracker = pm5_workout.Pm5Tracker(wall_clock, end_after_s, min_strokes)
        self._subs_logged: dict[int, tuple[str, ...]] = {}
        self._payloads_logged: dict[tuple[int, Char], int] = {}
        self.wall_clock = wall_clock
        self.rate_s = pm5.SAMPLE_RATES_S[0]
        self.sent = 0
        self._csafe: dict[int, pm5.CsafeHandler] = {}
        self._queue: asyncio.Queue[Message | tuple[int, ...]] = asyncio.Queue()
        self._chars: dict[Char, Characteristic[Any]] = {}

    # ------------------------------------------------------------------ persona

    def advertisement(self) -> tuple[bytes, bytes]:
        return advertisement(f"{self.name} Row")

    def attach(self, host: BleOutput) -> None:
        self.host = host
        self.own_gap = host.sets  # with sets: its own device name; else the device's
        self._chars = {}

        def static(char: Char, value: bytes) -> Characteristic[Any]:
            c: Characteristic[Any] = Characteristic(_c2(char), _READ, Characteristic.READABLE, value)
            self._chars[char] = c
            return c

        def notify(char: Char) -> Characteristic[Any]:
            c: Characteristic[Any] = Characteristic(_c2(char), _NOTIFY, Characteristic.READABLE, b"")
            self._chars[char] = c
            return c

        info = Service(
            _c2(Char.INFO_SERVICE),
            [
                static(Char.MODEL, _padded("PM5", 16)),
                static(Char.SERIAL, self.serial.encode("ascii")),
                static(Char.HARDWARE, pm5.HARDWARE_REVISION.encode("ascii")),
                static(Char.FIRMWARE, _padded(pm5.FIRMWARE_REVISION, 20)),
                static(Char.MANUFACTURER, _padded(MANUFACTURER, 16)),
                static(Char.ERG_MACHINE_TYPE, bytes([pm5.ERG_MODEL_D])),
                Characteristic(
                    _c2(Char.LL_DLE),
                    _READ,
                    Characteristic.READABLE,
                    CharacteristicValue(read=self._read_dle),
                ),
            ],
        )
        receive: Characteristic[Any] = Characteristic(
            _c2(Char.CONTROL_RECEIVE),
            _WRITE,
            Characteristic.WRITEABLE,
            CharacteristicValue(write=self._on_csafe),
        )
        control = Service(_c2(Char.CONTROL_SERVICE), [receive, notify(Char.CONTROL_TRANSMIT)])
        sample_rate: Characteristic[Any] = Characteristic(
            _c2(Char.SAMPLE_RATE),
            _READ | Characteristic.Properties.WRITE,
            Characteristic.READABLE | Characteristic.WRITEABLE,
            CharacteristicValue(read=self._read_rate, write=self._write_rate),
        )
        rowing = Service(
            _c2(Char.ROWING_SERVICE),
            [
                notify(Char.GENERAL_STATUS),
                notify(Char.ADDITIONAL_STATUS),
                notify(Char.ADDITIONAL_STATUS_2),
                notify(Char.ADDITIONAL_STATUS_3),
                sample_rate,
                notify(Char.STROKE_DATA),
                notify(Char.ADDITIONAL_STROKE_DATA),
                notify(Char.SPLIT_DATA),
                notify(Char.ADDITIONAL_SPLIT_DATA),
                notify(Char.WORKOUT_SUMMARY),
                notify(Char.ADDITIONAL_WORKOUT_SUMMARY),
                static(Char.HEART_RATE_BELT, bytes(6)),
                notify(Char.FORCE_CURVE),
                notify(Char.LOGGED_WORKOUT),
                notify(Char.MULTIPLEXED),
            ],
        )
        heart_rate = Service(
            _c2(0x0040),
            [
                Characteristic(
                    _c2(0x0041),
                    _WRITE,
                    Characteristic.WRITEABLE,
                    CharacteristicValue(write=self._on_heart_rate),
                )
            ],
        )
        device_info = Service(
            UUID.from_16_bits(0x180A),
            [
                Characteristic(UUID.from_16_bits(0x2A24), _READ, Characteristic.READABLE, b"PM5"),
                Characteristic(
                    UUID.from_16_bits(0x2A25), _READ, Characteristic.READABLE, self.serial.encode()
                ),
                Characteristic(
                    UUID.from_16_bits(0x2A28), _READ, Characteristic.READABLE, pm5.FIRMWARE_REVISION.encode()
                ),
                Characteristic(
                    UUID.from_16_bits(0x2A29), _READ, Characteristic.READABLE, MANUFACTURER.encode()
                ),
            ],
        )
        self.services = [info, control, rowing, heart_rate, device_info]
        if self.own_gap:
            self.services.insert(0, GenericAccessService(self.name))

    def connected(self, connection: Connection) -> None:
        self._csafe[connection.handle] = self._csafe_handler()

    def disconnected(self, connection: Connection) -> None:
        self._csafe.pop(connection.handle, None)

    # ------------------------------------------------------------------ reads and writes

    def _read_dle(self, connection: Connection) -> bytes:
        mtu = getattr(connection, "att_mtu", 23)
        return min(max(mtu, 27), 251).to_bytes(2, "little")

    def _read_rate(self, _connection: Connection) -> bytes:
        return bytes([next(k for k, v in pm5.SAMPLE_RATES_S.items() if v == self.rate_s)])

    def _write_rate(self, _connection: Connection, value: bytes) -> None:
        if value and value[0] in pm5.SAMPLE_RATES_S:
            self.rate_s = pm5.SAMPLE_RATES_S[value[0]]
            log.info("PM5 status every %.2f s, as the app asks", self.rate_s)

    def _on_heart_rate(self, _connection: Connection, value: bytes) -> None:
        bpm = pm5.parse_heart_rate(bytes(value))
        log.debug("PM5 heart rate written by the app: %s -> %s", bytes(value).hex(), bpm)
        if bpm is None:
            log.debug("PM5 heart rate from the app not usable: %s", bytes(value).hex())
        elif self.on_heart_rate is not None:
            self.on_heart_rate(bpm)

    def _on_csafe(self, connection: Connection, value: bytes) -> None:
        log.debug("PM5 CSAFE from %s: %s", connection.peer_address, bytes(value).hex())
        handler = self._csafe.get(connection.handle)
        if handler is None:
            handler = self._csafe[connection.handle] = self._csafe_handler()
        host = self.host
        for frame in handler.write(bytes(value)):
            if host is not None:
                host.spawn(self._send_frame(connection, frame))

    def _csafe_handler(self) -> pm5.CsafeHandler:
        """One per connection, with its own plan under construction."""
        builder = pm5_workout.PlanBuilder()

        def on_commands(commands: tuple[pm5.CsafeCommand, ...]) -> None:
            for c in commands:
                log.debug("PM5 CSAFE command 0x%02X %s", c.command, c.data.hex())
                screen = c.command == pm5.PM_SET_SCREENSTATE and len(c.data) >= 2
                if screen and c.data[0] == pm5.SCREEN_WORKOUT and c.data[1] == pm5.SCREEN_PREPARE_TO_ROW:
                    self._queue_all(self.tracker.program(builder.build()))
                elif screen and c.data[0] == pm5.SCREEN_WORKOUT and c.data[1] == pm5.SCREEN_TERMINATE:
                    self._queue_all(self.tracker.terminate())
                else:
                    builder.command(c)

        return pm5.CsafeHandler(self.wall_clock, on_commands)

    def _queue_all(self, messages: list[Message]) -> None:
        for message in messages:
            self._queue.put_nowait(message)

    async def _send_frame(self, connection: Connection, frame: bytes) -> None:
        """A CSAFE answer, in pieces when it is longer than one notification."""
        host = self.host
        if host is None or host.device is None:
            return
        size = getattr(connection, "att_mtu", 23) - 3
        transmit = self._chars[Char.CONTROL_TRANSMIT]
        for i in range(0, len(frame), size):
            await host.device.notify_subscriber(connection, transmit, frame[i : i + size])

    # ------------------------------------------------------------------ data

    def update(self, metrics: Metrics) -> None:
        self._queue_all(self.tracker.update(metrics))
        curve = self.tracker.force_curve_due(metrics)
        if curve:
            self._queue.put_nowait(curve)

    async def run(self) -> None:
        """Status on the chosen rate; events in between, in order."""
        next_status = time.monotonic() + self.rate_s
        while True:
            try:
                item = await within(self._queue.get(), max(next_status - time.monotonic(), 0))
            except TimeoutError:
                for message in self.tracker.status():
                    await self._send(message)
                next_status = time.monotonic() + self.rate_s
                continue
            if isinstance(item, Message):
                await self._send(item)
            else:
                await self._send_force_curve(item)

    def _connections(self) -> list[Connection]:
        return self.host.connections(self) if self.host is not None else []

    def _log_subscriptions(self, connection: Connection) -> None:
        """Which characteristics an app subscribed to, logged when that changes: what it reads."""
        host = self.host
        if host is None:
            return
        subs = tuple(c.name for c, ch in self._chars.items() if host.subscribed(connection, ch))
        key = connection.handle
        if self._subs_logged.get(key) != subs:
            self._subs_logged[key] = subs
            log.info("PM5 app %s subscribes to: %s", connection.peer_address, ", ".join(subs) or "nothing")

    async def _notify(self, connection: Connection, char: Char, value: bytes) -> None:
        host = self.host
        if host is None or host.device is None:
            return
        # The first few messages of each kind to each app, to compare with a real PM5's
        key = (connection.handle, char)
        n = self._payloads_logged[key] = self._payloads_logged.get(key, 0) + 1
        if n <= PAYLOADS_LOGGED or n % PAYLOADS_EVERY == 0:
            log.info("PM5 to %s on %s (#%d): %s", connection.peer_address, char.name, n, value.hex())
        try:
            await host.device.notify_subscriber(connection, self._chars[char], value)
            self.sent += 1
        except Exception as exc:
            log.warning("PM5 message to %s failed: %s", connection.peer_address, exc)

    async def _send(self, message: Message) -> None:
        host = self.host
        if host is None:
            return
        own = self._chars.get(message.char)
        for connection in self._connections():
            self._log_subscriptions(connection)
            if message.direct is not None and own is not None and host.subscribed(connection, own):
                await self._notify(connection, message.char, message.direct)
            elif message.mux is not None and host.subscribed(connection, self._chars[Char.MULTIPLEXED]):
                await self._notify(connection, Char.MULTIPLEXED, message.mux)

    async def _send_force_curve(self, curve: tuple[int, ...]) -> None:
        host = self.host
        if host is None:
            return
        for connection in self._connections():
            if host.subscribed(connection, self._chars[Char.FORCE_CURVE]):
                for chunk in pm5.force_curve(curve, multiplexed=False):
                    await self._notify(connection, Char.FORCE_CURVE, chunk)
            elif host.subscribed(connection, self._chars[Char.MULTIPLEXED]):
                for chunk in pm5.force_curve(curve, multiplexed=True):
                    await self._notify(connection, Char.MULTIPLEXED, chunk)

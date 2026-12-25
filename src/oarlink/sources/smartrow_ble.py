# SPDX-License-Identifier: GPL-3.0-only
"""SmartRow pulley over Bluetooth (bleak on BlueZ, the central role).

Ported from SmartRowBridge's central.py (GPL-3.0): scanning on service 0x1234, the
connect/subscribe/reconnect loop, the guard against BlueZ's spurious disconnect events,
the writes one byte at a time, and the pulley rest (let go after 10 minutes without
rowing so it can switch itself off; look for it again after 90 s).

From PiRowFlo (smartrowtobleant.py, GPL-3.0): the init command, which resets the pulley,
is sent only at the first connection. After a reconnect it would wipe the session, and
after a rest the pulley starts at 0 anyway. Then "$" every second keeps it streaming. New
here: if a reconnected pulley sends nothing for a while, the init is sent after all; the
session manager absorbs the pulley's restart from 0, so the totals keep counting.

With the pulley copy for the SmartRow app (phase 5, after SmartRowBridge's central.py and
bridge.py): at the first connection the pulley's GATT table is described for the copy,
every notification goes to the copy untouched, and the app's writes come back untouched.
While the app is attached it drives the pulley, so Oarlink sends no init or KEYLOCK answers of its
own and does not let the pulley rest; Oarlink keeps decoding what it hears. Only the polls go on
once the app itself polls: the pulley streams for 2.4 s after a "$" (measured 24 Dec 2026), and
Rower.IQ on a Garmin sends one every 4 to 7 s, which left gaps of up to 5 s.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from .. import known_devices, raw_capture
from ..metrics import Capabilities
from ..protocols import smartrow as proto
from ..pulley import CharSpec, PulleyBridge, PulleySnapshot, ServiceSpec
from ..waiting import within
from . import Emit, ble_backend
from .scan import ScanHub

log = logging.getLogger(__name__)

RETRY_DELAY_S = 5.0
CONNECT_TIMEOUT_S = 10.0
WRITE_TIMEOUT_S = 5.0  # a write that takes longer is given up, so later writes are not held up
WRITE_GAP_S = 0.03  # between single-byte command writes
POLL_INTERVAL_S = 1.0  # "$" as PiRowFlo sends it; without it the pulley switches off after a minute
REST_CHECK_S = 15.0
REST_AFTER_S = 600.0  # 0: never let go of an idle pulley
REST_HOLD_S = 90.0
SILENCE_INIT_S = 5.0  # a reconnected pulley that sends nothing this long gets the init after all


_SKIP_SERVICES = {
    "00001800-0000-1000-8000-00805f9b34fb",  # Generic Access
    "00001801-0000-1000-8000-00805f9b34fb",  # Generic Attribute
}


@dataclass(frozen=True)
class _Forward:
    """A write from the SmartRow app, passed on exactly as it came."""

    handle: int
    data: bytes
    response: bool


POWER_HANDLE = (
    "A SmartRow Power Handle was found. Oarlink can't read it yet, so it looks on for another rower. "
    "Its owner can help: see SmartRow Power Handle in docs/rowers.md on Oarlink's GitHub page."
)


class PowerHandle(Exception):
    """Not a pulley after all: the address of the Power Handle that answered."""


def _describe(exc: BaseException) -> str:
    """Timeouts and some BlueZ errors have an empty message; name the type instead."""
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


class SmartRowSource:
    def __init__(
        self,
        adapter: str,
        address: str | None = None,
        exclude_addresses: tuple[str, ...] = (),
        rest_after_s: float = REST_AFTER_S,
        idle_s: Callable[[], float] = lambda: 0.0,
        hub: ScanHub | None = None,
        bridge: PulleyBridge | None = None,
    ) -> None:
        self.adapter = adapter
        self.hub = hub or ScanHub(adapter)  # shared with the heart rate strap
        self.address = address.upper() if address else None  # pinned after the first connection
        self.prefer = known_devices.Preference("rower")  # a pulley Oarlink knows goes first
        self.rssi: int | None = None
        self.exclude_addresses = {a.upper() for a in exclude_addresses}
        self.rest_after_s = rest_after_s
        self.idle_s = idle_s  # seconds without rowing, from the session (for the rest)
        self.name = "SmartRow"
        self.resting = False
        self.packets = 0
        self.bridge = bridge  # the pulley copy for the SmartRow app, if any
        if bridge is not None:
            bridge.to_pulley = self._forward_write
        self._write_response: dict[int, bool] = {}  # pulley handle -> write with response
        self._decoder = proto.SmartRowDecoder()
        self._client: BleakClient | None = None
        self._disconnected = asyncio.Event()
        self._writes: asyncio.Queue[bytes | _Forward] = asyncio.Queue()
        self._initialised_once = False
        self._challenge_requested = False
        self._last_packet = 0.0
        self._app_polls = False  # the attached app has started the stream (sent its first "$")
        self._app_wrote = 0.0
        self.problem: str | None = None  # for the alerts
        self.found_by_itself = False  # auto.py: a Power Handle ends the run, so another rower gets a turn
        self._power_handle = False

    @property
    def capabilities(self) -> Capabilities:
        return proto.CAPABILITIES

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    @property
    def driving(self) -> bool:
        """True unless the SmartRow app is attached to the copy and drives the pulley itself."""
        return self.bridge is None or not self.bridge.app_attached()

    # ------------------------------------------------------------------ scan and connect

    def _matches(self, device: BLEDevice, adv: AdvertisementData) -> bool:
        if device.address.upper() in self.exclude_addresses:
            return False  # our own virtual devices, advertising from the other adapter
        if self.address:
            return device.address.upper() == self.address
        return proto.SERVICE_UUID in (u.lower() for u in adv.service_uuids) and self.prefer.allows(
            device, adv
        )

    async def _scan(self) -> tuple[BLEDevice, AdvertisementData]:
        log.info("Looking on %s for the SmartRow pulley (pull the handle to wake it)", self.adapter)
        device, adv = await self.hub.find(self._matches)
        self.rssi = getattr(adv, "rssi", None)  # the signal when found, for the Devices page
        return device, adv

    async def _describe_pulley(self, client: BleakClient, device: BLEDevice, adv: AdvertisementData) -> None:
        """The pulley's GATT table, in handle order, so the copy has the pulley's layout on
        every run (BlueZ lists characteristics in no fixed order; iOS remembers a layout)."""
        services = []
        for service in sorted(client.services, key=lambda s: s.handle):
            if service.uuid.lower() in _SKIP_SERVICES:
                continue
            chars = []
            for char in sorted(service.characteristics, key=lambda c: c.handle):
                props = frozenset(char.properties)
                value = b""
                if "read" in props:
                    try:
                        value = bytes(await client.read_gatt_char(char))
                    except Exception as exc:
                        log.warning("Could not read %s: %s", char.uuid, _describe(exc))
                chars.append(CharSpec(char.uuid.lower(), char.handle, props, value))
            services.append(ServiceSpec(service.uuid.lower(), tuple(chars)))
        snapshot = PulleySnapshot(
            address=device.address.upper(),
            name=adv.local_name or device.name or "SmartRow",
            manufacturer_data=dict(adv.manufacturer_data),
            services=tuple(services),
        )
        log.info(
            "Pulley %r described for the copy: %s",
            snapshot.name,
            "; ".join(
                f"{s.uuid[4:8]}: "
                + ", ".join(f"{c.uuid[4:8]}[{'/'.join(sorted(c.properties))}]" for c in s.characteristics)
                for s in snapshot.services
            ),
        )
        assert self.bridge is not None
        self.bridge.pulley_described(snapshot)

    def _note_write_kinds(self, client: BleakClient) -> None:
        for service in client.services:
            for char in service.characteristics:
                props = set(char.properties)
                if {"write", "write-without-response"} & props:
                    self._write_response[char.handle] = "write-without-response" not in props

    async def _subscribe(self, client: BleakClient, emit: Emit) -> None:
        """The data characteristic; with a copy, every characteristic that notifies, for the app."""
        if self.bridge is None:
            await client.start_notify(proto.NOTIFY_CHAR_UUID, lambda c, d: self._notified(emit, c, d))
            return
        for service in client.services:
            if service.uuid.lower() in _SKIP_SERVICES:
                continue
            for char in service.characteristics:
                if {"notify", "indicate"} & set(char.properties):
                    data_char = char.uuid.lower() == proto.NOTIFY_CHAR_UUID
                    await client.start_notify(
                        char,
                        (lambda c, d: self._notified(emit, c, d))
                        if data_char
                        else (lambda c, d: self._to_app(c, d)),
                    )

    async def _connect(self, device: BLEDevice) -> BleakClient:
        self._disconnected.clear()
        client: BleakClient = ble_backend.client_factory(self.adapter)(
            device,
            disconnected_callback=lambda _: self._disconnected.set(),
            bluez={"adapter": self.adapter},
            timeout=CONNECT_TIMEOUT_S,
        )
        async with self.hub.paused():
            await client.connect()
        self._client = client
        self.address = device.address.upper()  # from now on, only this pulley
        log.info("Connected to SmartRow %s", device.address)
        return client

    # ------------------------------------------------------------------ data

    def _to_app(self, char: BleakGATTCharacteristic | None, data: bytearray) -> None:
        if self.bridge is not None and char is not None:
            self.bridge.from_pulley(char.handle, bytes(data))

    def _notified(self, emit: Emit, char: BleakGATTCharacteristic | None, data: bytearray) -> None:
        raw = bytes(data)
        raw_capture.SMARTROW.add(raw)  # kept beside the session as it came (<id>.smartrow.csv)
        self.packets += 1
        self._last_packet = asyncio.get_running_loop().time()
        self._to_app(char, data)  # first, untouched
        if proto.is_power_handle_reply(raw):
            if not self._power_handle:
                log.warning("%s: %s", raw.decode("ascii", "replace").strip(), POWER_HANDLE)
            self._power_handle = True
            self.problem = POWER_HANDLE
            self._disconnected.set()  # _hold looks
            return
        if not self.driving:
            pass  # the app answers the pulley itself
        elif proto.is_v3_version_reply(raw) and not self._challenge_requested:
            log.info(
                "V3 pulley (%s); asking for the KEYLOCK challenge", raw.decode("ascii", "replace").strip()
            )
            self._challenge_requested = True
            self._send(proto.CHALLENGE_REQUEST)
        elif b"KEYLOCK" in raw:
            log.info("Answering the V3 KEYLOCK challenge")
            self._send(proto.keylock_response(raw))
        for msg in self._decoder.feed(raw, self._last_packet):
            emit(msg)

    def _send(self, data: bytes) -> None:
        """Queue a command; it goes out one byte per write, as the pulley's own apps do."""
        for i in range(len(data)):
            self._writes.put_nowait(data[i : i + 1])

    def _forward_write(self, handle: int, data: bytes) -> None:
        """A write from the SmartRow app, to the pulley as it came."""
        self._writes.put_nowait(_Forward(handle, data, self._write_response.get(handle, True)))
        self._app_polls = self._app_polls or data == proto.POLL_COMMAND
        self._app_wrote = asyncio.get_running_loop().time()

    async def _write_loop(self) -> None:
        """Writes go out strictly in order."""
        while True:
            item = await self._writes.get()
            client = self._client
            if client is None or not client.is_connected:
                continue
            try:
                if isinstance(item, _Forward):
                    write = client.write_gatt_char(item.handle, item.data, response=item.response)
                else:
                    write = client.write_gatt_char(proto.WRITE_CHAR_UUID, item, response=False)
                await within(write, WRITE_TIMEOUT_S)
            except Exception as exc:
                log.warning("Write to the pulley failed: %s", _describe(exc))
            if isinstance(item, bytes) or len(item.data) == 1:
                await asyncio.sleep(WRITE_GAP_S)

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(POLL_INTERVAL_S)
            if self.connected and self._may_poll(asyncio.get_running_loop().time()):
                self._send(proto.POLL_COMMAND)

    def _may_poll(self, now: float) -> bool:
        """Always without an app. With one: only once it polls itself, and not within a second of
        something it wrote, so nothing comes between the bytes of a command of its own."""
        if self.driving:
            self._app_polls = False  # the next app starts the stream itself again
            return True
        return self._app_polls and now - self._app_wrote >= POLL_INTERVAL_S

    def _start_streaming(self, first: bool) -> None:
        self._challenge_requested = False
        if first and not self.driving:
            self._initialised_once = True  # the app initialises the pulley itself
        elif first:
            log.info("First connection: initialising (and so resetting) the pulley")
            self._send(proto.INIT_COMMAND)
            self._initialised_once = True

    # ------------------------------------------------------------------ main loop

    async def run(self, emit: Emit) -> None:
        loop = asyncio.get_running_loop()
        tasks = [asyncio.create_task(self._write_loop()), asyncio.create_task(self._poll_loop())]
        try:
            while True:
                try:
                    device, adv = await self._scan()
                    client = await self._connect(device)
                    self._note_write_kinds(client)
                    if self.bridge is not None and self.bridge.snapshot is None:
                        await self._describe_pulley(client, device, adv)
                    await self._subscribe(client, emit)
                except Exception as exc:
                    log.warning(
                        "SmartRow connection failed (%s); retrying in %.0f s", _describe(exc), RETRY_DELAY_S
                    )
                    await self._drop()
                    await asyncio.sleep(RETRY_DELAY_S)
                    continue
                self.resting = False
                connected_at = loop.time()
                self._start_streaming(first=not self._initialised_once)
                rest = await self._hold(client, connected_at)
                await self._drop()
                if self._power_handle:
                    self._pass_over(device.address.upper())
                    continue
                if rest:
                    log.info(
                        "No rowing for %.0f min: letting go of the pulley so it can switch off",
                        self.idle_s() / 60,
                    )
                    self.resting = True
                    await asyncio.sleep(REST_HOLD_S)
                else:
                    log.warning("SmartRow disconnected; searching again in %.0f s", RETRY_DELAY_S)
                    await asyncio.sleep(RETRY_DELAY_S)
        finally:
            for task in tasks:
                task.cancel()
            await self._drop()

    def _pass_over(self, address: str) -> None:
        """Go on without the Power Handle: it is no rower Oarlink knows, and no pulley to look for."""
        self._power_handle = self._initialised_once = False
        self.exclude_addresses.add(address)
        self.address = None
        if known_devices.ACTIVE is not None:
            known_devices.ACTIVE.forget("rower", address)
        if self.found_by_itself:
            raise PowerHandle(address)

    async def _hold(self, client: BleakClient, connected_at: float) -> bool:
        """Wait while connected. True when letting go for a rest, False when the link dropped."""
        loop = asyncio.get_running_loop()
        silence_checked = False
        while True:
            try:
                await within(self._disconnected.wait(), REST_CHECK_S if silence_checked else SILENCE_INIT_S)
            except TimeoutError:
                if not silence_checked:
                    silence_checked = True
                    if self._last_packet < connected_at and self.driving:
                        log.info("Pulley silent after reconnecting; sending the init after all")
                        self._send(proto.INIT_COMMAND)
                if (
                    self.driving  # never while the SmartRow app is attached
                    and self.rest_after_s > 0
                    and self.idle_s() >= self.rest_after_s
                    and loop.time() - connected_at >= self.rest_after_s
                ):
                    return True
                continue
            self._disconnected.clear()
            if self._power_handle:
                return False
            if not client.is_connected:
                return False
            # BlueZ can fire a disconnect callback while the link stays up (seen on a cold boot).
            log.info("Ignoring a spurious disconnect event; the pulley link is still up")

    async def _drop(self) -> None:
        client, self._client = self._client, None
        if client is not None and client.is_connected:
            try:
                await client.disconnect()
            except Exception as exc:
                log.warning("Disconnecting from the pulley failed: %s", _describe(exc))

# SPDX-License-Identifier: GPL-3.0-only
"""The copy of the SmartRow pulley, for the SmartRow app (Bumble, on the dongle).

From SmartRowBridge's peripheral.py and advertising.py (GPL-3.0): the copy has the
pulley's services and characteristics in the pulley's order, its name and its
manufacturer data (the pulley ID the app shows), and its own fixed address. It lives in
the same Bumble device as the FTMS rower (one controller, one GATT database) and is
advertised as a device of its own; gatt_views keeps each device's services to itself.

The copy is a persona of the apps' radio (ble.py); offer() adds it once the pulley has
been described.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from typing import TYPE_CHECKING, Any

from bumble.core import UUID
from bumble.device import Connection
from bumble.gatt import Characteristic, CharacteristicValue, Service
from bumble.profiles.gap import GenericAccessService

from ..metrics import Metrics
from ..protocols import advertising
from ..protocols import smartrow as proto
from ..pulley import CharSpec, PulleyBridge, PulleySnapshot, short_uuid

if TYPE_CHECKING:
    from .ble import BleOutput

log = logging.getLogger(__name__)

DEFAULT_ADDRESS = "F2:C0:57:00:00:11"  # random static, next to the FTMS rower's

_SKIP_SERVICES = {
    "00001800-0000-1000-8000-00805f9b34fb",  # Generic Access: Bumble has its own
    "00001801-0000-1000-8000-00805f9b34fb",  # Generic Attribute: idem
}
_PROPERTIES = {
    "broadcast": Characteristic.Properties.BROADCAST,
    "read": Characteristic.Properties.READ,
    "write-without-response": Characteristic.Properties.WRITE_WITHOUT_RESPONSE,
    "write": Characteristic.Properties.WRITE,
    "notify": Characteristic.Properties.NOTIFY,
    "indicate": Characteristic.Properties.INDICATE,
}


def _uuid(uuid: str) -> UUID:
    short = short_uuid(uuid)
    return UUID(uuid) if short is None else UUID.from_16_bits(short)


def advertisement(name: str, manufacturer_data: dict[int, bytes]) -> tuple[bytes, bytes]:
    """(advertising data, scan response) as the SmartRow app looks for: service 0x1234, the
    pulley's name, and its manufacturer data in the scan response."""
    adv = advertising.GENERAL_DISCOVERABLE + advertising.ad(0x03, struct.pack("<H", proto.SERVICE_UUID_16))
    adv, scan_rsp = advertising.with_name(adv, name)
    for company_id, payload in manufacturer_data.items():
        entry = advertising.ad(0xFF, struct.pack("<H", company_id) + payload)
        if len(scan_rsp) + len(entry) <= advertising.MAX_AD_LEN:
            scan_rsp += entry
    return adv, scan_rsp


def offer(host: BleOutput, bridge: PulleyBridge, address: str = DEFAULT_ADDRESS) -> None:
    """Add the copy to the apps' radio as soon as the pulley has been described."""

    async def add(snapshot: PulleySnapshot) -> None:
        await host.ready.wait()
        if not host.sets:
            log.warning("This radio has no extended advertising: no copy of the pulley for the SmartRow app")
            return
        if await host.add_persona(PulleyCopy(bridge, snapshot, address)):
            log.info("The SmartRow app can use the copy of the pulley")

    bridge.on_snapshot(lambda snapshot: host.spawn(add(snapshot)))


class PulleyCopy:
    """The copy's services, and which connections are the SmartRow app."""

    label = "copy of the pulley"
    priority = 0  # one SmartRow app; it goes first
    single = True
    app = "SmartRow app"  # for the log
    original = "pulley"

    def __init__(
        self, bridge: PulleyBridge, snapshot: PulleySnapshot, address: str = DEFAULT_ADDRESS
    ) -> None:
        self.bridge = bridge
        self.snapshot = snapshot
        self.address = address.upper()
        self.name = snapshot.name or "SmartRow"
        self.services: list[Service] = []
        self.host: BleOutput | None = None
        self.own_gap = False
        self._by_handle: dict[int, Characteristic[Any]] = {}  # pulley handle -> copy characteristic
        self._attached: set[int] = set()  # connection handles of the SmartRow app
        self._queue: asyncio.Queue[tuple[Characteristic[Any], bytes]] = asyncio.Queue()
        bridge.app_attached = lambda: bool(self._attached)
        bridge.to_app = self._from_pulley

    @property
    def attached(self) -> bool:
        return bool(self._attached)

    def advertisement(self) -> tuple[bytes, bytes]:
        return advertisement(self.name, self.snapshot.manufacturer_data)

    def attach(self, host: BleOutput) -> None:
        self.host = host
        self.services = []
        for service in self.snapshot.services:
            if service.uuid.lower() in _SKIP_SERVICES:
                continue
            chars = [self._characteristic(spec) for spec in service.characteristics]
            self.services.append(Service(_uuid(service.uuid), chars))
        self.own_gap = host.sets  # the app reads the pulley's name, not Oarlink's
        if self.own_gap:
            self.services.insert(0, GenericAccessService(self.name))

    def connected(self, connection: Connection) -> None:
        # the app attaches when it subscribes or writes; the source may get ready meanwhile
        if self.bridge.on_app_connected is not None:
            self.bridge.on_app_connected()

    def update(self, metrics: Metrics) -> None:
        pass  # the app gets the pulley's own notifications

    def _characteristic(self, spec: CharSpec) -> Characteristic[Any]:
        props = Characteristic.Properties(0)
        for name in spec.properties:
            props |= _PROPERTIES.get(name, Characteristic.Properties(0))
        permissions = Characteristic.Permissions(0)
        if "read" in spec.properties:
            permissions |= Characteristic.READABLE
        value: Any = spec.value
        if {"write", "write-without-response"} & spec.properties:
            permissions |= Characteristic.WRITEABLE
            cached = spec.value

            def on_write(connection: Connection, data: bytes, handle: int = spec.handle) -> None:
                self._attach(connection)
                self.bridge.from_app(handle, bytes(data))

            value = CharacteristicValue(read=lambda _c: cached, write=on_write)
        char: Characteristic[Any] = Characteristic(_uuid(spec.uuid), props, permissions, value)
        if {"notify", "indicate"} & spec.properties:
            char.on("subscription", self._on_subscription)
        self._by_handle[spec.handle] = char
        return char

    def _attach(self, connection: Connection) -> None:
        if connection.handle not in self._attached:
            self._attached.add(connection.handle)
            log.info(
                "%s attached (%s): it drives the %s now", self.app, connection.peer_address, self.original
            )
            if self.bridge.on_attach is not None:
                self.bridge.on_attach(True)

    def _on_subscription(self, connection: Connection, notify: bool, indicate: bool) -> None:
        if notify or indicate:
            self._attach(connection)

    def disconnected(self, connection: Connection) -> None:
        if connection.handle in self._attached:
            self._attached.discard(connection.handle)
            log.info(
                "%s let go (%s): Oarlink drives the %s again",
                self.app,
                connection.peer_address,
                self.original,
            )
            if not self._attached and self.bridge.on_attach is not None:
                self.bridge.on_attach(False)

    def _from_pulley(self, handle: int, data: bytes) -> None:
        char = self._by_handle.get(handle)
        if char is not None:
            self._queue.put_nowait((char, data))  # in order

    async def run(self) -> None:
        """Pass the pulley's notifications to the app, untouched and in order."""
        while True:
            char, data = await self._queue.get()
            device = self.host.device if self.host else None
            if not self._attached or device is None:
                continue
            try:
                if char.properties & Characteristic.Properties.NOTIFY:
                    await device.notify_subscribers(char, data)
                else:
                    await device.indicate_subscribers(char, data)
            except Exception as exc:
                log.warning("Forwarding to the %s failed: %s", self.app, exc)

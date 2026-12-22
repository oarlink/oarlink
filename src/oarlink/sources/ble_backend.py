# SPDX-License-Identifier: GPL-3.0-only
"""Which Bluetooth stack reads the sources on a radio: BlueZ (bleak), or Bumble beside the apps.

Normally the sources (rower, strap, seat pod) are read over BlueZ with bleak, on a radio of their
own. With one radio, Bumble holds it for the apps (an HCI user channel, so BlueZ can't use it):
then the sources are read through that same Bumble device, which the radio test of 21 Dec 2026
showed can serve an app and read a source at once (open point 14, step 2).

The sources keep using bleak's interface: a scanner that hands out (BLEDevice, AdvertisementData)
and a client with connect, services, start_notify, read_gatt_char and write_gatt_char. This module
gives them bleak's own classes, or the Bumble ones below with the same interface, per radio.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import struct
import uuid as uuidlib
from collections.abc import Callable
from typing import Any

from bleak import BleakClient, BleakScanner
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.descriptor import BleakGATTDescriptor
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection

from ..waiting import within

log = logging.getLogger(__name__)

_shared: dict[str, Any] = {}  # radio name -> the BleOutput whose Bumble device reads its sources

# Characteristic properties, Bumble's bits to bleak's names
_PROPERTIES = {
    0x01: "broadcast",
    0x02: "read",
    0x04: "write-without-response",
    0x08: "write",
    0x10: "notify",
    0x20: "indicate",
    0x40: "authenticated-signed-writes",
    0x80: "extended-properties",
}


def share(radio: str, output: Any) -> None:
    """Read this radio's sources through the Bumble device of this BleOutput."""
    _shared[radio] = output


def unshare(radio: str) -> None:
    _shared.pop(radio, None)


def shared(radio: str) -> bool:
    return radio in _shared


def scanner_factory(radio: str) -> Callable[..., Any]:
    if radio in _shared:
        output = _shared[radio]
        return lambda detected, **_kw: BumbleScanner(output, detected)
    return BleakScanner


def client_factory(radio: str) -> Callable[..., Any]:
    if radio in _shared:
        output = _shared[radio]
        return lambda device, **kw: BumbleClient(output, device, **kw)
    return BleakClient


async def _device(output: Any) -> Any:
    await output.ready.wait()
    if output.device is None:
        raise RuntimeError("the radio for the apps is not on")
    return output.device


# ------------------------------------------------------------------ advertisements


def _uuid16(v: int) -> str:
    return f"0000{v:04x}-0000-1000-8000-00805f9b34fb"


def _uuid_bytes(b: bytes) -> str:
    if len(b) == 2:
        return _uuid16(struct.unpack("<H", b)[0])
    if len(b) == 4:
        return f"{struct.unpack('<I', b)[0]:08x}-0000-1000-8000-00805f9b34fb"
    return str(uuidlib.UUID(bytes=bytes(b[::-1])))


class _Seen:
    """What one address has advertised so far: the advertisement and the scan response merged,
    as BlueZ does."""

    def __init__(self) -> None:
        self.name: str | None = None
        self.manufacturer: dict[int, bytes] = {}
        self.service_data: dict[str, bytes] = {}
        self.uuids: list[str] = []
        self.tx_power: int | None = None

    def add(self, structures: list[tuple[int, bytes]]) -> None:
        for kind, data in structures:
            data = bytes(data)
            if kind in (0x08, 0x09) and data:
                if kind == 0x09 or self.name is None:
                    self.name = data.decode("utf-8", "replace")
            elif kind == 0xFF and len(data) >= 2:
                self.manufacturer[struct.unpack("<H", data[:2])[0]] = data[2:]
            elif kind in (0x02, 0x03, 0x04, 0x05, 0x06, 0x07):
                size = {0x02: 2, 0x03: 2, 0x04: 4, 0x05: 4, 0x06: 16, 0x07: 16}[kind]
                for i in range(0, len(data) - size + 1, size):
                    u = _uuid_bytes(data[i : i + size])
                    if u not in self.uuids:
                        self.uuids.append(u)
            elif kind in (0x16, 0x20, 0x21):
                size = {0x16: 2, 0x20: 4, 0x21: 16}[kind]
                if len(data) >= size:
                    self.service_data[_uuid_bytes(data[:size])] = data[size:]
            elif kind == 0x0A and data:
                self.tx_power = struct.unpack("<b", data[:1])[0]


def _address_text(address: Any) -> str:
    return str(address).split("/")[0].upper()


class BumbleScanner:
    """Scans with the apps' Bumble device; the same calls as bleak's scanner for ScanHub."""

    def __init__(self, output: Any, detected: Callable[[BLEDevice, AdvertisementData], None]) -> None:
        self.output = output
        self.detected = detected
        self._seen: dict[str, _Seen] = {}
        self._device: Any = None

    def _on_advertisement(self, adv: Any) -> None:
        address = _address_text(adv.address)
        seen = self._seen.setdefault(address, _Seen())
        seen.add(list(getattr(adv.data, "ad_structures", [])))
        rssi = int(adv.rssi) if adv.rssi is not None else -127
        data = AdvertisementData(
            local_name=seen.name,
            manufacturer_data=dict(seen.manufacturer),
            service_data=dict(seen.service_data),
            service_uuids=list(seen.uuids),
            tx_power=seen.tx_power,
            rssi=rssi,
            platform_data=(adv,),
        )
        device = BLEDevice(address, seen.name, {"address": adv.address, "connectable": adv.is_connectable})
        self.detected(device, data)

    async def start(self) -> None:
        self._device = await _device(self.output)
        self._device.on("advertisement", self._on_advertisement)
        await self._device.start_scanning(active=True, filter_duplicates=False)

    async def stop(self) -> None:
        device, self._device = self._device, None
        if device is None:
            return
        device.remove_listener("advertisement", self._on_advertisement)
        with contextlib.suppress(Exception):
            await device.stop_scanning()


# ------------------------------------------------------------------ connections


class BumbleClient:
    """Connects with the apps' Bumble device; the calls the sources make on bleak's client."""

    def __init__(
        self,
        output: Any,
        device: BLEDevice | str,
        disconnected_callback: Callable[[Any], None] | None = None,
        timeout: float = 20.0,
        **_kw: Any,
    ) -> None:
        self.output = output
        self.device = device
        self.address = device if isinstance(device, str) else device.address
        self._disconnected_callback = disconnected_callback
        self.timeout = timeout
        self._connection: Any = None
        self._peer: Any = None
        self._services = BleakGATTServiceCollection()
        self._proxies: dict[int, Any] = {}  # bleak handle -> Bumble characteristic proxy
        self._subscribers: dict[int, Callable[[bytes], None]] = {}
        self._tasks: set[asyncio.Future[Any]] = set()  # coroutine callbacks still running

    @property
    def is_connected(self) -> bool:
        return self._connection is not None

    @property
    def services(self) -> BleakGATTServiceCollection:
        return self._services

    async def connect(self, **_kw: Any) -> bool:
        from bumble import hci
        from bumble.device import Peer

        bumble = await _device(self.output)
        target = (
            self.device.details.get("address")
            if isinstance(self.device, BLEDevice) and isinstance(self.device.details, dict)
            else None
        ) or hci.Address(self.address, hci.Address.RANDOM_DEVICE_ADDRESS)
        connection = await within(bumble.connect(target, timeout=self.timeout), self.timeout + 5)
        self._connection = connection
        connection.on("disconnection", self._on_disconnection)
        try:
            self._peer = Peer(connection)
            await self._discover()
        except BaseException:
            with contextlib.suppress(Exception):
                await connection.disconnect()
            self._connection = None
            raise
        return True

    def _on_disconnection(self, _reason: int) -> None:
        self._connection = None
        if self._disconnected_callback is not None:
            self._disconnected_callback(self)

    async def _discover(self) -> None:
        """Bumble's GATT table as bleak's: services by start handle; characteristics by their
        declaration handle, as BlueZ numbers them (so a copy's handles match either way)."""
        peer = self._peer
        collection = BleakGATTServiceCollection()
        for service in await peer.discover_services():
            bs = BleakGATTService(service, service.handle, _proxy_uuid(service.uuid))
            collection.add_service(bs)
            for char in await service.discover_characteristics():
                handle = char.handle - 1  # the declaration, before the value
                props = [name for bit, name in _PROPERTIES.items() if int(char.properties) & bit]
                bc = BleakGATTCharacteristic(char, handle, _proxy_uuid(char.uuid), props, lambda: 20, bs)  # type: ignore[arg-type]
                collection.add_characteristic(bc)
                self._proxies[handle] = char
                for desc in await char.discover_descriptors():
                    collection.add_descriptor(
                        BleakGATTDescriptor(desc, desc.handle, _proxy_uuid(desc.type), bc)
                    )
        self._services = collection

    def _proxy(self, spec: Any) -> tuple[Any, BleakGATTCharacteristic]:
        if isinstance(spec, BleakGATTCharacteristic):
            char: BleakGATTCharacteristic | None = spec
        elif isinstance(spec, int):
            char = self._services.get_characteristic(spec)
        else:
            char = self._services.get_characteristic(str(spec))
        if char is None or char.handle not in self._proxies:
            raise RuntimeError(f"no characteristic {spec}")
        return self._proxies[char.handle], char

    async def start_notify(self, spec: Any, callback: Callable[[Any, bytearray], Any], **_kw: Any) -> None:
        proxy, char = self._proxy(spec)

        def deliver(value: bytes) -> None:
            result = callback(char, bytearray(value))
            if asyncio.iscoroutine(result):
                task = asyncio.ensure_future(result)
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

        self._subscribers[char.handle] = deliver
        await proxy.subscribe(deliver, prefer_notify="notify" in char.properties)

    async def stop_notify(self, spec: Any) -> None:
        proxy, char = self._proxy(spec)
        deliver = self._subscribers.pop(char.handle, None)
        with contextlib.suppress(Exception):
            await proxy.unsubscribe(deliver)

    async def read_gatt_char(self, spec: Any, **_kw: Any) -> bytearray:
        proxy, _char = self._proxy(spec)
        return bytearray(await proxy.read_value())

    async def write_gatt_char(self, spec: Any, data: bytes | bytearray, response: bool | None = None) -> None:
        proxy, char = self._proxy(spec)
        if response is None:
            response = "write" in char.properties
        await proxy.write_value(bytes(data), with_response=response)

    async def disconnect(self) -> bool:
        connection = self._connection
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.disconnect()
        return True

    async def __aenter__(self) -> BumbleClient:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.disconnect()


def _proxy_uuid(u: Any) -> str:
    """A Bumble UUID as bleak writes them: lower case, 128-bit."""
    return _uuid_bytes(bytes(u.to_bytes()))

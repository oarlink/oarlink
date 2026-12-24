# SPDX-License-Identifier: GPL-3.0-only
"""A rower with a Bluetooth protocol of its own (oarlink.rowers): Domyos, Echelon, FitShow and others.

Found by its name or service, as qdomyos-zwift finds it; any of the known protocols, or one chosen.
After connecting: listen to the protocol's characteristics, write its start-up messages, and poll
when the protocol needs it to keep sending. A rower whose own service is missing but that offers
FTMS Rower Data (some newer models of the same name) is read as an FTMS rower.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from ..metrics import Capabilities
from ..protocols import ftms
from ..rowers import Decoder, Found, Protocol, registry
from . import Emit
from .ble_link import BleLink, describe
from .ftms_ble import SERVICE_UUID, start_if_silent
from .scan import ScanHub

log = logging.getLogger(__name__)

ROWER_DATA = "00002ad1-0000-1000-8000-00805f9b34fb"
TICK_S = 0.1
# "Rower(1234)" could be anyone's name: one that says it speaks FTMS is read that way
FTMS_FIRST = frozenset({"skandika"})


def protocol_for(
    device: BLEDevice, adv: AdvertisementData, protocols: list[Protocol] | None = None
) -> Protocol | None:
    """The protocol of this device: among `protocols`, or among those safe to find automatically."""
    name = adv.local_name or device.name or ""
    if protocols is None:
        says_ftms = SERVICE_UUID in (u.lower() for u in adv.service_uuids)
        protocols = [p for p in registry() if p.auto and not (says_ftms and p.id in FTMS_FIRST)]
    for protocol in protocols:
        if protocol.matches(name, list(adv.service_uuids)):
            return protocol
    return None


def is_brand_rower(device: BLEDevice, adv: AdvertisementData) -> bool:
    """A rower the automatic choice may take (one whose name no bike or treadmill shares)."""
    return protocol_for(device, adv) is not None


class BrandRowerSource:
    def __init__(
        self,
        adapter: str,
        hub: ScanHub | None = None,
        address: str | None = None,
        exclude: Callable[[], set[str]] = set,
        protocols: list[Protocol] | None = None,
    ) -> None:
        """`protocols`: the one chosen in Settings; None: any that is found automatically."""
        self.protocols = protocols
        self.protocol: Protocol | None = protocols[0] if protocols and len(protocols) == 1 else None
        self.link = BleLink(
            "rower", adapter, hub or ScanHub(adapter), self._matches, address, exclude, role="rower"
        )
        self.decoder: Decoder | None = None
        self.write_char: str | None = None
        self.write_response = True
        self.ftms: ftms.FtmsDecoder | None = None
        self._starting: asyncio.Task[None] | None = None  # (a task nobody holds can disappear)

    def _matches(self, device: BLEDevice, adv: AdvertisementData) -> bool:
        protocol = protocol_for(device, adv, self.protocols)
        if protocol is not None:
            self.protocol = protocol
        return protocol is not None

    @property
    def name(self) -> str:
        return self.protocol.label if self.protocol else "rower with its own Bluetooth protocol"

    @property
    def capabilities(self) -> Capabilities:
        if self.ftms is not None:
            return self.ftms.capabilities()
        if self.protocol is not None:
            return self.protocol.capabilities
        return Capabilities()

    @property
    def connected(self) -> bool:
        return self.link.connected

    async def run(self, emit: Emit) -> None:
        await self.link.run(lambda client: self.serve(client, emit))

    async def serve(self, client: BleakClient, emit: Emit) -> None:
        """Subscribe and start the rower; poll it while connected."""
        protocol = self.protocol
        assert protocol is not None
        loop = asyncio.get_running_loop()
        services = client.services
        service = next(
            (s for s in (protocol.service, *protocol.service_alt) if services.get_service(s)), None
        )
        if service is None and services.get_characteristic(ROWER_DATA):
            log.info("%s offers FTMS instead of its own service: read as an FTMS rower", protocol.label)
            self.ftms = ftms.FtmsDecoder()
            decoder_ftms = self.ftms
            heard = asyncio.Event()

            def on_rower_data(_c: Any, data: bytearray) -> None:
                heard.set()
                sample = decoder_ftms.feed(bytes(data), loop.time())
                if sample is not None:
                    emit(sample)

            await client.start_notify(ROWER_DATA, on_rower_data)
            self._starting = loop.create_task(start_if_silent(client, heard))
            return
        decoder = protocol.decoder()
        self.decoder = decoder
        writes = [w for w in (protocol.write, protocol.write_alt) if w]
        self.write_char = next((w for w in writes if services.get_characteristic(w)), protocol.write)
        self.write_response = self._confirmed(services, protocol)
        for char in protocol.notify:
            if services.get_characteristic(char) is None:
                log.debug("%s: no characteristic %s", protocol.label, char)
                continue
            await client.start_notify(char, self._handler(decoder, char, emit))
        name = (self.link.device_name or "").upper()
        start = decoder.start(Found(name, service or protocol.service, self.write_char))
        for message in protocol.init if start is None else start:
            await self._write(client, protocol, message)
            await asyncio.sleep(protocol.init_gap_s)
        log.info("%s started", protocol.label)
        asyncio.get_running_loop().create_task(self._poll(client, protocol, decoder))

    def _handler(self, decoder: Decoder, char: str, emit: Emit) -> Callable[[Any, bytearray], None]:
        def handle(_sender: Any, data: bytearray) -> None:
            try:
                messages = decoder.feed(char, bytes(data), asyncio.get_running_loop().time())
            except (IndexError, ValueError) as exc:  # a message of a kind not seen before
                log.debug("%s: message not understood (%s): %s", self.name, exc, bytes(data).hex(" "))
                return
            for msg in messages:
                emit(msg)

        return handle

    def _confirmed(self, services: Any, protocol: Protocol) -> bool:
        """Whether to write with the rower's confirmation: BlueZ sends either way whatever the rower
        offers, and a rower drops the kind it doesn't take without a word (the ProForm Sport RL only
        takes confirmed writes)."""
        char = services.get_characteristic(self.write_char) if self.write_char else None
        offered = getattr(char, "properties", ())
        confirmed, without = "write" in offered, "write-without-response" in offered
        return confirmed if confirmed != without else protocol.write_response

    async def _write(self, client: BleakClient, protocol: Protocol, message: bytes) -> None:
        if self.write_char is None:
            return
        try:
            await client.write_gatt_char(self.write_char, message, response=self.write_response)
        except Exception as exc:
            log.debug("%s: write failed (%s)", protocol.label, describe(exc))
            raise

    async def _poll(self, client: BleakClient, protocol: Protocol, decoder: Decoder) -> None:
        """Every TICK_S: what the decoder wants sent now; every poll_s: its poll."""
        loop = asyncio.get_running_loop()
        next_poll = loop.time()
        with contextlib.suppress(Exception):  # ends when the link drops
            while client.is_connected:
                now = loop.time()
                for message in decoder.due(now):
                    await self._write(client, protocol, message)
                if protocol.poll_s > 0 and now >= next_poll:
                    next_poll = now + protocol.poll_s
                    for message in decoder.poll():
                        await self._write(client, protocol, message)
                await asyncio.sleep(TICK_S)

# SPDX-License-Identifier: GPL-3.0-only
"""A Concept2 PM5 over Bluetooth: RowErg, SkiErg and BikeErg, with the force curve.

Found by the PM5's discovery service in its advertisement (or its name, "PM5 ..."); Oarlink's own
PM5 for apps is never taken for one. After connecting, the status rate is set to 100 ms and the
rowing messages are subscribed one by one, so the stroke phases come at that rate and the force
curve after each drive; with firmware from March 2026 or later that curve comes by distance as well,
and is used in place of the one by time. Nothing else is written: workouts are set on the PM5
or by an app.

Whether the PM5 lets a phone app stay connected beside Oarlink is not known yet; Concept2 apps can
use Oarlink's own PM5. The messages are read by protocols/pm5_reader.py.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from ..metrics import Capabilities
from ..protocols import pm5
from ..protocols.pm5 import Char
from ..protocols.pm5_reader import CAPABILITIES, SAMPLE_RATE_100MS, Pm5Decoder
from . import Emit
from .ble_link import BleLink, describe
from .scan import ScanHub

log = logging.getLogger(__name__)

DISCOVERY_UUID = pm5.uuid(Char.DISCOVERY_SERVICE).lower()
SUBSCRIBE = (
    Char.GENERAL_STATUS,
    Char.ADDITIONAL_STATUS,
    Char.ADDITIONAL_STATUS_2,
    Char.STROKE_DATA,
    Char.ADDITIONAL_STROKE_DATA,
    Char.FORCE_CURVE,
)


def is_pm5(device: BLEDevice, adv: AdvertisementData) -> bool:
    if DISCOVERY_UUID in (u.lower() for u in adv.service_uuids):
        return True
    name = adv.local_name or device.name or ""
    return name.startswith("PM5 ")


class Pm5Source:
    def __init__(
        self,
        adapter: str,
        hub: ScanHub | None = None,
        address: str | None = None,
        exclude: Callable[[], set[str]] = set,
    ) -> None:
        self.name = "Concept2 PM5"
        self.link = BleLink(
            "Concept2 PM5", adapter, hub or ScanHub(adapter), is_pm5, address, exclude, role="rower"
        )
        self.decoder = Pm5Decoder()

    @property
    def capabilities(self) -> Capabilities:
        return CAPABILITIES

    @property
    def connected(self) -> bool:
        return self.link.connected

    def on_notify(self, emit: Emit, char: int, data: bytes) -> None:
        for msg in self.decoder.feed(char, data, asyncio.get_running_loop().time()):
            emit(msg)

    async def run(self, emit: Emit) -> None:
        await self.link.run(lambda client: self.subscribe(client, emit))

    async def subscribe(self, client: BleakClient, emit: Emit) -> None:
        self.decoder.expect_distance_curve(False)
        await self._describe(client)
        rate = pm5.uuid(Char.SAMPLE_RATE)
        try:
            await client.write_gatt_char(rate, bytes([SAMPLE_RATE_100MS]), response=True)
        except Exception as exc:  # the PM5 then sends at its own rate (500 ms)
            log.warning("PM5: could not set the status rate to 100 ms: %s", describe(exc))
        for char in SUBSCRIBE:
            await client.start_notify(pm5.uuid(char), self._handler(emit, char))
        newer = Char.FORCE_CURVE_DISTANCE
        try:
            await client.start_notify(pm5.uuid(newer), self._handler(emit, newer))
        except Exception as exc:  # older firmware: the curve by time will do
            log.info("PM5: force curve by time (none by distance: %s)", describe(exc))
        else:
            self.decoder.expect_distance_curve(True)
            log.info("PM5: force curve by distance")

    def _handler(self, emit: Emit, char: int) -> Callable[[Any, bytearray], None]:
        def handle(_sender: Any, data: bytearray) -> None:
            self.on_notify(emit, char, bytes(data))

        return handle

    async def _describe(self, client: BleakClient) -> None:
        """Log the PM5's model, serial number and firmware (they help with reports)."""
        parts = []
        for char in (Char.MODEL, Char.SERIAL, Char.FIRMWARE):
            try:
                parts.append(
                    bytes(await client.read_gatt_char(pm5.uuid(char))).decode("ascii", "replace").strip()
                )
            except Exception:
                continue
        if parts:
            log.info("PM5: %s", ", ".join(p for p in parts if p))

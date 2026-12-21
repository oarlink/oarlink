# SPDX-License-Identifier: GPL-3.0-only
"""A WitMotion motion sensor (WT9011DCL-BT50, "WT901BLE..."), kept raw beside each session.

21 Dec 2026 (open point 5): on the handle on testdag 5 it showed every catch as one sharp peak,
50 of 51 strokes matched with the SmartRow's; next it may go on the rower's upper body (clamped
under the heart rate strap). For now Oarlink only keeps what it sends, every notification as it
came, in <id>.witmotion.csv (raw_capture.py), on the same clock as the pulley's and the pod's;
nothing is worked out from it live.

The protocol is WitMotion's own (their BLE 5.0 description and Python SDK): service ffe5, notify
ffe4, write ffe9; packets 0x55 0x61 + 18 bytes (acceleration, rotation rate, angles). The rate is
set to 50 Hz after unlocking (register 0x03 = 0x08) and not saved on the sensor: on testdag 5 the
built-in radio carried 50 Hz beside the SmartRow and the pod, and lost packets above that.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from .. import raw_capture
from .ble_link import BleLink
from .scan import ScanHub

log = logging.getLogger(__name__)

SERVICE = "0000ffe5-0000-1000-8000-00805f9a34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9a34fb"
WRITE = "0000ffe9-0000-1000-8000-00805f9a34fb"
UNLOCK = bytes([0xFF, 0xAA, 0x69, 0x88, 0xB5])
RATE_50HZ = bytes([0xFF, 0xAA, 0x03, 0x08, 0x00])
COMMAND_GAP_S = 0.1  # WitMotion's Android SDK waits about this long between two commands


def is_witmotion(device: BLEDevice, adv: AdvertisementData) -> bool:
    name = (adv.local_name or device.name or "").upper()
    return name.startswith("WT9") or SERVICE in {u.lower() for u in adv.service_uuids}


class WitMotion:
    def __init__(
        self,
        adapter: str,
        hub: ScanHub,
        address: str | None = None,
        exclude: Callable[[], set[str]] = set,
    ) -> None:
        self.link = BleLink("motion sensor", adapter, hub, is_witmotion, address, exclude)
        self.packets = 0

    @property
    def connected(self) -> bool:
        return self.link.connected

    def on_data(self, data: bytes) -> None:
        self.packets += 1
        raw_capture.WITMOTION.add(data)

    async def run(self) -> None:
        async def start(client: BleakClient) -> None:
            await client.start_notify(NOTIFY, lambda _c, d: self.on_data(bytes(d)))
            for command in (UNLOCK, RATE_50HZ):
                await client.write_gatt_char(WRITE, command, response=True)
                await asyncio.sleep(COMMAND_GAP_S)
            log.info("Motion sensor %s: 50 Hz, kept beside each session", self.link.device_name)

        await self.link.run(start)

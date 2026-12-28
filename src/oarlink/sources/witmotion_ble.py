# SPDX-License-Identifier: GPL-3.0-only
"""A WitMotion motion sensor (WT9011DCL-BT50, "WT901BLE..."), kept raw beside each session.

On the handle (20 Dec 2026) it showed the end of every drive as one sharp peak: 50 of 51 strokes
matched with the SmartRow's. The same recording through handle_strokes.py, with gravity taken out by
the sensor's own angles, gave 43 of the 45 strokes of its unbroken part (28 Dec 2026).
For now Oarlink only keeps what it sends, every notification as it came, in <id>.witmotion.csv
(raw_capture.py), on the same clock as the pulley's and the pod's; nothing is worked out from it live.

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
READ_BATTERY = bytes([0xFF, 0xAA, 0x27, 0x64, 0x00])  # answered with 55 71 64 00 and the value
BATTERY_ANSWER = bytes([0x55, 0x71, 0x64, 0x00])
BATTERY_EVERY_S = 300.0
# Hundredths of a volt -> %, from WitMotion's protocol page. 18 and 19 Dec 2026: 414 just charged
BATTERY_PCT = (
    (396, 100),
    (393, 90),
    (387, 75),
    (382, 60),
    (379, 50),
    (377, 40),
    (373, 30),
    (370, 20),
    (368, 15),
    (350, 10),
    (340, 5),
)
COMMAND_GAP_S = 0.1  # WitMotion's Android SDK waits about this long between two commands


def battery_pct(data: bytes) -> int | None:
    """The battery (%) when a notification holds the answer to READ_BATTERY, else None."""
    for i in range(0, len(data) - 5, 20):  # packets of 20 bytes, often several in one notification
        if data[i : i + 4] == BATTERY_ANSWER:
            value = int.from_bytes(data[i + 4 : i + 6], "little")
            return next((pct for above, pct in BATTERY_PCT if value >= above), 0) if value else None
    return None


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
        on_battery: Callable[[int], None] | None = None,
    ) -> None:
        self.link = BleLink("motion sensor", adapter, hub, is_witmotion, address, exclude)
        self.packets = 0
        self.on_battery = on_battery
        self._asking: asyncio.Task[None] | None = None

    @property
    def connected(self) -> bool:
        return self.link.connected

    def on_data(self, data: bytes) -> None:
        self.packets += 1
        raw_capture.WITMOTION.add(data)
        if self.on_battery is not None and (pct := battery_pct(data)) is not None:
            self.on_battery(pct)

    async def _ask_battery(self, client: BleakClient) -> None:
        while client.is_connected:
            try:
                await client.write_gatt_char(WRITE, READ_BATTERY, response=True)
            except Exception as exc:  # the link going down: its own watch reports that
                log.debug("Motion sensor: battery not asked (%s)", exc)
                return
            await asyncio.sleep(BATTERY_EVERY_S)

    async def run(self) -> None:
        async def start(client: BleakClient) -> None:
            await client.start_notify(NOTIFY, lambda _c, d: self.on_data(bytes(d)))
            for command in (UNLOCK, RATE_50HZ):
                await client.write_gatt_char(WRITE, command, response=True)
                await asyncio.sleep(COMMAND_GAP_S)
            if self._asking is not None:
                self._asking.cancel()
            self._asking = asyncio.create_task(self._ask_battery(client))
            log.info("Motion sensor %s: 50 Hz, kept beside each session", self.link.device_name)

        try:
            await self.link.run(start)
        finally:
            if self._asking is not None:
                self._asking.cancel()

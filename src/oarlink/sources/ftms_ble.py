# SPDX-License-Identifier: GPL-3.0-only
"""Any FTMS rower over Bluetooth, such as the WaterRower ComModule or a CityRow.

Ported from PiRowFlo's ftmsreader.py (GPL-3.0): found by the FTMS service in its
advertisement, or, for rowers that leave it out, by the names qdomyos-zwift knows them by;
devices that announce another machine type are skipped, and
so are Oarlink's own devices. Rower Data is read, and the Heart Rate Measurement when the
rower has a Heart Rate service (the ComModule does).

Some devices offer more than one Fitness Machine service with Rower Data (the SmartRow app has one
that only ever sends zeros and one with the real data): all are subscribed, and the first that sends
a non-zero value is used from then on. After PiRowFlo 1b8779c (GPL-3.0, Dec 2026).

A rower that sends no Rower Data in the first seconds is told to start, once, on its control point: some
are said to wait for that (qdomyos-zwift tells every rower). One that sends by itself, as the ComModule
does, is never written to.

A Technogym SkillRow has a service of its own beside FTMS, with each stroke's force curve: read too
(protocols/skillrow.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from ..metrics import Capabilities, Sample, StrokeEvent
from ..protocols import ftms, heartrate, skillrow
from ..waiting import within
from . import Emit
from .ble_link import BleLink, describe
from .scan import ScanHub

log = logging.getLogger(__name__)

SERVICE_UUID = "00001826-0000-1000-8000-00805f9b34fb"
ROWER_DATA_UUID = "00002ad1-0000-1000-8000-00805f9b34fb"
CONTROL_POINT_UUID = "00002ad9-0000-1000-8000-00805f9b34fb"
SILENT_S = 5.0  # without Rower Data for this long after subscribing: tell the rower to start
REQUEST_CONTROL, START_OR_RESUME = b"\x00", b"\x07"


# FTMS rowers that may leave the FTMS service out of their advertisement, by the start of their
# name (upper case), as qdomyos-zwift (GPL-3.0, src/devices/bluetooth.cpp, Dec 2026) knows them.
FTMS_ROWER_NAMES = (
    "CR 00", "KAYAKPRO", "WHIPR", "H-181-", "YOSUDA-RM", "FEIER-RM", "NICEDAY-RM", "YSD-RM", "S4 COMMS",
    "KS-WLT", "KS-HT-", "KS-WM10", "KS-ZJ-WM10PRO", "KS-MK-WM10PRO", "KS-JD-BRW01", "KS-JD-KRW01",
    "KS-MST-RW01", "I-ROWER", "FIT-RW-", "YS_R1PLUS", "YS_R1_", "MRK-CRYDN-", "MRK-R06-", "MRK-R15-",
    "MRK-R11S-", "YOROTO-RW-", "SF-RW", "SMARTROWER", "NORDLYS", "ROWER ", "COACH 2", "ROGUE CONSOLE ",
    "DFIT-L-R", "AIRBORNE-",
    "XEBEX",  # after INTARYNX/xesync
)  # fmt: skip
# Dyaco's rowers (Sole, Spirit, Xterra), likewise (devices/dyacomodels.h): the whole name, as "SR500" or
# "SR500 - 1A2B", because names this short are the start of other devices' names too.
DYACO_ROWER = re.compile(r"(SR500|SR550|CSC880|CSC900|CSC980|CVC800)(\s*-\s*[0-9A-F]{4})?")


def is_ftms_rower(device: BLEDevice, adv: AdvertisementData) -> bool:
    if SERVICE_UUID in (u.lower() for u in adv.service_uuids):
        service_data = next(
            (bytes(v) for k, v in adv.service_data.items() if k.lower() == SERVICE_UUID), None
        )
        return ftms.is_rower(service_data)
    name = (adv.local_name or device.name or "").upper()
    return name.startswith(FTMS_ROWER_NAMES) or DYACO_ROWER.fullmatch(name.strip()) is not None


async def start_if_silent(client: BleakClient, heard: asyncio.Event) -> None:
    """Tell a rower that sends nothing to start (FTMS 4.16.2: ask for control, then start or resume)."""
    with contextlib.suppress(TimeoutError):
        await within(heard.wait(), SILENT_S)
        return
    point = next(
        (
            c
            for s in client.services
            if s.uuid.lower() == SERVICE_UUID
            for c in s.characteristics
            if c.uuid.lower() == CONTROL_POINT_UUID
        ),
        None,
    )
    if point is None or not client.is_connected:
        return
    log.info("No Rower Data yet: telling the rower to start")
    try:
        # it must be listened to, or the rower refuses what is written to it
        await client.start_notify(point, lambda _c, d: log.info("The rower answers %s", bytes(d).hex(" ")))
        for message in (REQUEST_CONTROL, START_OR_RESUME):
            await client.write_gatt_char(point, message, response=True)
    except Exception as exc:  # it may still send by itself, once you row
        log.info("The rower doesn't take a start command (%s)", describe(exc))


class FtmsSource:
    def __init__(
        self,
        adapter: str,
        hub: ScanHub | None = None,
        address: str | None = None,
        exclude: Callable[[], set[str]] = set,
    ) -> None:
        self.name = "FTMS rower"
        self.link = BleLink(
            "FTMS rower", adapter, hub or ScanHub(adapter), is_ftms_rower, address, exclude, role="rower"
        )
        self.decoder = ftms.FtmsDecoder()
        self.heart_rate_errors = 0
        self.rower_chars = 0  # Rower Data characteristics on the connected rower
        self._active: int | None = None  # the handle of the one passed on; None: not chosen yet
        self._starting: asyncio.Task[None] | None = None  # (a task nobody holds can disappear)
        self.curves: skillrow.ForceCurve | None = None  # a SkillRow: its force curve

    @property
    def capabilities(self) -> Capabilities:
        caps = self.decoder.capabilities()
        return caps if self.curves is None else replace(caps, force_curve=True, force_relative=True)

    @property
    def connected(self) -> bool:
        return self.link.connected

    def on_rower_data(self, emit: Emit, data: bytes, handle: int | None = None) -> None:
        if handle is not None and self.rower_chars > 1:
            if self._active is None and any(data[2:]):
                self._active = handle  # the first that sends real data: from now on only this one
                log.info("Using the Rower Data characteristic at handle %d (it sends data)", handle)
            elif self._active is not None and handle != self._active:
                return
        sample = self.decoder.feed(data, asyncio.get_running_loop().time())
        if sample is not None:
            emit(sample)

    def on_heart_rate(self, emit: Emit, data: bytes) -> None:
        try:
            m = heartrate.parse(data)
        except ValueError:
            self.heart_rate_errors += 1
            return
        if heartrate.usable(m):
            emit(Sample(time=asyncio.get_running_loop().time(), heart_rate_bpm=m.bpm))

    async def _subscribe_curve(self, client: BleakClient, emit: Emit) -> None:
        """The SkillRow's own force curve, when the rower has it. Rowing goes on without."""
        self.curves = None
        if client.services.get_characteristic(skillrow.FORCE_UUID) is None:
            return
        curves = skillrow.ForceCurve()

        def handler(feed: Callable[[bytes, float], StrokeEvent | None]) -> Callable[[Any, bytearray], None]:
            def handle(_char: Any, data: bytearray) -> None:
                event = feed(bytes(data), asyncio.get_running_loop().time())
                if event is not None:
                    emit(event)

            return handle

        try:
            await client.start_notify(skillrow.FORCE_UUID, handler(curves.force))
            if client.services.get_characteristic(skillrow.STROKE_END_UUID) is not None:
                await client.start_notify(skillrow.STROKE_END_UUID, handler(curves.stroke_end))
        except Exception as exc:
            log.info("The rower doesn't give its force curve (%s)", describe(exc))
            return
        self.curves = curves
        log.info("The rower sends a force curve too (Technogym SkillRow)")

    async def run(self, emit: Emit) -> None:
        async def subscribe(client: BleakClient) -> None:
            chars = [
                c
                for s in client.services
                if s.uuid.lower() == SERVICE_UUID
                for c in s.characteristics
                if c.uuid.lower() == ROWER_DATA_UUID
            ]
            self.rower_chars, self._active = len(chars), None
            if len(chars) > 1:
                log.info(
                    "The rower has %d Rower Data characteristics: using the first that sends data", len(chars)
                )
            targets: list[Any] = list(chars) or [ROWER_DATA_UUID]  # (none listed: by uuid, as before)
            heard = asyncio.Event()

            def on_data(char: Any, data: bytearray) -> None:
                heard.set()
                self.on_rower_data(emit, bytes(data), getattr(char, "handle", None))

            for c in targets:
                await client.start_notify(c, on_data)
            if client.services.get_characteristic(heartrate.MEASUREMENT_UUID) is not None:
                await client.start_notify(
                    heartrate.MEASUREMENT_UUID, lambda _c, d: self.on_heart_rate(emit, bytes(d))
                )
                log.info("The rower relays heart rate too")
            await self._subscribe_curve(client, emit)
            self._starting = asyncio.get_running_loop().create_task(start_if_silent(client, heard))

        await self.link.run(subscribe)

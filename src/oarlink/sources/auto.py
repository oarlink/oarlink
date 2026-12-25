# SPDX-License-Identifier: GPL-3.0-only
"""Automatic choice of the rower: a SmartRow, then an S4 or Concept2 PM on USB, then a PM5 or FTMS rower.

- The S4 is recognised only by its USB identity (and confirmed by its "_WR_" answer once
  chosen); no serial port is probed.
- SmartRow, PM5 and FTMS rowers are recognised by the service in their advertisement, through
  the shared scanner, and only when there is a radio for them.
- A SmartRow wins over everything: when an S4 or an FTMS rower shows up first, a SmartRow
  gets a few seconds to show up too, and an FTMS rower is passed over for an S4.
- A SmartRow sleeps until the pulley moves, so it may show up only once rowing starts
  while the S4 was already chosen. Until the first stroke the search for a SmartRow goes
  on, and the S4 makes way for it.
- The choice is kept (the rower's address pinned) until a restart, or until the choice is
  changed on the web page; it is logged and shown in the status.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from .. import known_devices
from ..metrics import Capabilities
from ..protocols import smartrow
from ..waiting import within
from . import Emit, Source
from .brand_ble import is_brand_rower
from .ftms_ble import is_ftms_rower
from .pm5_ble import is_pm5
from .scan import ScanHub
from .smartrow_ble import PowerHandle, SmartRowSource

log = logging.getLogger(__name__)

POLL_S = 2.0
GRACE_S = 3.0

SourceFactory = Callable[[str, str | None], Source]  # (kind, address) -> source


def is_smartrow(_device: BLEDevice, adv: AdvertisementData) -> bool:
    return smartrow.SERVICE_UUID in (u.lower() for u in adv.service_uuids)


class AutoSource:
    def __init__(
        self,
        factory: SourceFactory,
        hub: ScanHub | None,
        s4_present: Callable[[], Awaitable[bool]],
        exclude: Callable[[], set[str]] = set,
        poll_s: float = POLL_S,
        grace_s: float = GRACE_S,
        may_switch: Callable[[], bool] = lambda: False,
        pm_usb_present: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        self.pm_usb_present = pm_usb_present  # a Concept2 PM on a USB cable
        self.factory = factory
        self.hub = hub  # None: no radio for Bluetooth rowers (one-radio setup)
        self.prefer = known_devices.Preference("rower")  # a rower Oarlink knows goes first
        self.s4_present = s4_present
        self.exclude = exclude
        self.poll_s = poll_s
        self.grace_s = grace_s
        self.may_switch = may_switch  # True until the first stroke: the S4 may still make way
        self.inner: Source | None = None
        self.chosen: tuple[str, str | None] | None = None
        self.problem: str | None = None  # a Power Handle was found
        self._passed_over: set[str] = set()

    @property
    def name(self) -> str:
        return f"{self.inner.name} (chosen automatically)" if self.inner else "looking for a rower"

    @property
    def capabilities(self) -> Capabilities:
        return self.inner.capabilities if self.inner else Capabilities()

    @property
    def connected(self) -> bool:
        return self.inner.connected if self.inner else False

    def _wanted(self, matcher: Callable[[BLEDevice, AdvertisementData], bool]) -> Callable[..., bool]:
        def wanted(device: BLEDevice, adv: AdvertisementData) -> bool:
            if device.address.upper() in {a.upper() for a in self.exclude()} | self._passed_over:
                return False
            return matcher(device, adv) and self.prefer.allows(device, adv)

        return wanted

    async def _smartrow_soon(self) -> tuple[str, str | None] | None:
        """Something else showed up first: give a SmartRow a moment to show up as well."""
        if self.hub is None:
            return None
        try:
            device, _ = await within(self.hub.find(self._wanted(is_smartrow)), self.grace_s)
        except TimeoutError:
            return None
        return "smartrow", device.address

    async def _poll_s4(self) -> tuple[str, str | None]:
        """A rower on USB: an S4, or a Concept2 PM on its cable."""
        while True:
            if await self.s4_present():
                return await self._smartrow_soon() or ("s4", None)
            if self.pm_usb_present is not None and await self.pm_usb_present():
                return await self._smartrow_soon() or ("pm_usb", None)
            await asyncio.sleep(self.poll_s)

    async def _find_ble(self) -> tuple[str, str | None]:
        assert self.hub is not None
        either = self._wanted(
            lambda d, a: is_smartrow(d, a) or is_pm5(d, a) or is_brand_rower(d, a) or is_ftms_rower(d, a)
        )
        device, adv = await self.hub.find(either)
        if is_smartrow(device, adv):
            return "smartrow", device.address
        if (found := await self._smartrow_soon()) is not None:
            return found
        if await self.s4_present():
            return "s4", None
        # a PM5 that also offers FTMS is read as a PM5 (that brings the force curve), and a rower with
        # its own protocol through that protocol, as qdomyos-zwift does
        if is_pm5(device, adv):
            return "pm5", device.address
        return ("ble_rower" if is_brand_rower(device, adv) else "ftms"), device.address

    async def choose(self) -> tuple[str, str | None]:
        log.info(
            "Looking for a rower: %s",
            "SmartRow, S4 or Concept2 PM on USB, PM5, rower with its own protocol or FTMS rower"
            if self.hub
            else "S4 or Concept2 PM on USB",
        )
        tasks = [asyncio.create_task(self._poll_s4())]
        if self.hub is not None:
            tasks.append(asyncio.create_task(self._find_ble()))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            return next(iter(done)).result()
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def run(self, emit: Emit) -> None:
        kind, address = await self.choose()
        while True:
            self.chosen = (kind, address)
            log.info("Chosen automatically: %s%s", kind, f" {address}" if address else "")
            self.inner = self.factory(kind, address)
            if isinstance(self.inner, SmartRowSource):
                self.inner.found_by_itself = True
            if kind != "s4" or self.hub is None:
                try:
                    await self.inner.run(emit)
                    return
                except PowerHandle as handle:  # look on: the rower may be another one
                    self.problem = getattr(self.inner, "problem", None)
                    self._passed_over.add(str(handle))
                    self.inner = None
                    kind, address = await self.choose()
                    continue
            found = await self._run_until_smartrow(self.inner, emit)
            if found is None:
                return
            kind, address = found
            log.info("A SmartRow showed up before the first stroke: it takes over from the S4")

    async def _run_until_smartrow(self, inner: Source, emit: Emit) -> tuple[str, str | None] | None:
        """Run the S4 while looking for a SmartRow; stop the S4 when one shows up in time."""
        assert self.hub is not None
        running = asyncio.create_task(inner.run(emit))
        looking = asyncio.create_task(self.hub.find(self._wanted(is_smartrow)))
        try:
            while self.may_switch():
                done, _ = await asyncio.wait(
                    {running, looking}, timeout=self.poll_s, return_when=asyncio.FIRST_COMPLETED
                )
                if running in done:
                    running.result()
                    return None
                if looking in done:
                    device, _ = looking.result()
                    return "smartrow", device.address
            looking.cancel()  # rowing started on the S4: it stays, and the scanner can rest
            await running
            return None
        finally:
            for task in (running, looking):
                task.cancel()
            for task in (running, looking):
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

# SPDX-License-Identifier: GPL-3.0-only
"""One BLE scanner per adapter, shared by everything that looks for a device.

SmartRowBridge let the pulley's scan hold a lock for as long as it searched, so the heart
rate strap could not be found while the pulley slept (review finding 5). Here every
search registers what it looks for; one scanner runs while anyone is waiting and hands
each advertisement to every search that matches it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from . import ble_backend

log = logging.getLogger(__name__)

START_RETRY_S = 5.0  # a scan that BlueZ refused (busy, adapter gone a moment) is tried again this often

Matcher = Callable[[BLEDevice, AdvertisementData], bool]
Found = tuple[BLEDevice, AdvertisementData]


class ScanHub:
    def __init__(self, adapter: str, scanner_factory: Callable[..., Any] | None = None) -> None:
        self.adapter = adapter
        # None: bleak, or Bumble when the radio is shared with the apps (ble_backend), chosen at
        # each start because the apps' radio is shared only once its output exists
        self._factory = scanner_factory
        self._waiting: list[tuple[Matcher, asyncio.Future[Found]]] = []
        self._scanner: Any = None
        self._lock = asyncio.Lock()
        self._paused = 0
        self._retries: set[asyncio.Task[None]] = set()  # restarts of the scan after a pause

    def _detected(self, device: BLEDevice, adv: AdvertisementData) -> None:
        for matcher, future in list(self._waiting):
            if not future.done():
                try:
                    if matcher(device, adv):
                        future.set_result((device, adv))
                except Exception:  # a broken matcher must not stop the others
                    log.exception("Scan matcher failed")

    async def find(self, matcher: Matcher) -> Found:
        """Wait until a device that matches shows up."""
        future: asyncio.Future[Found] = asyncio.get_running_loop().create_future()
        entry = (matcher, future)
        self._waiting.append(entry)
        try:
            await self._start_until_it_works()
            return await future
        finally:
            self._waiting.remove(entry)
            await self._stop_if_idle()

    async def _start_until_it_works(self) -> None:
        """BlueZ can refuse a scan ("InProgress", the adapter reset under it). That used to end
        the search, and with it the strap's or the seat pod's link for good."""
        failures = 0
        while True:
            try:
                await self._ensure_running()
                return
            except Exception as exc:
                failures += 1
                log.log(
                    logging.WARNING if failures == 1 else logging.DEBUG,
                    "Scanning on %s would not start (%s); trying again every %.0f s",
                    self.adapter,
                    exc,
                    START_RETRY_S,
                )
            await asyncio.sleep(START_RETRY_S)

    async def _ensure_running(self) -> None:
        async with self._lock:
            if self._scanner is None and not self._paused:
                factory = self._factory or ble_backend.scanner_factory(self.adapter)
                scanner = factory(self._detected, bluez={"adapter": self.adapter})
                await scanner.start()
                self._scanner = scanner
                log.debug("Scanning on %s", self.adapter)

    async def _stop_if_idle(self) -> None:
        async with self._lock:
            if self._scanner is not None and not self._waiting:
                scanner, self._scanner = self._scanner, None
                with contextlib.suppress(Exception):
                    await scanner.stop()
                log.debug("Stopped scanning on %s", self.adapter)

    @contextlib.asynccontextmanager
    async def paused(self) -> Any:
        """Stop scanning while connecting: some controllers abort a connection made during a
        scan. (The ComModule capture of 9 Dec 2026 has one le-connection-abort-by-local; its
        cause was not established.)"""
        async with self._lock:
            self._paused += 1
            if self._scanner is not None:
                scanner, self._scanner = self._scanner, None
                with contextlib.suppress(Exception):
                    await scanner.stop()
        try:
            yield
        finally:
            self._paused -= 1
            if self._waiting:
                try:
                    await self._ensure_running()
                except Exception as exc:  # the searches still wait: keep trying in the background
                    log.warning("Scanning on %s would not start again: %s", self.adapter, exc)
                    task = asyncio.get_running_loop().create_task(self._start_until_it_works())
                    self._retries.add(task)
                    task.add_done_callback(self._retries.discard)

    @property
    def scanning(self) -> bool:
        return self._scanner is not None

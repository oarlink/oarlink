# SPDX-License-Identifier: GPL-3.0-only
"""Keep one BLE device connected: find it, connect, subscribe, reconnect when it drops.

Shared by the FTMS rower and the heart rate strap. The SmartRow source has its own loop
because of the pulley's rest and init rules. After SmartRowBridge's central.py and
PiRowFlo's ftmsreader.py (both GPL-3.0).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from .. import known_devices
from ..waiting import within
from . import ble_backend
from .scan import ScanHub

log = logging.getLogger(__name__)

RETRY_DELAY_S = 5.0
QUIET_RETRY_S = 30.0  # while the device isn't needed now (heart rate comes another way)
SAY_EVERY = 20  # failed tries in a row: the first is a warning, then one line in this many
CONNECT_TIMEOUT_S = 10.0
DROP_TIMEOUT_S = 5.0  # letting go at a stop must not hold it up
HOLD_CHECK_S = 5.0  # how often a held link checks whether it is needed again


def describe(exc: BaseException) -> str:
    """Timeouts and some BlueZ errors have an empty message; name the type instead."""
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


class BleLink:
    """One device, pinned by address after the first connection."""

    def __init__(
        self,
        label: str,
        adapter: str,
        hub: ScanHub,
        matcher: Callable[[BLEDevice, AdvertisementData], bool],
        address: str | None = None,
        exclude: Callable[[], set[str]] = set,
        client_factory: Callable[..., BleakClient] | None = None,
        quiet: Callable[[], bool] = lambda: False,
        hold: Callable[[], bool] = lambda: False,
        role: str | None = None,
    ) -> None:
        self.label = label
        # "rower" or "seat_pod": a device Oarlink knows goes first (known_devices.Preference)
        self.prefer = known_devices.Preference(role) if role else None
        # True while the device must be left alone: not looked for, and let go when connected
        # (20 Dec 2026: the H10 by Bluetooth beside its ANT+ heart rate filled the Pi's radio)
        self.hold = hold
        self._held = False
        # True while the device isn't needed now: tried less often, failures not warned about
        # (13 Dec 2026: 61 "connecting failed" warnings for a strap whose heart rate came by ANT+)
        self.quiet = quiet
        self.failures = 0  # failed tries in a row
        self.adapter = adapter
        self.hub = hub
        self.matcher = matcher
        self.address = address.upper() if address else None
        # After a connection the device is looked for again by its address, or by its name when the
        # address changes over time (a phone or tablet passing a rower or heart rate on): such an
        # address was never found again until Oarlink restarted (PiRowFlo ff73636, 21 Dec 2026)
        self.pinned_name: str | None = None
        self.exclude = exclude  # addresses that are never this device (our own, the rower...)
        self.client: BleakClient | None = None
        self.device_name: str | None = None
        self.address_type: str | None = None  # "public" or "random", when the stack says
        self.rssi: int | None = None
        self._client_factory = client_factory

    @property
    def connected(self) -> bool:
        return self.client is not None and self.client.is_connected

    def _wanted(self, device: BLEDevice, adv: AdvertisementData) -> bool:
        address = device.address.upper()
        if address in {a.upper() for a in self.exclude()}:
            return False
        if self.pinned_name:
            return (adv.local_name or device.name) == self.pinned_name and self.matcher(device, adv)
        if self.address:
            return address == self.address
        return self.matcher(device, adv) and (self.prefer is None or self.prefer.allows(device, adv))

    async def run(self, on_connected: Callable[[BleakClient], Awaitable[None]]) -> None:
        """Forever: find, connect, call on_connected (subscribe), wait for the link to drop. When
        it is stopped the link is let go: BlueZ keeps a connection whose program ended, and the
        device can then not be found or connected again (22 Dec 2026, on the Pi)."""
        try:
            await self._run(on_connected)
        finally:
            with contextlib.suppress(Exception):
                await within(self.drop(), DROP_TIMEOUT_S)

    async def _run(self, on_connected: Callable[[BleakClient], Awaitable[None]]) -> None:
        while True:
            if self.hold():
                if not self._held:
                    self._held = True
                    log.info("%s: not needed now; left alone", self.label)
                await asyncio.sleep(HOLD_CHECK_S)
                continue
            self._held = False
            log.log(
                logging.INFO if self.failures == 0 else logging.DEBUG,
                "Looking for the %s on %s",
                self.label,
                self.adapter,
            )
            device, adv = await self.hub.find(self._wanted)
            disconnected = asyncio.Event()
            try:
                async with self.hub.paused():
                    factory = self._client_factory or ble_backend.client_factory(self.adapter)
                    client = factory(
                        device,
                        disconnected_callback=lambda _, ev=disconnected: ev.set(),
                        bluez={"adapter": self.adapter},
                        timeout=CONNECT_TIMEOUT_S,
                    )
                    await client.connect()
                self.client = client
                self.failures = 0
                self.address = device.address.upper()
                self.device_name = adv.local_name or device.name
                self.address_type = known_devices.address_type(device)
                rotating = known_devices.rotates(self.address, self.address_type)
                self.pinned_name = self.device_name if rotating and self.device_name else None
                rssi = getattr(adv, "rssi", None)
                self.rssi = rssi  # the signal when it connected, for the Devices page
                log.info(
                    "Connected to the %s %s [%s]%s",
                    self.label,
                    self.device_name,
                    device.address,
                    f" at {rssi} dBm" if rssi is not None else "",
                )
                await on_connected(client)
            except Exception as exc:  # keep trying
                self.failures += 1
                quiet = self.quiet()
                delay = QUIET_RETRY_S if quiet else RETRY_DELAY_S
                if self.failures == 1:
                    level = logging.INFO if quiet else logging.WARNING
                elif self.failures % SAY_EVERY == 0:
                    level = logging.INFO
                else:
                    level = logging.DEBUG
                log.log(
                    level,
                    "%s %s: connecting failed (%s), %d time(s) in a row; retrying every %.0f s%s",
                    self.label,
                    " ".join(filter(None, (adv.local_name or device.name, f"[{device.address}]"))),
                    describe(exc),
                    self.failures,
                    delay,
                    " (not needed now)" if quiet else "",
                )
                await self.drop()
                await asyncio.sleep(delay)
                continue
            released = False
            while True:
                try:
                    await within(disconnected.wait(), HOLD_CHECK_S)
                except TimeoutError:
                    if self.hold():
                        log.info("%s: not needed now; letting it go", self.label)
                        await self.drop()
                        released = True
                        break
                    continue
                disconnected.clear()
                if not client.is_connected:
                    break
                # BlueZ can fire a disconnect callback while the link stays up (seen on a cold boot).
                log.info("%s: ignoring a spurious disconnect event", self.label)
            self.client = None
            if released:
                continue
            log.warning("%s disconnected; looking again in %.0f s", self.label, RETRY_DELAY_S)
            await asyncio.sleep(RETRY_DELAY_S)

    async def drop(self) -> None:
        client, self.client = self.client, None
        if client is not None and client.is_connected:
            with contextlib.suppress(Exception):
                await client.disconnect()

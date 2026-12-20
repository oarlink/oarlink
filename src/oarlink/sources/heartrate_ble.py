# SPDX-License-Identifier: GPL-3.0-only
"""A Bluetooth heart rate strap (such as a Polar H10), the "ble_strap" heart rate source.

After SmartRowBridge's heartrate.py (GPL-3.0), with its review findings fixed: the strap is
found through the shared scanner, so it is found while the rower is still being looked
for; and a connection is closed when subscribing fails (BleLink.run drops it).

Not a rower source: it hands readings to `on_heart_rate(bpm, time, "ble_strap")`. A strap
is anything that advertises the Heart Rate service without being a rower: the ComModule
advertises Heart Rate too, so FTMS devices and the rower's own address are skipped.

Which strap (without heart_rate.strap_address): the one used before, kept in `memory`, at any
signal; another one only with a strong signal (STRONG_RSSI_DBM), so on the rower and not out in
the street, and only once no strap used before has been heard for KNOWN_GONE_S. On 16 December
2026, with the H10 off, Oarlink connected to a passer-by's Garmin Forerunner that broadcast its
heart rate; on 19 December, with the H10 around but busy, to a device that passed on its heart
rate ("nrf51422_HRM"), and kept to that one.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from .. import battery
from ..protocols import heartrate
from .ble_link import BleLink
from .scan import ScanHub

log = logging.getLogger(__name__)

SOURCE = "ble_strap"
_FTMS = "00001826-0000-1000-8000-00805f9b34fb"
_SMARTROW = "00001234-0000-1000-8000-00805f9b34fb"

HeartRateHandler = Callable[[int, float, str], None]

# A strap Oarlink hasn't used before must be this close: about a metre or two from the Pi
# [Afleiding: a chest strap on the rower; not measured yet, so the log says the RSSI it connects at]
STRONG_RSSI_DBM = -80
# A strap used before heard this recently: a new one waits (it may be a new strap, or one that
# passes on the old strap's heart rate)
KNOWN_GONE_S = 120.0


def is_strap(_device: BLEDevice, adv: AdvertisementData) -> bool:
    uuids = {u.lower() for u in adv.service_uuids}
    return heartrate.SERVICE_UUID in uuids and not uuids & {_FTMS, _SMARTROW}


class HeartRateStrap:
    def __init__(
        self,
        adapter: str,
        on_heart_rate: HeartRateHandler,
        hub: ScanHub | None = None,
        address: str | None = None,
        exclude: Callable[[], set[str]] = set,
        on_rr: Callable[[tuple[float, ...]], None] | None = None,
        quiet: Callable[[], bool] = lambda: False,
        on_battery: Callable[[str, int | None], None] | None = None,
        memory: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        hold: Callable[[], bool] = lambda: False,
    ) -> None:
        self.on_battery = on_battery  # (the strap's name, its battery %), at each connection
        self.memory = memory  # the straps used before (a JSON file), preferred over others
        self.known: dict[str, str] = self._load()  # address -> name
        self._too_far: set[str] = set()  # straps logged once as too far away
        self._waiting: set[str] = set()  # new straps logged once as waiting for the known ones
        self.clock = clock
        self._known_heard = clock()  # at the start a strap used before gets its chance first
        self.on_heart_rate = on_heart_rate
        self.on_rr = on_rr  # the beat-to-beat intervals (s) the strap sends, for HRV
        # quiet: heart rate comes another way now (an ANT+ strap, the rower): tried less often
        self.link = BleLink(
            "heart rate strap",
            adapter,
            hub or ScanHub(adapter),
            self.wanted,
            address,
            exclude,
            quiet=quiet,
            hold=hold,
        )
        self.errors = 0
        self.no_contact = 0
        self.last_rr_s: tuple[float, ...] = ()

    # ------------------------------------------------------------------ which strap

    def wanted(self, device: BLEDevice, adv: AdvertisementData) -> bool:
        """A strap used before at any signal; another one only close by."""
        if not is_strap(device, adv):
            return False
        address = device.address.upper()
        if address in self.known:
            self._known_heard = self.clock()
            return True
        rssi = getattr(adv, "rssi", None)
        if rssi is not None and rssi >= STRONG_RSSI_DBM:
            if self.known and self.clock() - self._known_heard < KNOWN_GONE_S:
                if address not in self._waiting:
                    self._waiting.add(address)
                    log.info(
                        "Heart rate: %s [%s] is a strap Oarlink hasn't used; it is taken once %s has "
                        "not been heard for %.0f s (or set it in Settings)",
                        adv.local_name or device.name or "a device",
                        address,
                        " or ".join(sorted(n or a for a, n in self.known.items())),
                        KNOWN_GONE_S,
                    )
                return False
            return True
        if address not in self._too_far:
            self._too_far.add(address)
            log.info(
                "Heart rate: %s [%s] at %s dBm is too far away for a strap Oarlink hasn't used; "
                "it is taken when it comes closer (or set it in Settings)",
                adv.local_name or device.name or "a device",
                address,
                rssi,
            )
        return False

    def _load(self) -> dict[str, str]:
        if self.memory is None:
            return {}
        try:
            data = json.loads(self.memory.read_text(encoding="utf-8"))
            return {str(a).upper(): str(n) for a, n in data.get("straps", {}).items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, AttributeError) as exc:
            log.warning("The heart rate straps used before could not be read (%s); starting afresh", exc)
            return {}

    def remember(self, address: str, name: str) -> None:
        """Keep the strap in use for next time (a new one is kept beside the old ones)."""
        address = address.upper()
        if self.known.get(address) == name:
            return
        self.known[address] = name
        if self.memory is None:
            return
        try:
            tmp = self.memory.with_name(self.memory.name + ".tmp")
            tmp.write_text(json.dumps({"straps": self.known}), encoding="utf-8")
            tmp.replace(self.memory)
        except OSError as exc:
            log.warning("The heart rate strap could not be remembered: %s", exc)

    @property
    def connected(self) -> bool:
        return self.link.connected

    def on_measurement(self, data: bytes) -> None:
        try:
            m = heartrate.parse(data)
        except ValueError:
            self.errors += 1
            return
        if not heartrate.usable(m):
            self.no_contact += 1  # strap off the chest: say nothing, so another source can take over
            return
        self.last_rr_s = m.rr_s
        self.on_heart_rate(m.bpm, asyncio.get_running_loop().time(), SOURCE)
        if m.rr_s and self.on_rr is not None:
            self.on_rr(m.rr_s)

    async def run(self) -> None:
        async def subscribe(client: BleakClient) -> None:
            await client.start_notify(heartrate.MEASUREMENT_UUID, lambda _c, d: self.on_measurement(bytes(d)))
            if self.link.address:
                self.remember(self.link.address, self.link.device_name or "")
            if self.on_battery is not None:
                name = getattr(self.link, "device_name", None) or "Heart rate strap"
                report = self.on_battery
                await battery.follow_level(client, lambda pct: report(name, pct))

        await self.link.run(subscribe)

# SPDX-License-Identifier: GPL-3.0-only
"""An ANT+ heart rate strap (such as a Polar H10), the "ant_strap" heart rate source.

Uses openant's HeartRate receiver on the shared stick. It pairs with the first strap it
hears (device number 0 = any), as PiRowFlo did; a device number pins one strap. Readings
come from openant's thread and are handed to the event loop.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from ..antstick import AntStick
from ..battery import ant_status
from ..threads import post

log = logging.getLogger(__name__)

SOURCE = "ant_strap"


class AntHeartRateStrap:
    def __init__(
        self,
        stick: AntStick,
        on_heart_rate: Callable[[int, float, str], None],
        device_number: int = 0,
        on_battery: Callable[[int | None, str | None], None] | None = None,
    ) -> None:
        self.on_battery = on_battery  # (battery %, ANT+ status), from the strap's page 7
        self.stick = stick
        self.on_heart_rate = on_heart_rate
        self.device_number = device_number
        self.found: int | None = None
        self.readings = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self.device: Any = None

    def start(self) -> None:
        """Open the receiving channel; call with the event loop running, before the stick starts."""
        from openant.devices.heart_rate import HeartRate

        self._loop = asyncio.get_running_loop()
        self.device = self.stick.add(HeartRate(self.stick.node, device_id=self.device_number))
        self.device.on_found = self._on_found
        self.device.on_device_data = self._on_data
        self.device.on_update = self.on_page  # every page, raw: for the battery page
        log.info(
            "Listening for an ANT+ heart rate strap%s", f" {self.device_number}" if self.device_number else ""
        )

    def _on_found(self) -> None:
        self.found = getattr(self.device, "device_id", None)
        log.info("ANT+ heart rate strap found (%s)", self.found)

    def on_page(self, page: bytes | list[int]) -> None:  # openant's thread
        """Page 7 (battery status): byte 1 the percentage (0xFF unknown), byte 3 the status."""
        data = bytes(page)
        if len(data) < 8 or (data[0] & 0x7F) != 7 or self._loop is None or self.on_battery is None:
            return
        pct = data[1] if data[1] <= 100 else None
        status, report = ant_status(data[3]), self.on_battery
        post(self._loop, lambda: report(pct, status))

    def _on_data(self, _page: int, _page_name: str, data: Any) -> None:  # openant's thread
        bpm = int(getattr(data, "heart_rate", 0) or 0)
        if bpm <= 0 or self._loop is None:
            return
        self.readings += 1
        loop = self._loop
        post(loop, lambda: self.on_heart_rate(bpm, loop.time(), SOURCE))

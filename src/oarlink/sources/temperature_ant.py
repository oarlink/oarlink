# SPDX-License-Identifier: GPL-3.0-only
"""An ANT+ temperature sensor (such as a Garmin Tempe) beside the rower: the room's temperature.

ANT+ Environment profile (device type 25), read with openant on the shared stick. Data page 1
carries the current temperature in bytes 6-7, a signed 16-bit value in 1/100 degrees C (openant's
own Environment reads it unsigned, so a temperature below zero is decoded here). It pairs with the
first sensor it hears (device number 0 = any); a device number pins one. A Tempe sends about every
2 seconds. Readings come from openant's thread and are handed to the event loop.

Checked on 13 Dec 2026 against the user's Tempe (device 19504, transmission type 5): pages 0 and
1 at about 0.5 Hz, 15.16 C from bytes 6-7 = 0x05EC. Its battery: common page 82, a status only (no
percentage). The user's Tempe sends it rarely: none in the first 6 minutes, "ok" after about 15
(Pi, 15 Dec 2026); it did not acknowledge a request for the page, so Oarlink just waits for it.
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

DEVICE_TYPE = 25  # ANT+ Environment
PERIOD = 8192  # 4 Hz: a receiver at this period also follows a sensor sending at 0.5 Hz
RF_FREQUENCY = 57


def temperature_c(page: bytes | list[int]) -> float | None:
    """The current temperature from an Environment data page 1; None for other pages."""
    data = bytes(page)
    if len(data) < 8 or data[0] != 1:
        return None
    return int.from_bytes(data[6:8], "little", signed=True) / 100


class AntTemperature:
    def __init__(
        self,
        stick: AntStick,
        on_temperature: Callable[[float, float], None],
        device_number: int = 0,
        on_battery: Callable[[str | None], None] | None = None,
    ) -> None:
        self.on_battery = on_battery  # the ANT+ battery status, from common page 82
        self.stick = stick
        self.on_temperature = on_temperature
        self.device_number = device_number
        self.found: int | None = None
        self.readings = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self.device: Any = None

    def start(self) -> None:
        """Open the receiving channel; call with the event loop running, before the stick starts."""
        from openant.devices.common import AntPlusDevice

        reader = self

        class _Environment(AntPlusDevice):  # type: ignore[misc]
            def on_data(self, data: Any) -> None:  # openant's thread
                reader._on_page(data)

        self._loop = asyncio.get_running_loop()
        self.device = self.stick.add(
            _Environment(
                self.stick.node,
                device_type=DEVICE_TYPE,
                device_id=self.device_number,
                period=PERIOD,
                name="temperature",
            )
        )
        self.device.on_found = self._on_found
        log.info(
            "Listening for an ANT+ temperature sensor%s",
            f" {self.device_number}" if self.device_number else "",
        )

    def _on_found(self) -> None:
        self.found = getattr(self.device, "device_id", None)
        log.info("ANT+ temperature sensor found (%s)", self.found)

    def _on_page(self, data: Any) -> None:  # openant's thread
        page = bytes(data)
        if len(page) >= 8 and page[0] == 82 and self.on_battery is not None and self._loop is not None:
            status, report = ant_status(page[7]), self.on_battery
            post(self._loop, lambda: report(status))
            return
        value = temperature_c(data)
        if value is None or self._loop is None:
            return
        self.readings += 1
        loop = self._loop
        post(loop, lambda: self.on_temperature(value, loop.time()))

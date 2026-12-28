# SPDX-License-Identifier: GPL-3.0-only
"""ANT+ outputs on the shared stick: an FE-C rower and a heart rate monitor.

openant calls on_tx_data from its thread at each transmission slot; it reads the latest
Metrics, which the event loop replaces as a whole (one reference assignment), so there is
no lock. The HRM channel only carries heart rate that does not already come from an ANT+
strap: a watch can listen to that strap itself, and a second copy would only confuse it.

The HRM channel is open only while it has such heart rate to send, and closed HRM_CLOSE_S after
that stops. An open ANT master channel stays on the air even when nothing new is sent (the
radio repeats its last message, and openant sends its common pages 80 and 81), so a receiver
that takes the first heart rate monitor it hears (a WaterRower S4's ANT+ receiver, gym
equipment, a watch looking for a new sensor) could lock on to an empty Oarlink monitor instead
of the rower's own strap, and show no heart rate (seen on the S4, 12 Dec 2026).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from openant.devices.common import AntPlusDevice

from ..antstick import AntStick
from ..metrics import Metrics
from ..protocols import antplus

log = logging.getLogger(__name__)


class _RowerFE(AntPlusDevice):  # type: ignore[misc]  # untyped base
    def __init__(
        self, node: Any, device_number: int, latest: Any, fe_state: antplus.FeState | None = None
    ) -> None:
        self._latest = latest
        self.transmissions = 0
        self.fe_state = fe_state or antplus.FeState()
        self.totals = antplus.RunningTotals()
        super().__init__(
            node,
            antplus.FE_DEVICE_TYPE,
            device_id=device_number,
            period=antplus.FE_PERIOD,
            rf_freq=antplus.RF_FREQUENCY,
            name="oarlink_fe",
            master=True,
        )
        common = self.data["common"]
        common.manufacturer_id = antplus.MANUFACTURER_WATERROWER
        common.model_no = antplus.MODEL_NUMBER
        common.serial_no = device_number

    def on_tx_data(self) -> list[int] | None:
        m = self._latest()
        if m is None:
            return None
        self.transmissions += 1
        return antplus.fe_page(self.totals.update(m), self._page_count, self.fe_state.update(m))


class _HeartRateMonitor(AntPlusDevice):  # type: ignore[misc]
    def __init__(self, node: Any, device_number: int, latest: Any) -> None:
        self._latest = latest
        self.beats = antplus.HeartBeats()
        self.transmissions = 0
        super().__init__(
            node,
            antplus.HRM_DEVICE_TYPE,
            device_id=device_number,
            period=antplus.HRM_PERIOD,
            rf_freq=antplus.RF_FREQUENCY,
            name="oarlink_hrm",
            master=True,
        )

    def on_tx_data(self) -> list[int] | None:
        m = self._latest()
        if m is None or m.heart_rate_bpm is None or m.heart_rate_source == "ant_strap":
            return None
        self.beats.advance(m.heart_rate_bpm, time.monotonic())
        self.transmissions += 1
        return antplus.hrm_page(m.heart_rate_bpm, self.beats, self._page_count)


HRM_CLOSE_S = 10.0  # the HRM channel closes this long after it last had heart rate to send


def _sends_heart_rate(m: Metrics | None) -> bool:
    return m is not None and m.heart_rate_bpm is not None and m.heart_rate_source != "ant_strap"


class AntOutput:
    """FE-C rower plus heart rate monitor. The stick is opened and started by the caller."""

    def __init__(
        self,
        stick: AntStick,
        device_number: int | None = None,
        heart_rate: bool = True,
        clock: Any = time.monotonic,
    ) -> None:
        self.name = "ANT+"
        self.stick = stick
        self.device_number = device_number or antplus.fe_device_number()
        self.hrm_number = antplus.hrm_device_number(self.device_number)
        self.heart_rate = heart_rate
        self.clock = clock
        self._latest: Metrics | None = None
        self.fe_state = antplus.FeState()  # with how long a pause may last (sessions.pause_min)
        self.fe: _RowerFE | None = None
        self.hrm: _HeartRateMonitor | None = None  # made the first time there is heart rate to send
        self.hrm_on = False  # its channel open (on the air)
        self._hr_seen: float | None = None  # when there was last heart rate for the HRM channel

    async def start(self) -> None:
        self.fe = self.stick.add(
            _RowerFE(self.stick.node, self.device_number, lambda: self._latest, self.fe_state)
        )
        log.info(
            "ANT+ FE-C rower %d%s",
            self.device_number,
            f"; heart rate monitor {self.hrm_number} while there is heart rate not from an ANT+ strap"
            if self.heart_rate
            else "",
        )

    def update(self, metrics: Metrics) -> None:
        self._latest = metrics
        if not self.heart_rate:
            return
        now = self.clock()
        # The channel is closed and opened again rather than removed: openant numbers a new channel
        # by how many it has, which a removed one in the middle would make clash.
        if _sends_heart_rate(metrics):
            self._hr_seen = now
            if self.hrm is None:
                self.hrm = self.stick.add(
                    _HeartRateMonitor(self.stick.node, self.hrm_number, lambda: self._latest)
                )
            elif not self.hrm_on:
                self.hrm.channel.open()
            if not self.hrm_on:
                self.hrm_on = True
                log.info(
                    "ANT+ heart rate monitor %d on (heart rate from %s)",
                    self.hrm_number,
                    metrics.heart_rate_source,
                )
        elif (
            self.hrm_on
            and self.hrm is not None
            and (self._hr_seen is None or now - self._hr_seen > HRM_CLOSE_S)
        ):
            self.hrm_on = False
            try:
                self.hrm.channel.close()
            except Exception:
                log.debug("Closing the ANT+ heart rate channel failed", exc_info=True)
            log.info("ANT+ heart rate monitor %d off (no heart rate to pass on)", self.hrm_number)

    async def stop(self) -> None:
        pass  # the stick closes the channels

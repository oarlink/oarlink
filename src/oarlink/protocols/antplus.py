# SPDX-License-Identifier: GPL-3.0-only
"""ANT+ data pages for a rower (FE-C, device type 17) and a heart rate monitor (type 120).

Pure functions: 8-byte payloads from Metrics. The radio side is openant (Tigge/openant,
MIT), which also sends the common pages 80 (manufacturer) and 81 (product).

Rewritten after PiRowFlo's antdongle.py/antfe.py (FortiusANT base, GPL-3.0), keeping what
was tested with Garmin watches there:

- page 16 carries no heart rate when it comes from the rower: PiRowFlo found the S4's value
  smoothed and 7 to 14 s behind the strap. Heart rate straight from a strap (ANT+ or BLE)
  does go in page 16 (decided 11 Dec 2026), with data source "heart rate monitor";
- page 22 byte 7 is 0x31, page 16 byte 7 is 0x34 while rowing (FE state IN USE, distance
  enabled). The FE state follows the FE profile (Rev 5.0, 6.1 and 6.3), as PiRowFlo does since
  a88fa18 (20 Dec 2026): READY before the first stroke, IN USE while rowing, FINISHED once the
  session is over. A Garmin Forerunner 970 ignored these states in PiRowFlo's test (December 2026);
  the profile says a display "should" start and stop its timer on them;
- the device number comes from /etc/machine-id with the same formula, so a watch that
  paired with PiRowFlo on this Pi finds Oarlink as the same rower.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import replace
from pathlib import Path

from ..metrics import Metrics, SessionState

FE_DEVICE_TYPE = 17
FE_PERIOD = 8192  # 4 Hz
HRM_DEVICE_TYPE = 120
HRM_PERIOD = 8070  # 4.06 Hz
RF_FREQUENCY = 57  # 2457 MHz

EQUIPMENT_ROWER = 0x16
PAGE16_CAPABILITIES = 0x04  # distance travelled enabled; the FE state goes in bits 4-6
PAGE22_FLAGS = 0x01  # as PiRowFlo sends it (0x31 while rowing), tested with Garmin watches
FE_READY, FE_IN_USE, FE_FINISHED = 2, 3, 4  # FE profile 6.1 (1 is ASLEEP, which a Pi never is)
# A pause this long ends the session, unless told otherwise: as long as Oarlink's recording waits
# (sessions.pause_min)
FE_FINISHED_AFTER_S = 120.0
MANUFACTURER_WATERROWER = 118
MODEL_NUMBER = 2875
FALLBACK_DEVICE_NUMBER = 57591  # FortiusANT's fixed number, when there is no machine id
DEVICE_NUMBER_ENV = "OARLINK_ANT_DEVICE_NUMBER"


def fe_device_number(machine_id_path: Path = Path("/etc/machine-id")) -> int:
    """1-65535, stable per Pi; the same formula as PiRowFlo's fe_device_number()."""
    override = os.environ.get(DEVICE_NUMBER_ENV) or os.environ.get("PIROWFLO_ANT_DEVICE_NUMBER")
    if override:
        return int(override)
    try:
        machine_id = machine_id_path.read_text().strip()
    except OSError:
        return FALLBACK_DEVICE_NUMBER
    return int(hashlib.sha256(machine_id.encode()).hexdigest(), 16) % 65535 + 1


def hrm_device_number(fe_number: int) -> int:
    return fe_number % 65535 + 1


def _speed_mm_s(m: Metrics) -> int:
    pace = m.pace_s_per_500m
    if not pace or not m.moving:
        return 0
    return min(0xFFFE, round(500 / pace * 1000))


STRAP_SOURCES = frozenset({"ant_strap", "ble_strap", "pm5_app"})  # pm5_app: a strap, via the phone
HR_SOURCE_HRM = 0x01  # page 16 byte 7 bits 0-1, FE-C profile: 1 = heart rate monitor [not checked on a watch]


class FeState:
    """The FE state for each message: READY until the first stroke, IN USE while rowing and
    pausing, FINISHED after a reset or a pause of finished_after_s, until the next stroke."""

    def __init__(self) -> None:
        self.rowed = False
        self.paused_since: float | None = None
        self.finished_after_s = FE_FINISHED_AFTER_S

    def update(self, m: Metrics) -> int:
        if m.state is SessionState.ROWING:
            self.rowed, self.paused_since = True, None
            return FE_IN_USE
        if not self.rowed:
            return FE_READY
        if m.state is SessionState.WAITING:  # reset after rowing: a new session starts with a stroke
            return FE_FINISHED
        if self.paused_since is None:
            self.paused_since = m.time
        return FE_FINISHED if m.time - self.paused_since >= self.finished_after_s else FE_IN_USE


class RunningTotals:
    """Distance, time and strokes that never step back. The pages carry rolling counters and a
    watch adds up their differences, so a total that an app's reset puts back to 0 would read as
    up to 255 m or strokes more. After a reset the count goes on from where it was."""

    def __init__(self) -> None:
        self._last = (0.0, 0.0, 0)
        self._before = (0.0, 0.0, 0)

    def update(self, m: Metrics) -> Metrics:
        now = (m.distance_m, m.elapsed_s, m.strokes)
        if any(n < last for n, last in zip(now, self._last, strict=True)):
            distance, elapsed, strokes = self._before
            self._before = (distance + self._last[0], elapsed + self._last[1], strokes + self._last[2])
        self._last = now
        distance, elapsed, strokes = self._before
        return replace(
            m,
            distance_m=distance + m.distance_m,
            elapsed_s=elapsed + m.elapsed_s,
            strokes=strokes + m.strokes,
        )


def page16(m: Metrics, state: int = FE_IN_USE) -> list[int]:
    """General FE Data: elapsed time (0.25 s, rolls over at 64 s), distance (m, rolls over
    at 256), speed (0.001 m/s), heart rate only when it comes straight from a strap."""
    elapsed = int(m.elapsed_s * 4) % 256
    distance = int(m.distance_m) % 256
    speed = _speed_mm_s(m)
    heart, flags = 0xFF, state << 4 | PAGE16_CAPABILITIES
    if m.heart_rate_bpm and m.heart_rate_source in STRAP_SOURCES:
        heart, flags = min(0xFE, m.heart_rate_bpm), flags | HR_SOURCE_HRM
    return [16, EQUIPMENT_ROWER, elapsed, distance, speed & 0xFF, speed >> 8, heart, flags]


def page22(m: Metrics, state: int = FE_IN_USE) -> list[int]:
    """Rower data: stroke count (rolls over at 256), cadence (strokes/min), power (W)."""
    strokes = m.strokes % 256
    cadence = min(0xFE, round(m.stroke_rate_spm or 0))
    power = min(0xFFFE, max(0, round(m.power_w or 0)))
    return [22, 0xFF, 0xFF, strokes, cadence, power & 0xFF, power >> 8, state << 4 | PAGE22_FLAGS]


def fe_page(m: Metrics, count: int, state: int = FE_IN_USE) -> list[int]:
    """The data page for transmission number `count`: 16 and 22 take turns, two each."""
    return page22(m, state) if count % 4 >= 2 else page16(m, state)


class HeartBeats:
    """Heart beat event time and count for the HRM pages, made from a heart rate in bpm."""

    def __init__(self) -> None:
        self.count = 0
        self.event_time_s = 0.0
        self.previous_time_s = 0.0
        self._last_now: float | None = None

    def advance(self, bpm: int, now: float) -> None:
        if self._last_now is None:
            self._last_now = now
            self.event_time_s = now
            return
        interval = 60.0 / bpm
        while now - self.event_time_s >= interval:
            self.previous_time_s = self.event_time_s
            self.event_time_s += interval
            self.count = (self.count + 1) % 256
        self._last_now = now


def hrm_page(bpm: int, beats: HeartBeats, count: int) -> list[int]:
    """Heart rate page 4 (previous beat time) with the page change toggle every 4 messages."""
    toggle = 0x80 if (count // 4) % 2 else 0x00
    event = int(beats.event_time_s * 1024) & 0xFFFF
    previous = int(beats.previous_time_s * 1024) & 0xFFFF
    return [
        4 | toggle,
        0xFF,  # manufacturer specific
        previous & 0xFF,
        previous >> 8,
        event & 0xFF,
        event >> 8,
        beats.count,
        max(0, min(0xFF, bpm)),
    ]

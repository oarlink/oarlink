# SPDX-License-Identifier: GPL-3.0-only
"""ANT+ data pages for a rower (FE-C, device type 17) and a heart rate monitor (type 120).

Pure functions: 8-byte payloads from Metrics. The radio side is openant (Tigge/openant,
MIT), which also sends the common pages 80 (manufacturer) and 81 (product).

Rewritten after PiRowFlo's antdongle.py/antfe.py (FortiusANT base, GPL-3.0), keeping what
was tested with Garmin watches there:

- page 16 carries no heart rate when it comes from the rower: PiRowFlo found the S4's value
  smoothed and 7 to 14 s behind the strap. Heart rate straight from a strap (ANT+ or BLE)
  does go in page 16 (decided 11 Dec 2026), with data source "heart rate monitor";
- page 22 byte 7 is 0x31, page 16 byte 7 is 0x34 (FE state IN USE, distance enabled);
- the device number comes from /etc/machine-id with the same formula, so a watch that
  paired with PiRowFlo on this Pi finds Oarlink as the same rower.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from ..metrics import Metrics

FE_DEVICE_TYPE = 17
FE_PERIOD = 8192  # 4 Hz
HRM_DEVICE_TYPE = 120
HRM_PERIOD = 8070  # 4.06 Hz
RF_FREQUENCY = 57  # 2457 MHz

EQUIPMENT_ROWER = 0x16
PAGE16_CAPABILITIES_STATE = 0x34  # FE state IN USE (0x30) | distance travelled enabled (0x04)
PAGE22_FLAGS = 0x31  # as PiRowFlo sends it, tested with Garmin watches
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


def page16(m: Metrics) -> list[int]:
    """General FE Data: elapsed time (0.25 s, rolls over at 64 s), distance (m, rolls over
    at 256), speed (0.001 m/s), heart rate only when it comes straight from a strap."""
    elapsed = int(m.elapsed_s * 4) % 256
    distance = int(m.distance_m) % 256
    speed = _speed_mm_s(m)
    heart, flags = 0xFF, PAGE16_CAPABILITIES_STATE
    if m.heart_rate_bpm and m.heart_rate_source in STRAP_SOURCES:
        heart, flags = min(0xFE, m.heart_rate_bpm), flags | HR_SOURCE_HRM
    return [16, EQUIPMENT_ROWER, elapsed, distance, speed & 0xFF, speed >> 8, heart, flags]


def page22(m: Metrics) -> list[int]:
    """Rower data: stroke count (rolls over at 256), cadence (strokes/min), power (W)."""
    strokes = m.strokes % 256
    cadence = min(0xFE, round(m.stroke_rate_spm or 0))
    power = min(0xFFFE, max(0, round(m.power_w or 0)))
    return [22, 0xFF, 0xFF, strokes, cadence, power & 0xFF, power >> 8, PAGE22_FLAGS]


def fe_page(m: Metrics, count: int) -> list[int]:
    """The data page for transmission number `count`: 16 and 22 take turns, two each."""
    return page22(m) if count % 4 >= 2 else page16(m)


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

# SPDX-License-Identifier: GPL-3.0-only
"""The Bluetooth cycling profiles, for watches that take neither FTMS nor ANT+ FE-C.

Cycling Power (CPS, 0x1818) and Cycling Speed and Cadence (CSC, 0x1816), after Open Rowing
Monitor's app/peripherals/ble/cps and csc (GPL-3.0), rewritten. Garmin watches such as the
Venu, Vivoactive and Instinct pair these as a bike sensor (PiRowFlo issue #82): power from
CPS, speed and distance from the wheel, stroke rate as the crank's cadence.

Differences from ORM, on purpose:
- a wheel revolution is a real wheel (WHEEL_MM, the usual 700x23c setting in a watch), not
  1 cm, so a watch at its default wheel size shows the right speed and distance;
- each revolution's event time is when that revolution was completed (interpolated between
  two updates), on a clock that keeps running, so the watch's speed and cadence do not jump;
- counts keep going up across a reset of the session, as the profiles expect;
- the control points answer "op code not supported" as the profiles define it.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from ..metrics import Metrics

CPS_SERVICE = 0x1818
CPS_MEASUREMENT = 0x2A63
CPS_FEATURE = 0x2A65
CPS_CONTROL_POINT = 0x2A66
CSC_SERVICE = 0x1816
CSC_MEASUREMENT = 0x2A5B
CSC_FEATURE = 0x2A5C
SC_CONTROL_POINT = 0x2A55
SENSOR_LOCATION = 0x2A5D
SENSOR_LOCATION_OTHER = 0

APPEARANCE_CPS = 1156  # Cycling: Power Sensor
APPEARANCE_CSC = 1157  # Cycling: Speed and Cadence Sensor

WHEEL_MM = 2096  # 700x23c, the default wheel size of most watches and bike computers

_CPS_FLAG_WHEEL = 1 << 4
_CPS_FLAG_CRANK = 1 << 5
_CPS_FEATURE_WHEEL = 1 << 2
_CPS_FEATURE_CRANK = 1 << 3
_CPS_NOT_DISTRIBUTED = 1 << 20
_CSC_WHEEL = 1 << 0
_CSC_CRANK = 1 << 1

CPS_FEATURES = struct.pack("<I", _CPS_FEATURE_WHEEL | _CPS_FEATURE_CRANK | _CPS_NOT_DISTRIBUTED)
CSC_FEATURES = struct.pack("<H", _CSC_WHEEL | _CSC_CRANK)

_RESPONSE_CPS = 0x20
_RESPONSE_SC = 0x10
_OP_CODE_NOT_SUPPORTED = 0x02


@dataclass
class Revolutions:
    """Wheel and crank counts with the time of their last event, from the session totals.

    `time` is the Metrics clock (seconds, monotonic); the profiles send it modulo 64 s (or
    32 s for CPS wheel time), so only differences matter.
    """

    wheel_m: float = WHEEL_MM / 1000
    wheel: int = 0
    wheel_time: float = 0.0
    crank: int = 0
    crank_time: float = 0.0
    _metres: float = 0.0  # our own running distance: it keeps going across a reset
    _last_distance: float | None = None
    _last_strokes: int | None = None
    _last_time: float | None = None

    def update(self, m: Metrics) -> None:
        if self._last_distance is None or self._last_time is None or self._last_strokes is None:
            self._last_distance, self._last_strokes, self._last_time = m.distance_m, m.strokes, m.time
            self.wheel_time = self.crank_time = m.time
            return
        step = m.distance_m - self._last_distance
        if step < 0:  # the session was reset: count on from where we were
            step = m.distance_m
        before = self._metres
        self._metres += step
        revolutions = int(self._metres / self.wheel_m)
        if revolutions > self.wheel and step > 0:
            done_at = revolutions * self.wheel_m  # where the last whole revolution ended
            share = (done_at - before) / step
            self.wheel_time = self._last_time + share * (m.time - self._last_time)
            self.wheel = revolutions
        strokes = m.strokes - self._last_strokes
        if strokes < 0:
            strokes = m.strokes
        if strokes > 0:
            self.crank += strokes
            self.crank_time = m.time
        self._last_distance, self._last_strokes, self._last_time = m.distance_m, m.strokes, m.time


def _ticks(seconds: float, per_s: int) -> int:
    return round(seconds * per_s) % 0x10000


def cps_measurement(m: Metrics | None, rev: Revolutions) -> bytes:
    """Cycling Power Measurement: power, wheel and crank revolutions."""
    power = round(m.power_w) if m is not None and m.power_w and m.moving else 0
    return struct.pack(
        "<HhIHHH",
        _CPS_FLAG_WHEEL | _CPS_FLAG_CRANK,
        max(-32768, min(32767, power)),
        rev.wheel % 0x1_0000_0000,
        _ticks(rev.wheel_time, 2048),
        rev.crank % 0x10000,
        _ticks(rev.crank_time, 1024),
    )


def csc_measurement(rev: Revolutions) -> bytes:
    """CSC Measurement: wheel and crank revolutions."""
    return struct.pack(
        "<BIHHH",
        _CSC_WHEEL | _CSC_CRANK,
        rev.wheel % 0x1_0000_0000,
        _ticks(rev.wheel_time, 1024),
        rev.crank % 0x10000,
        _ticks(rev.crank_time, 1024),
    )


def control_point_response(request: bytes, cps: bool) -> bytes:
    """Nothing here can be set (wheel size, calibration): every op code is "not supported"."""
    op = request[0] if request else 0
    return bytes([_RESPONSE_CPS if cps else _RESPONSE_SC, op, _OP_CODE_NOT_SUPPORTED])

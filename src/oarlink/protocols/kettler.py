# SPDX-License-Identifier: GPL-3.0-only
"""The Kettler Coach S rower over classic Bluetooth (SPP): frames, the handshake and the telemetry.

Ported from qdomyos-zwift (GPL-3.0) src/devices/kettlerclassicbike/kettlerclassicprotocol.cpp and
src/devices/kettlercoachrower/kettlercoachrower.cpp, which follow Kinomap's Coach S captures.

A frame: STX (02), then function (2 bytes), sub-function, payload length (2), payload, all with
02, 03 and 10 escaped as 10 and the byte XOR 20; then ETX (03) and a CRC-16 (polynomial 8408,
reflected, start 0) of the unescaped bytes, big endian and escaped. Sub-functions: 01 read,
02 write, 03 answer, 04 status, 05 error.

The handshake (function 0001, read): two random salt bytes and the MD5 of the salt and a fixed
key; the rower answers with its own salt and digest of the same kind. Then the reads below.

Rowing telemetry (function 00E0, 24 bytes, starting 00 04): strokes [2:4], the last stroke's
power in W [6:8], metres [16:18], resistance level [23] (big endian).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ..metrics import Capabilities, Counter, Live, Sample

STX, ETX, DLE = 0x02, 0x03, 0x10
ESCAPE = 0x20
CRC_POLY = 0x8408
KEY = bytes.fromhex("35d834d59da00bbb43c91743accd5603")

HANDSHAKE = 0x0001
HEART_RATE = 0x0008
RESISTANCE_LEVEL = 0x00C0
SESSION_STATE = 0x00D0
DEVICE_MODE = 0x00D1
DEVICE_DETAILS = 0x00D3
ROWING_TELEMETRY = 0x00E0
READ, WRITE, ANSWER, STATUS, ERROR = 0x01, 0x02, 0x03, 0x04, 0x05

SETUP_READS = (SESSION_STATE, DEVICE_MODE, SESSION_STATE, DEVICE_MODE)
POLL_READS = (DEVICE_DETAILS, ROWING_TELEMETRY, RESISTANCE_LEVEL, HEART_RATE)

CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W}),
    heart_rate=True,
)


def crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ CRC_POLY if crc & 1 else crc >> 1
    return crc


def _escape(value: int) -> bytes:
    return bytes([DLE, value ^ ESCAPE]) if value in (STX, ETX, DLE) else bytes([value])


def encode(function: int, sub: int, payload: bytes = b"") -> bytes:
    raw = function.to_bytes(2, "big") + bytes([sub]) + len(payload).to_bytes(2, "big") + payload
    crc = crc16(raw)
    return (
        bytes([STX])
        + b"".join(_escape(b) for b in raw)
        + bytes([ETX])
        + _escape(crc >> 8)
        + _escape(crc & 0xFF)
    )


@dataclass(frozen=True)
class Frame:
    function: int
    sub: int
    payload: bytes


def _unescape_at(buffer: bytes, i: int) -> tuple[int | None, int]:
    """(byte, next position); (None, i) if more input is needed; (-1, i) if the escape is wrong."""
    if i >= len(buffer):
        return None, i
    b = buffer[i]
    if b != DLE:
        return b, i + 1
    if i + 1 >= len(buffer):
        return None, i
    value = buffer[i + 1] ^ ESCAPE
    return (value, i + 2) if value in (STX, ETX, DLE) else (-1, i)


def consume(buffer: bytearray) -> list[Frame]:
    """Every whole frame at the start of `buffer` (removed from it); a partial one stays."""
    frames: list[Frame] = []
    while True:
        start = buffer.find(STX)
        if start < 0:
            buffer.clear()
            return frames
        del buffer[:start]
        raw = bytearray()
        i, complete, invalid = 1, False, False
        while i < len(buffer):
            if buffer[i] == ETX:
                i += 1
                complete = True
                break
            if buffer[i] == STX:
                invalid = True
                break
            value, i2 = _unescape_at(bytes(buffer), i)
            if value is None:
                break
            if value < 0:
                invalid = True
                break
            raw.append(value)
            i = i2
        if invalid:
            del buffer[:1]
            continue
        if not complete:
            return frames
        high, i = _unescape_at(bytes(buffer), i)
        if high is None:
            return frames
        low, i = _unescape_at(bytes(buffer), i) if high >= 0 else (-1, i)
        if low is None:
            return frames
        if high < 0 or low < 0:
            del buffer[:1]
            continue
        del buffer[:i]
        if len(raw) < 5:
            continue
        length = int.from_bytes(raw[3:5], "big")
        if len(raw) != 5 + length or crc16(bytes(raw)) != (high << 8 | low):
            continue
        frames.append(Frame(int.from_bytes(raw[0:2], "big"), raw[2], bytes(raw[5:])))


def handshake_for(salt: bytes) -> bytes:
    return salt + hashlib.md5(salt + KEY).digest()


def valid_handshake(payload: bytes) -> bool:
    return len(payload) == 18 and handshake_for(payload[:2]) == payload


class CoachSDecoder:
    """The Coach S's answers as Samples: totals from its counters, power and stroke rate per
    completed stroke, pace from the metres each stroke adds (smoothed as qdomyos-zwift does)."""

    def __init__(self) -> None:
        self.strokes: int | None = None
        self.metres: int | None = None
        self.stroke_times: list[float] = []
        self.power = 0.0
        self.speed = 0.0  # m/s
        self.last_stroke: float | None = None
        self.stroke_metres: int | None = None
        self.elapsed = 0.0
        self.kcal = 0.0
        self.last_time: float | None = None

    def _period(self) -> float:
        if len(self.stroke_times) >= 2:
            return (self.stroke_times[-1] - self.stroke_times[0]) / (len(self.stroke_times) - 1)
        return 0.0

    def active(self, now: float) -> bool:
        if self.last_stroke is None:
            return False
        period = self._period()
        timeout = min(max(period * 1.5, 3.0), 6.5) if period else 3.0
        return now - self.last_stroke <= timeout

    def feed(self, frame: Frame, now: float) -> list[Sample]:
        if frame.sub != ANSWER:
            return []
        if frame.function == HEART_RATE and len(frame.payload) == 2:
            hr = int.from_bytes(frame.payload, "big")
            return [Sample(now, heart_rate_bpm=hr)] if 0 < hr < 250 else []
        if frame.function != ROWING_TELEMETRY:
            return []
        p = frame.payload
        if len(p) != 24 or p[0:2] != b"\x00\x04":
            return []
        strokes = int.from_bytes(p[2:4], "big")
        metres = int.from_bytes(p[16:18], "big")
        stroke_watts = float(int.from_bytes(p[6:8], "big"))
        if self.strokes is not None and strokes > self.strokes:
            if self.last_stroke is not None and not self.active(now):
                self.stroke_times = []
            self.stroke_times = [*self.stroke_times, now][-4:]
            self.power = stroke_watts
            if self.last_stroke is not None and self.stroke_metres is not None:
                elapsed = now - self.last_stroke
                if 0.3 <= elapsed <= 6.5 and metres > self.stroke_metres:
                    speed = min((metres - self.stroke_metres) / elapsed, 30 / 3.6)
                    self.speed = 0.65 * self.speed + 0.35 * speed if self.speed > 0 else speed
            self.last_stroke = now
            self.stroke_metres = metres
        self.strokes, self.metres = strokes, metres
        moving = self.active(now)
        if not moving:
            self.power, self.speed, self.stroke_times = 0.0, 0.0, []
        if self.last_time is not None and moving and 0 < now - self.last_time < 5:
            dt = now - self.last_time
            self.elapsed += dt
            self.kcal += (4 * self.power * dt + 350 * dt) / 4200
        self.last_time = now
        period = self._period()
        return [
            Sample(
                now,
                counters={
                    Counter.STROKES: float(strokes),
                    Counter.DISTANCE_M: float(metres),
                    Counter.ELAPSED_S: self.elapsed,
                    Counter.ENERGY_KCAL: self.kcal,
                },
                live={
                    Live.STROKE_RATE_SPM: min(60 / period, 80.0) if moving and period else 0.0,
                    Live.POWER_W: self.power,
                    Live.PACE_S_PER_500M: 500 / self.speed if self.speed > 0 else 0.0,
                },
            )
        ]

# SPDX-License-Identifier: GPL-3.0-only
"""Sports Plus rowers: names with "CARE" (CARE968300122, not the CARE1... bikes) or "VMAX...".

Ported from qdomyos-zwift (GPL-3.0) src/devices/sportsplusrower/sportsplusrower.cpp: service FFF0,
written on FFF2 (or FFE2 on XM Fitness consoles), notifications on FFF1, FFF2/FFE2 and FFF3. A
start-up frame (six times, once on XM Fitness), then every 200 ms the frame that also sets the
resistance; as in qdomyos-zwift that is level 0.

12-byte record: when [1] is 10, the stroke rate in BCD at [3]; heart rate [8]. Speed follows from
the stroke rate as qdomyos-zwift takes it (0.375 km/h per stroke a minute); power from that pace.
"""

from __future__ import annotations

from ..metrics import Counter, Live, Sample
from . import (
    BASIC,
    Decoder,
    Elapsed,
    Energy,
    Found,
    Message,
    Odometer,
    Protocol,
    StrokeCounter,
    pace_from_speed,
    power_from_pace,
    uuid16,
)

START = bytes([0x40, 0x00, 0x9A, 0x56, 0x30])
START_XM = bytes([0x40, 0x00, 0xD1, 0x5F, 0x70])
RESISTANCE = 0


def is_sportsplus_rower(upper: str) -> bool:
    if upper.startswith("VMAX"):
        return True
    if "CARE" not in upper or len(upper) < 12 or upper.startswith("CARE11216+"):
        return False
    # CARE1 followed by digits, 13 long: a Sports Plus bike
    bike = upper.startswith("CARE1") and len(upper) == 13 and upper[4:].isdigit()
    return not bike


class SportsPlusDecoder(Decoder):
    def __init__(self) -> None:
        self.rate = 0.0
        self.odometer = Odometer()
        self.strokes = StrokeCounter()
        self.elapsed = Elapsed()
        self.energy = Energy()

    def start(self, found: Found) -> list[bytes] | None:
        return [START_XM] if found.write == uuid16(0xFFE2) else [START] * 6

    def poll(self) -> list[bytes]:
        return [bytes([0x20, 0x01, RESISTANCE, 0x00, 0x21 + RESISTANCE])]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) != 12:
            return []
        if data[1] == 0x10:
            self.rate = float((data[3] >> 4) * 10 + (data[3] & 0x0F))
        speed = 0.37497622 * self.rate / 3.6
        pace = pace_from_speed(speed)
        power = power_from_pace(pace)
        moving = self.rate > 0
        hr = data[8]
        return [
            Sample(
                time,
                counters={
                    Counter.DISTANCE_M: self.odometer.add(speed, time),
                    Counter.STROKES: self.strokes.add(self.rate, time),
                    Counter.ELAPSED_S: self.elapsed.add(moving, time),
                    Counter.ENERGY_KCAL: self.energy.add(power, moving, time),
                },
                live={Live.STROKE_RATE_SPM: self.rate, Live.PACE_S_PER_500M: pace, Live.POWER_W: power},
                heart_rate_bpm=hr if 25 <= hr <= 250 else None,
            )
        ]


PROTOCOL = Protocol(
    id="sportsplus",
    label="Sports Plus rower",
    names=(),
    name_check=is_sportsplus_rower,
    service=uuid16(0xFFF0),
    write=uuid16(0xFFF2),
    write_alt=uuid16(0xFFE2),
    notify=(uuid16(0xFFF1), uuid16(0xFFF2), uuid16(0xFFE2), uuid16(0xFFF3)),
    decoder=SportsPlusDecoder,
    capabilities=BASIC,
    poll_s=0.2,
)

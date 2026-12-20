# SPDX-License-Identifier: GPL-3.0-only
"""Pafers rowers: "PAFERS_..." (a name Pafers treadmills share, so chosen in Settings).

Ported from qdomyos-zwift (GPL-3.0) src/devices/pafersrower/pafersrower.cpp: four start-up frames
and a poll every 2 s. The 10-byte record: speed in km/h [3], resistance [5], stroke rate [7],
power in W [8:10] (big endian). Distance, strokes and kcal are counted from these.
"""

from __future__ import annotations

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Elapsed, Energy, Message, Odometer, Protocol, StrokeCounter, pace_from_speed

SERVICE = "72d70001-501f-46f7-95f9-23846ee1aba3"
WRITE = "72d70002-501f-46f7-95f9-23846ee1aba3"
NOTIFY = "72d70003-501f-46f7-95f9-23846ee1aba3"
INIT = (
    bytes([0x55, 0xBB, 0x01, 0xFF]),
    bytes([0x55, 0x0C, 0x01, 0xFF]),
    bytes([0x55, 0x25, 0x01, 0xFF]),
    bytes([0x55, 0x0A, 0x01, 0x01]),
)
POLL = bytes([0x55, 0x0D, 0x0A] + [0xFF] * 10)


class PafersDecoder(Decoder):
    def __init__(self) -> None:
        self.odometer = Odometer()
        self.strokes = StrokeCounter()
        self.elapsed = Elapsed()
        self.energy = Energy()

    def poll(self) -> list[bytes]:
        return [POLL]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) != 10:
            return []
        speed = data[3] / 3.6
        rate = float(data[7])
        power = float(int.from_bytes(data[8:10], "big"))
        moving = rate > 0
        return [
            Sample(
                time,
                counters={
                    Counter.DISTANCE_M: self.odometer.add(speed, time),
                    Counter.STROKES: self.strokes.add(rate, time),
                    Counter.ELAPSED_S: self.elapsed.add(moving, time),
                    Counter.ENERGY_KCAL: self.energy.add(power, moving, time),
                },
                live={
                    Live.STROKE_RATE_SPM: rate,
                    Live.POWER_W: power,
                    Live.PACE_S_PER_500M: pace_from_speed(speed),
                },
            )
        ]


PROTOCOL = Protocol(
    id="pafers",
    label="Pafers rower",
    names=("PAFERS_",),
    service=SERVICE,
    write=WRITE,
    notify=(NOTIFY,),
    decoder=PafersDecoder,
    capabilities=BASIC,
    init=INIT,
    poll_s=2.0,
    auto=False,
)

# SPDX-License-Identifier: GPL-3.0-only
"""FitPlus protocol rowers (Merach R28 and R02, "XWROW-..."): "MRK-R28-", "MRK-R02-", "XWROW-".

Ported from qdomyos-zwift (GPL-3.0) src/devices/fitplusrower/fitplusrower.cpp. The R28 also offers
FTMS, but qdomyos-zwift reads it through this protocol (service FFF0, write FFF2, notify FFF1): one
start-up frame, then every 200 ms by turns 02 42 42 03 and 02 43 01 42 03.

15-byte record: resistance [5], stroke rate [6], power in 0.1 W [9:11] (little endian). Pace follows
from the power; distance, strokes and kcal are counted from these.
"""

from __future__ import annotations

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Elapsed, Energy, Message, Odometer, Protocol, StrokeCounter, uuid16

INIT = (bytes([0xAA, 0x01, 0x00, 0x01, 0x55]),)
POLLS = (bytes([0x02, 0x42, 0x42, 0x03]), bytes([0x02, 0x43, 0x01, 0x42, 0x03]))


def pace_from_power(power_w: float) -> float:
    return 500 * (2.8 / power_w) ** (1 / 3) if power_w > 0 else 0.0


class FitPlusDecoder(Decoder):
    def __init__(self) -> None:
        self.turn = 0
        self.odometer = Odometer()
        self.strokes = StrokeCounter()
        self.elapsed = Elapsed()
        self.energy = Energy()

    def poll(self) -> list[bytes]:
        frame = POLLS[self.turn]
        self.turn ^= 1
        return [frame]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) != 15:
            return []
        rate = float(data[6])
        power = int.from_bytes(data[9:11], "little") / 10
        pace = pace_from_power(power)
        speed = 500 / pace if pace else 0.0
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
                live={Live.STROKE_RATE_SPM: rate, Live.POWER_W: power, Live.PACE_S_PER_500M: pace},
            )
        ]


PROTOCOL = Protocol(
    id="fitplus",
    label="Merach rower (FitPlus)",
    names=("MRK-R28-", "MRK-R02-", "XWROW-"),
    service=uuid16(0xFFF0),
    write=uuid16(0xFFF2),
    notify=(uuid16(0xFFF1),),
    decoder=FitPlusDecoder,
    capabilities=BASIC,
    write_response=False,
    init=INIT,
    poll_s=0.2,
)

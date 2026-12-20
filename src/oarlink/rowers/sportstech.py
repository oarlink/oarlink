# SPDX-License-Identifier: GPL-3.0-only
"""Sportstech rowers with their own protocol: "EW-ST-..." (the PROwer "FIT-RW-..." speaks FTMS).

Ported from qdomyos-zwift (GPL-3.0) src/devices/sportstechrower/sportstechrower.cpp: service FFF0
(write FFF2, notify FFF1), four start-up frames, and a no-op every 200 ms.

20-byte record (big endian): elapsed minutes [3] and seconds [4], kcal [7:9], power in W [9:11],
heart rate [11], speed in 0.1 km/h [12:14], resistance [15], stroke rate [17].
"""

from __future__ import annotations

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Message, Odometer, Protocol, StrokeCounter, pace_from_speed, uuid16

INIT = (
    bytes([0xF2, 0xC0, 0x00, 0xB2]),
    bytes([0xF2, 0xC1, 0x05, 0x01, 0xFF, 0xFF, 0xFF, 0xFF, 0xB5]),
    bytes([0xF2, 0xC4, 0x0D] + [0x00] * 10 + [0xFF, 0xFF, 0xFF, 0xC0]),
    bytes([0xF2, 0xC3, 0x07, 0x01, 0x00, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0xBB]),
)
NO_OP = bytes([0xF2, 0xC3, 0x07, 0x04, 0x00, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0xBE])


class SportstechDecoder(Decoder):
    def __init__(self) -> None:
        self.odometer = Odometer()
        self.strokes = StrokeCounter()

    def poll(self) -> list[bytes]:
        return [NO_OP]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) != 20:
            return []
        speed = int.from_bytes(data[12:14], "big") / 10 / 3.6
        rate = float(data[17])
        hr = data[11]
        return [
            Sample(
                time,
                counters={
                    Counter.ELAPSED_S: float(data[3] * 60 + data[4]),
                    Counter.ENERGY_KCAL: float(int.from_bytes(data[7:9], "big")),
                    Counter.DISTANCE_M: self.odometer.add(speed, time),
                    Counter.STROKES: self.strokes.add(rate, time),
                },
                live={
                    Live.STROKE_RATE_SPM: rate,
                    Live.POWER_W: float(int.from_bytes(data[9:11], "big")),
                    Live.PACE_S_PER_500M: pace_from_speed(speed),
                },
                heart_rate_bpm=hr if 25 <= hr <= 250 else None,
            )
        ]


PROTOCOL = Protocol(
    id="sportstech",
    label="Sportstech rower",
    names=("EW-ST-",),
    service=uuid16(0xFFF0),
    write=uuid16(0xFFF2),
    notify=(uuid16(0xFFF1),),
    decoder=SportstechDecoder,
    capabilities=BASIC,
    init=INIT,
    poll_s=0.2,
)

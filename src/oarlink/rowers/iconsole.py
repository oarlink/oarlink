# SPDX-License-Identifier: GPL-3.0-only
"""iConsole rowers (TRX AppGate protocol): "I-CONSOLE+..." and the Merach NovaRow R50 "MRK-R11S-...".

Chosen in Settings: qdomyos-zwift also reads "MRK-R11S-" as an FTMS rower unless its iConsole
setting is on, and Oarlink does the same (the automatic choice takes it as FTMS).

Ported from qdomyos-zwift (GPL-3.0) src/devices/trxappgateusbrower/trxappgateusbrower.cpp: service
FFF0 (write FFF2, notify FFF1) or the ISSC service (write 49535343-8841..., notify 49535343-1E4D...),
a start-up sequence and a poll every 200 ms (F0 A2 01 E7 7A; on the R50 F0 A2 01 E8 7B).

23-byte record; every field is one more than its value, and pairs of bytes count in 99s:
- on the ISSC service (iConsole, record F0 B2 01 E7 ...) and on the R50: elapsed minutes [4] and
  seconds [5], strokes [6:8], stroke rate [8:10], distance in m [10:12], kcal [12:14], heart rate
  [14:16], power [16:18], then (iConsole) pace minutes [18] and seconds [19], resistance [20];
- on FFF0 (older TRX consoles): speed in 0.1 km/h [6] x 100 + [7], power in 0.1 W [17] x 100 + [18],
  stroke rate [20].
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
    uuid16,
)

ISSC_SERVICE = "49535343-fe7d-4ae5-8fa9-9fafd205e455"
ISSC_WRITE = "49535343-8841-43f4-a8d4-ecbe34729bb3"
ISSC_NOTIFY = "49535343-1e4d-4bd9-ba61-23c647249616"

INIT = tuple(
    bytes(b)
    for b in (
        [0xF0, 0xA0, 0x01, 0x00, 0x91],
        [0xF0, 0xA0, 0x01, 0x00, 0x91],
        *([[0xF0, 0xA0, 0x01, 0xE7, 0x78], [0xF0, 0xA1, 0x01, 0xE7, 0x79]] * 4),
        [0xF0, 0xA0, 0x01, 0xE7, 0x78],
        [0xF0, 0xA3, 0x01, 0xE7, 0x01, 0x7C],
        [0xF0, 0xA4, 0x01, 0xE7] + [0x01] * 10 + [0x83],
        [0xF0, 0xA5, 0x01, 0xE7, 0x02, 0x7F],
    )
)
INIT_R50 = tuple(
    bytes(b)
    for b in (
        [0xF0, 0xA5, 0x44, 0x01, 0x04, 0xDE],
        [0xF0, 0xA0, 0x44, 0x01, 0xD5],
        [0xF0, 0xA0, 0x01, 0xE8, 0x79],
        [0xF0, 0xA5, 0x01, 0xE8, 0x02, 0x80],
    )
)
POLL = bytes([0xF0, 0xA2, 0x01, 0xE7, 0x7A])
POLL_R50 = bytes([0xF0, 0xA2, 0x01, 0xE8, 0x7B])


class IConsoleDecoder(Decoder):
    def __init__(self) -> None:
        self.r50 = False
        self.issc = False
        self.odometer = Odometer()
        self.strokes = StrokeCounter()
        self.elapsed = Elapsed()
        self.energy = Energy()

    def start(self, found: Found) -> list[bytes] | None:
        self.r50 = found.name.startswith("MRK-R11S-")
        self.issc = found.service.lower() == ISSC_SERVICE
        return list(INIT_R50 if self.r50 else INIT)

    def poll(self) -> list[bytes]:
        return [POLL_R50 if self.r50 else POLL]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) != 23:
            return []

        def field(i: int) -> int:
            return data[i] - 1

        def pair(high: int, low: int) -> int:
            return field(high) * 99 + field(low)

        if self.issc or self.r50:
            if self.issc and not data.startswith(bytes.fromhex("f0b201e7")):
                return []
            rate = float(pair(8, 9))
            elapsed = float(field(4) * 60 + field(5))
            distance = float(pair(10, 11))
            pace = float(field(18) * 60 + field(19)) if self.issc else 0.0
            if not pace and elapsed > 0 and distance > 0:
                pace = 500 * elapsed / distance
            hr = pair(14, 15)
            return [
                Sample(
                    time,
                    counters={
                        Counter.ELAPSED_S: elapsed,
                        Counter.STROKES: float(pair(6, 7)),
                        Counter.DISTANCE_M: distance,
                        Counter.ENERGY_KCAL: float(pair(12, 13)),
                    },
                    live={
                        Live.STROKE_RATE_SPM: rate,
                        Live.POWER_W: float(pair(16, 17)),
                        Live.PACE_S_PER_500M: pace if rate > 0 else 0.0,
                    },
                    heart_rate_bpm=hr if 25 <= hr <= 250 else None,
                )
            ]
        speed = (field(6) * 100 + field(7)) / 10 / 3.6
        power = (field(17) * 100 + field(18)) / 10
        rate = float(field(20))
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
    id="iconsole",
    label="iConsole rower",
    names=("I-CONSOLE+", "MRK-R11S-"),
    service=uuid16(0xFFF0),
    service_alt=(ISSC_SERVICE,),
    write=uuid16(0xFFF2),
    write_alt=ISSC_WRITE,
    notify=(uuid16(0xFFF1), ISSC_NOTIFY),
    decoder=IConsoleDecoder,
    capabilities=BASIC,
    poll_s=0.2,
    auto=False,
)

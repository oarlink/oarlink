# SPDX-License-Identifier: GPL-3.0-only
"""Domyos (Decathlon) rowers with the older Chang Yow console: "DOMYOS-ROW..." or "DOMYOS-WR...".

Ported from qdomyos-zwift (GPL-3.0) src/devices/domyosrower/domyosrower.cpp: the ISSC transparent
service, the start-up sequence btinit_changyow (without starting the belt), the no-op poll that
keeps the console talking, and the 26-byte status record. Newer Decathlon rowers speak FTMS and
are read as FTMS rowers.

Status record (big endian): strokes [2:4], pace per 500 m in seconds [6:8] (0 or above 65000: not
rowing), stroke rate [9], kcal [10:12], resistance [14], heart rate [18].
"""

from __future__ import annotations

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Elapsed, Message, Odometer, Protocol, power_from_pace

SERVICE = "49535343-fe7d-4ae5-8fa9-9fafd205e455"
WRITE = "49535343-8841-43f4-a8d4-ecbe34729bb3"
NOTIFY = "49535343-1e4d-4bd9-ba61-23c647249616"

INIT = tuple(
    bytes(b)
    for b in (
        [0xF0, 0xC8, 0x01, 0xB9],
        [0xF0, 0xC9, 0xB9],
        [0xF0, 0xA3, 0x93],
        [0xF0, 0xA4, 0x94],
        [0xF0, 0xA5, 0x95],
        [0xF0, 0xAB, 0x9B],
        [0xF0, 0xC4, 0x03, 0xB7],
        [0xF0, 0xAD] + [0xFF] * 16 + [0x01, 0xFF],
        [0xFF, 0xFF, 0x8B],  # Bluetooth icon on
        [0xF0, 0xCB, 0x02, 0x00, 0x08] + [0xFF] * 13 + [0x01, 0x00],
        [0x00, 0x01, 0xFF, 0xFF, 0xFF, 0xFF, 0xB6],
        [0xF0, 0xAD, 0xFF, 0xFF, 0x00, 0x05] + [0xFF] * 7 + [0x00, 0x00, 0xFF, 0xFF, 0xFF, 0x01, 0xFF],
    )
)
NO_OP = bytes([0xF0, 0xAC, 0x9C])


class DomyosDecoder(Decoder):
    def __init__(self) -> None:
        self.odometer = Odometer()
        self.elapsed = Elapsed()

    def poll(self) -> list[bytes]:
        return [NO_OP]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) != 26:
            return []
        pace = int.from_bytes(data[6:8], "big")
        rate = data[9]
        rowing = 0 < pace <= 65000 and rate > 0
        pace_s = float(pace) if rowing else 0.0
        speed = 500 / pace_s if pace_s else 0.0
        hr = data[18]
        return [
            Sample(
                time,
                counters={
                    Counter.STROKES: float(int.from_bytes(data[2:4], "big")),
                    Counter.ENERGY_KCAL: float(int.from_bytes(data[10:12], "big")),
                    Counter.DISTANCE_M: self.odometer.add(speed, time),
                    Counter.ELAPSED_S: self.elapsed.add(rowing, time),
                },
                live={
                    Live.STROKE_RATE_SPM: float(rate),
                    Live.PACE_S_PER_500M: pace_s,
                    Live.POWER_W: power_from_pace(pace_s),
                },
                heart_rate_bpm=hr if 25 <= hr <= 250 else None,
            )
        ]


PROTOCOL = Protocol(
    id="domyos",
    label="Domyos rower",
    names=("DOMYOS-ROW", "DOMYOS-WR"),
    not_names=("DOMYOSBRIDGE",),
    service=SERVICE,
    write=WRITE,
    notify=(NOTIFY,),
    decoder=DomyosDecoder,
    capabilities=BASIC,
    init=INIT,
    poll_s=0.2,
)

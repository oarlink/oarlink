# SPDX-License-Identifier: GPL-3.0-only
"""The Skandika Venn (SF-265x): named "Rower(XXXX)".

Written from what skandika-venn-app (github.com/pickle-dev-fr/skandika-venn-app) says about the messages
between such a rower and an app; no code taken. Service FFF0, where everything goes through FFF6: writes
without a response, and notifications. (FFF5 is protected: reading it makes the rower ask for a PIN.)

- FF AA EC: the greeting. The console answers FC, a code of four bytes, EC; it wants 6 x code + 0x123456
  back, as FF BB, four bytes, EC; and then says FC AA EC.
- FF FD 09 06 EC, every second: asks for the numbers. The answer has 18 bytes: FC AC, 14 bytes with the
  strokes [5:7], the distance in 10 m [7:9], kcal in tenths [10:12] and the stroke rate [12:14], then the
  sum of [1:16] in [16], and EC. They start at 0 with each connection.

The console sends no pace or power, and its time is not known for sure: pace is worked out from the
distance, power from pace, and the time is counted here. Whether the stroke rate goes to 0 when the rower
stops isn't known either, so it does here when no stroke came for a while.
"""

from __future__ import annotations

import re
from dataclasses import replace

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Elapsed, Found, Message, Protocol, SteppedPace, power_from_pace, uuid16

GREETING = bytes([0xFF, 0xAA, 0xEC])
ACCEPTED = bytes([0xFC, 0xAA, 0xEC])
ASK = bytes([0xFF, 0xFD, 0x09, 0x06, 0xEC])
START, END = 0xFC, 0xEC
NUMBERS, NUMBERS_LENGTH = 0xAC, 18
CODE_LENGTH = 6
STEP_M = 10.0
GREET_AGAIN_POLLS = 5  # not accepted after this many polls (seconds): greet again
STOPPED_AFTER_S = 10.0  # no new stroke

NAME = re.compile(r"ROWER ?\([0-9A-Z]+\)")


def answer(code: bytes) -> bytes:
    number = (6 * int.from_bytes(code, "big") + 0x123456) & 0xFFFFFFFF
    return bytes([0xFF, 0xBB]) + number.to_bytes(4, "big") + bytes([END])


class SkandikaDecoder(Decoder):
    def __init__(self) -> None:
        self.accepted = False
        self.waiting = 0  # polls since the last greeting
        self.outbox: list[bytes] = []
        self.pace = SteppedPace()
        self.elapsed = Elapsed()
        self.strokes: int | None = None
        self.stroke_at = 0.0

    def start(self, found: Found) -> list[bytes]:
        return [GREETING]

    def due(self, now: float) -> list[bytes]:
        messages, self.outbox = self.outbox, []
        return messages

    def poll(self) -> list[bytes]:
        if self.accepted:
            return [ASK]
        self.waiting += 1
        if self.waiting <= GREET_AGAIN_POLLS:
            return []
        self.waiting = 0
        return [GREETING]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if data == ACCEPTED:
            self.accepted = True
        elif len(data) == CODE_LENGTH and data[0] == START and data[-1] == END:
            self.outbox.append(answer(data[1:5]))
        elif (
            len(data) == NUMBERS_LENGTH
            and (data[0], data[1], data[-1]) == (START, NUMBERS, END)
            and sum(data[1:16]) & 0xFF == data[16]
        ):
            return [self._numbers(data, time)]
        return []

    def _numbers(self, data: bytes, time: float) -> Sample:
        def pair(i: int) -> int:
            return int.from_bytes(data[i : i + 2], "big")

        strokes, distance = pair(5), pair(7) * STEP_M
        if strokes != self.strokes:
            self.strokes, self.stroke_at = strokes, time
        rowing = strokes > 0 and time - self.stroke_at < STOPPED_AFTER_S
        rate = float(pair(12)) if rowing else 0.0
        pace = self.pace.add(distance, rate > 0, time)
        return Sample(
            time,
            counters={
                Counter.DISTANCE_M: distance,
                Counter.STROKES: float(strokes),
                Counter.ELAPSED_S: self.elapsed.add(rate > 0, time),
                Counter.ENERGY_KCAL: pair(10) / 10,
            },
            live={
                Live.STROKE_RATE_SPM: rate,
                Live.PACE_S_PER_500M: pace,
                Live.POWER_W: power_from_pace(pace),
            },
        )


PROTOCOL = Protocol(
    id="skandika",
    label="Skandika Venn",
    names=(),
    name_check=lambda name: NAME.fullmatch(name.strip()) is not None,
    service=uuid16(0xFFF0),
    write=uuid16(0xFFF6),
    notify=(uuid16(0xFFF6),),
    decoder=SkandikaDecoder,
    capabilities=replace(BASIC, heart_rate=False),
    poll_s=1.0,
    write_response=False,
)

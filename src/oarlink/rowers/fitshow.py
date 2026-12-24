# SPDX-License-Identifier: GPL-3.0-only
"""FitShow rowers: "FS-..." (a name FitShow bikes and treadmills share, so chosen in Settings).

Ported from qdomyos-zwift (GPL-3.0) src/devices/fitshowrower/fitshowrower.cpp. Frames are
02 <command> <data...> <xor of command and data> 03 on service FFF0 (write FFF2, notify FFF1); six
start-up frames, then every 0.5 s a poll, by turns the live status (42) and the totals (43 01).

- 42, 15 bytes: status [2] (2 = rowing), stroke rate [6:8], heart rate [8], power in 0.1 W [9:11];
- 43 01, 13 bytes: elapsed seconds [3:5], distance [5:7] (the top bit: in tens of metres),
  kcal in 0.1 [7:9], strokes [9:11]. Little endian.
"""

from __future__ import annotations

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Message, Protocol, pace_from_speed, uuid16

INIT = tuple(
    bytes.fromhex(h)
    for h in ("0241024303", "0241024303", "0243014203", "02424203", "0244014503", "0244024603")
)
POLL_STATUS = bytes.fromhex("02424203")
POLL_TOTALS = bytes.fromhex("0243014203")


def valid(frame: bytes) -> bool:
    if len(frame) < 4 or frame[0] != 0x02 or frame[-1] != 0x03:
        return False
    check = 0
    for b in frame[1:-2]:
        check ^= b
    return check == frame[-2]


def _le(frame: bytes, at: int) -> int:
    return int.from_bytes(frame[at : at + 2], "little")


class FitShowDecoder(Decoder):
    def __init__(self) -> None:
        self.status_next = True
        self.rowing = False
        self.last_distance: tuple[float, float] | None = None  # (metres, time)
        self.speed = 0.0

    def poll(self) -> list[bytes]:
        frame = POLL_STATUS if self.status_next else POLL_TOTALS
        self.status_next = not self.status_next
        return [frame]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if not valid(data):
            return []
        command = data[1]
        if command == 0x42 and len(data) == 15:
            self.rowing = data[2] == 0x02
            if not self.rowing:
                self.speed = 0.0
            hr = data[8]
            live = {
                Live.STROKE_RATE_SPM: float(_le(data, 6)) if self.rowing else 0.0,
                Live.POWER_W: _le(data, 9) / 10 if self.rowing else 0.0,
                Live.PACE_S_PER_500M: pace_from_speed(self.speed),
            }
            return [Sample(time, live=live, heart_rate_bpm=hr if 25 <= hr <= 250 else None)]
        if command == 0x43 and len(data) == 13 and data[2] == 0x01:
            raw = _le(data, 5)
            metres = (raw & 0x7FFF) * (10 if raw & 0x8000 else 1)
            if self.last_distance is not None:
                before, then = self.last_distance
                if time > then and metres >= before:
                    self.speed = (metres - before) / (time - then) if self.rowing else 0.0
            self.last_distance = (float(metres), time)
            counters = {
                Counter.ELAPSED_S: float(_le(data, 3)),
                Counter.DISTANCE_M: float(metres),
                Counter.ENERGY_KCAL: _le(data, 7) / 10,
                Counter.STROKES: float(_le(data, 9)),
            }
            return [Sample(time, counters=counters, live={Live.PACE_S_PER_500M: pace_from_speed(self.speed)})]
        return []


PROTOCOL = Protocol(
    id="fitshow",
    label="FitShow rower",
    names=("FS-",),
    service=uuid16(0xFFF0),
    write=uuid16(0xFFF2),
    notify=(uuid16(0xFFF1),),
    decoder=FitShowDecoder,
    capabilities=BASIC,
    write_response=False,
    init=INIT,
    init_gap_s=0.5,
    poll_s=0.5,
    auto=False,
)

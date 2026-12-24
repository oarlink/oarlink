# SPDX-License-Identifier: GPL-3.0-only
"""SportPlus rowers with a Cardiofit console (as the SP-MR-009): named "Cardiofit".

Written from the protocol description of Rudero (github.com/sr258/rudero, docs/cardiofit-protocol.md),
whose author made it from recordings of such a rower; no code taken. Service FFF0; the console
notifies on FFF1 and takes commands there too (or on FFF2). Every frame ends with the sum of its
bytes. A notification can hold two frames, or a part of one.

- 40 ... (9 bytes), what the console is: units [1] (04 metric), machine [2], highest level [3], lowest [4].
- 20 ... (12 bytes), about once a second: flags [1] (10 set: [2:4] is the stroke rate, else the strokes
  so far), distance [4:6] in 10 m (or 0.01 mile), kcal [6:8], all in BCD; heart rate from the grips [8];
  [9] bit 7 and 6: a button on the console changed the state or the level, which is then in [10].
- 20 01 LL 00 (and the sum), to the console every second: "running, at level LL". Rudero sends it so that
  strokes are counted. There is no such message without a level: Oarlink starts at the level Rudero
  starts at, and keeps to the one chosen on the console after that.

Treadmills and bikes have the same console, the same name and the same messages, and on a treadmill
that command would set the belt's speed. So this protocol has to be chosen in Settings, and nothing is
sent but the question what the machine is, until it answers that it is a rower.

The console sends no pace, power or time: pace is worked out from the distance, over 20 seconds
because that comes in steps of 10 m, and power from pace. There is none in the first seconds: a step
right after the start would look like a sprint.
"""

from __future__ import annotations

from collections import deque

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Elapsed, Message, Protocol, power_from_pace, uuid16

WHAT_ARE_YOU = bytes([0x40, 0x00, 0x9A, 0x46, 0x20])  # with a weight of 70 kg, which nothing here uses
STATUS, INFO = 0x20, 0x40
LENGTHS = {STATUS: 12, INFO: 9}
METRIC = 0x04
ROWER, ROWER_MANUAL = 0x52, 0x56  # with a motor for the resistance; with a brake set by hand
FIRST_LEVEL = 9
RATE = 0x10  # flag: a stroke rate, not the strokes so far
STATE_CHANGED, LEVEL_CHANGED = 0x80, 0x40
STEP_M, STEP_MILE_M = 10.0, 16.09344
PACE_OVER_S = 20.0
PACE_AFTER_S = 5.0


def bcd(data: bytes) -> int | None:
    """Two digits a byte; None when it isn't."""
    text = data.hex()
    return int(text) if text.isdecimal() else None


class CardiofitDecoder(Decoder):
    def __init__(self) -> None:
        self.pending = b""
        self.machine: int | None = None  # what it says it is; None: not said yet
        self.step_m = STEP_M
        self.lowest = self.highest = 0
        self.level = 0
        self.echo = 0  # the changes on the console, to confirm in the next command
        self.rate = 0.0
        self.strokes: int | None = None
        self.elapsed = Elapsed()
        self.distance: float | None = None
        self.steps: deque[tuple[float, float]] = deque()  # when the distance went up, and to what

    @property
    def rower(self) -> bool:
        return self.machine in (ROWER, ROWER_MANUAL)

    def poll(self) -> list[bytes]:
        if self.machine is None:
            return [WHAT_ARE_YOU]
        if not self.rower:
            return []
        body = bytes([STATUS, 0x01 | self.echo, self.level, 0x00])
        self.echo = 0
        return [body + bytes([sum(body) & 0xFF])]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        messages: list[Message] = []
        for frame in self._frames(data):
            if frame[0] == INFO:
                self._info(frame)
            elif self.rower:
                messages.append(self._status(frame, time))
        return messages

    def _frames(self, data: bytes) -> list[bytes]:
        """The whole frames so far; the start of one that isn't complete waits for the next notification."""
        self.pending += data
        frames = []
        while self.pending:
            length = LENGTHS.get(self.pending[0])
            if length is not None and len(self.pending) < length:
                break
            frame = self.pending[: length or 0]
            good = bool(frame) and sum(frame[:-1]) & 0xFF == frame[-1]
            if good and frame[0] == STATUS:  # two short unknown messages in a row can have the right sum
                good = bcd(frame[4:6]) is not None and bcd(frame[6:8]) is not None
            if good:
                frames.append(frame)
            self.pending = self.pending[len(frame) if good else 1 :]
        return frames

    def _info(self, frame: bytes) -> None:
        first = self.machine is None
        self.machine = frame[2]
        self.step_m = STEP_M if frame[1] == METRIC else STEP_MILE_M
        if self.machine == ROWER:  # the brake set by hand has no level: 0
            self.lowest, self.highest = min(frame[3], frame[4]), max(frame[3], frame[4])
            if first:
                self.level = min(max(FIRST_LEVEL, self.lowest), self.highest)

    def _status(self, frame: bytes, time: float) -> Sample:
        self.echo |= frame[9] & (STATE_CHANGED | LEVEL_CHANGED)
        if frame[9] & LEVEL_CHANGED and self.machine == ROWER and self.lowest <= frame[10] <= self.highest:
            self.level = frame[10]
        number = bcd(frame[2:4])
        if number is not None and frame[1] & RATE:
            self.rate = float(number)
        elif number is not None:
            self.strokes = number
        distance = (bcd(frame[4:6]) or 0) * self.step_m
        pace = self._pace(distance, time)
        counters = {
            Counter.DISTANCE_M: distance,
            Counter.ELAPSED_S: self.elapsed.add(self.rate > 0, time),
            Counter.ENERGY_KCAL: float(bcd(frame[6:8]) or 0),
        }
        if self.strokes is not None:
            counters[Counter.STROKES] = float(self.strokes)
        live = {
            Live.STROKE_RATE_SPM: self.rate,
            Live.PACE_S_PER_500M: pace,
            Live.POWER_W: power_from_pace(pace),
        }
        hr = frame[8]
        return Sample(time, counters=counters, live=live, heart_rate_bpm=hr if 25 <= hr <= 250 else None)

    def _pace(self, distance: float, time: float) -> float:
        before, self.distance = self.distance, distance
        if self.rate <= 0 or before is None or distance < before:  # standing still, or set to 0
            self.steps.clear()
        elif distance > before:
            self.steps.append((time, distance))
        while len(self.steps) > 2 and self.steps[1][0] <= time - PACE_OVER_S:
            self.steps.popleft()
        if not self.steps or self.steps[-1][0] - self.steps[0][0] < PACE_AFTER_S:
            return 0.0
        (since, start), (until, end) = self.steps[0], self.steps[-1]
        return 500 * (until - since) / (end - start)


PROTOCOL = Protocol(
    id="cardiofit",
    label="SportPlus rower (Cardiofit)",
    names=("CARDIOFIT",),
    service=uuid16(0xFFF0),
    write=uuid16(0xFFF1),
    write_alt=uuid16(0xFFF2),
    write_response=True,
    notify=(uuid16(0xFFF1),),
    decoder=CardiofitDecoder,
    capabilities=BASIC,
    poll_s=1.0,
    auto=False,
)

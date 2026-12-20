# SPDX-License-Identifier: GPL-3.0-only
"""Reading a Concept2 PM3, PM4 or PM5 over USB: CSAFE frames in HID reports.

Written new after wemakewaves/PyRow and droogmic/Py3Row (BSD-2-Clause), which follow Concept2's
"PM Communication Interface Definition": the PM is a HID device (USB vendor 0x17A4); a request
is a standard CSAFE frame in a report of 21, 63 or 121 bytes (report ids 1, 4 and 2), and the
answer comes in a report of the same kind. PM-specific commands go inside the wrapper 0x1A
(CSAFE_SETUSERCFG1). The PM wants at least 50 ms between frames.

Each poll asks for the work time and distance, stroke rate, power, calories, heart rate, the
stroke state and the next part of the force curve; after each drive also the stroke's numbers.
The frames themselves (byte stuffing, checksum) are those of pm5.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..metrics import Capabilities, Counter, Live, Sample, StrokeEvent, StrokePhase
from .pm5 import LBS_PER_N, STANDARD_START, STOP, StrokeState, _checksum, stuff, unstuff

C2_VENDOR_ID = 0x17A4
MIN_FRAME_GAP_S = 0.05
REPORTS = ((21, 0x01), (63, 0x04), (121, 0x02))  # (size, report id)

WRAPPER = 0x1A  # CSAFE_SETUSERCFG1: PM-specific commands inside
# standard commands
GETSTATUS = 0x80
GETVERSION = 0x91
GETSERIAL = 0x94
GETCALORIES = 0xA3
GETCADENCE = 0xA7
GETHRCUR = 0xB0
GETPOWER = 0xB4
# PM-specific commands (in the wrapper)
PM_GET_WORKTIME = 0xA0
PM_GET_WORKDISTANCE = 0xA3
PM_GET_DRAGFACTOR = 0xC1
PM_GET_STROKESTATE = 0xBF
PM_GET_FORCEPLOTDATA = 0x6B  # one data byte: how many bytes of the curve to give (at most 32)
PM_GET_STROKESTATS = 0x6E  # one data byte, 0

STATUS_MASK = 0x0F
HR_INVALID = 255


class CsafeReadError(ValueError):
    pass


@dataclass(frozen=True)
class Command:
    code: int
    data: bytes = b""
    wrapped: bool = False  # a PM-specific command, inside the 0x1A wrapper

    def encode(self) -> bytes:
        if self.data or self.code < 0x80:
            return bytes([self.code, len(self.data)]) + self.data
        return bytes([self.code])


POLL = (
    Command(GETCADENCE),
    Command(GETPOWER),
    Command(GETCALORIES),
    Command(GETHRCUR),
    Command(PM_GET_WORKTIME, wrapped=True),
    Command(PM_GET_WORKDISTANCE, wrapped=True),
    Command(PM_GET_STROKESTATE, wrapped=True),
    Command(PM_GET_FORCEPLOTDATA, bytes([32]), wrapped=True),
)
AFTER_DRIVE = (
    Command(PM_GET_STROKESTATS, bytes([0]), wrapped=True),
    Command(PM_GET_DRAGFACTOR, wrapped=True),
)
IDENTIFY = (Command(GETVERSION), Command(GETSERIAL))


def request(commands: tuple[Command, ...], response_size: int = 121) -> bytes:
    """A HID report with one CSAFE frame: the standard commands first, then the wrapped ones."""
    content = bytearray()
    for c in commands:
        if not c.wrapped:
            content += c.encode()
    inner = b"".join(c.encode() for c in commands if c.wrapped)
    if inner:
        content += bytes([WRAPPER, len(inner)]) + inner
    frame = (
        bytes([STANDARD_START]) + stuff(bytes(content) + bytes([_checksum(bytes(content))])) + bytes([STOP])
    )
    need = max(len(frame) + 1, response_size)
    for size, report_id in REPORTS:
        if need <= size:
            return bytes([report_id]) + frame + bytes(size - 1 - len(frame))
    raise CsafeReadError("request too long for one report")


@dataclass
class Response:
    status: int
    values: dict[int, bytes] = field(default_factory=dict)  # (0x1A00 | code) for wrapped ones

    @property
    def state(self) -> int:
        return self.status & STATUS_MASK


def parse_report(report: bytes) -> Response:
    """The answer in a HID report (report id first)."""
    if len(report) < 4:
        raise CsafeReadError("report too short")
    start = report[1]
    if start not in (STANDARD_START, 0xF0):
        raise CsafeReadError("no start flag")
    try:
        stop = report.index(STOP, 2)
    except ValueError:
        raise CsafeReadError("no stop flag") from None
    body = unstuff(report[2 if start == STANDARD_START else 4 : stop])
    # The checksum covers the status byte (PyRow on real PMs; the PM5 over Bluetooth); the
    # examples in the definition leave it out, so that is taken too.
    if len(body) < 2 or (_checksum(body) != 0 and _checksum(body[1:]) != 0):
        raise CsafeReadError("checksum does not match")
    content = body[:-1]
    response = Response(content[0])
    _items(content[1:], 0, response.values)
    return response


def _items(content: bytes, prefix: int, out: dict[int, bytes]) -> None:
    i = 0
    while i + 1 < len(content):
        code, length = content[i], content[i + 1]
        data = content[i + 2 : i + 2 + length]
        if len(data) != length:
            raise CsafeReadError("answer cut short")
        if code == WRAPPER and prefix == 0:
            _items(data, WRAPPER << 8, out)
        else:
            out[prefix | code] = bytes(data)
        i += 2 + length


def _u(data: bytes | None, size: int, start: int = 0) -> int | None:
    if data is None or len(data) < start + size:
        return None
    return int.from_bytes(data[start : start + size], "little")


CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W, Live.STROKE_LENGTH_CM}),
    heart_rate=True,
    stroke_phases=True,
    force_curve=True,
    max_step={Counter.DISTANCE_M: 50, Counter.STROKES: 3, Counter.ELAPSED_S: 10},
)

W = WRAPPER << 8
DRIVING = StrokeState.DRIVING


@dataclass
class StrokeStats:
    stroke_length_m: float
    strokes: int
    work_j: float


def stroke_stats(data: bytes | None) -> StrokeStats | None:
    """PM_GET_STROKESTATS (16 bytes, "preliminary" in the definition): stroke distance (2), drive
    time (1), recovery time (2), stroke length in 0.01 m (1), stroke count (2), peak, impulse and
    average force (2 each), work per stroke in 0.1 J (2)."""
    if data is None or len(data) < 16:
        return None
    return StrokeStats(
        data[5] / 100, int.from_bytes(data[6:8], "little"), int.from_bytes(data[14:16], "little") / 10
    )


class PmCsafeDecoder:
    """Turns the PM's answers to each poll into Samples and StrokeEvents."""

    def __init__(self) -> None:
        self.stroke_state: int | None = None
        self.strokes = 0
        self.curve: list[int] = []  # lbs, the drive so far
        self.waiting_curve = False  # the drive is over; the rest of its curve may still come
        self.work_j: float | None = None
        self.drag_factor: int | None = None
        self.want_stats = False
        self.stats_due = 0  # polls left to wait for the stroke's numbers before the curve goes out

    def feed(self, response: Response, time: float) -> list[Sample | StrokeEvent]:
        v = response.values
        out: list[Sample | StrokeEvent] = []
        stats = stroke_stats(v.get(W | PM_GET_STROKESTATS))
        if stats is not None:
            self.work_j = stats.work_j or self.work_j
            self.stats_due = 0
        elif self.stats_due > 0:
            self.stats_due -= 1  # (a PM without the command: the curve goes without them)
        state = _u(v.get(W | PM_GET_STROKESTATE), 1)
        before = self.stroke_state
        if state is not None:
            self.stroke_state = state
            if before is not None and before != state:
                if state == DRIVING:
                    out.extend(self._curve_done(time))
                    self.strokes += 1
                    out.append(StrokeEvent(time, StrokePhase.DRIVE_START))
                elif before == DRIVING:
                    self.waiting_curve = True
                    self.want_stats = True
                    self.stats_due = 2
                    out.append(StrokeEvent(time, StrokePhase.RECOVERY_START))
        plot = v.get(W | PM_GET_FORCEPLOTDATA)
        got_points = False
        if plot:
            count = plot[0] // 2
            points = [int.from_bytes(plot[1 + 2 * i : 3 + 2 * i], "little") for i in range(count)]
            if points and (self.stroke_state == DRIVING or self.waiting_curve):
                self.curve.extend(points)
                got_points = True
        drag = _u(v.get(W | PM_GET_DRAGFACTOR), 1)
        if drag:
            self.drag_factor = drag

        counters: dict[Counter, float] = {Counter.STROKES: float(self.strokes)}
        # as on the PM's display, in 0.01 s and 0.1 m (a fifth byte holds a finer fraction)
        work_time = _u(v.get(W | PM_GET_WORKTIME), 4)
        if work_time is not None:
            counters[Counter.ELAPSED_S] = work_time / 100
        distance = _u(v.get(W | PM_GET_WORKDISTANCE), 4)
        if distance is not None:
            counters[Counter.DISTANCE_M] = distance / 10
        calories = _u(v.get(GETCALORIES), 2)
        if calories is not None:
            counters[Counter.ENERGY_KCAL] = float(calories)
        live: dict[Live, float] = {}
        rate = _u(v.get(GETCADENCE), 2)
        if rate is not None:
            live[Live.STROKE_RATE_SPM] = float(rate)
        power = _u(v.get(GETPOWER), 2)
        if power is not None:
            live[Live.POWER_W] = float(power)
            # the PM's own relation between power and pace: watts = 2.8 / (pace / 500 m)^3
            live[Live.PACE_S_PER_500M] = 500 * (2.8 / power) ** (1 / 3) if power > 0 else 0.0
        if stats is not None and stats.stroke_length_m:
            live[Live.STROKE_LENGTH_CM] = stats.stroke_length_m * 100
        hr = _u(v.get(GETHRCUR), 1)
        out.append(
            Sample(
                time, counters=counters, live=live, heart_rate_bpm=None if hr in (None, 0, HR_INVALID) else hr
            )
        )
        if self.waiting_curve and not got_points and plot is not None and self.stats_due == 0:
            out.extend(self._curve_done(time))  # the PM has given the whole curve
        return out

    def _curve_done(self, time: float) -> list[StrokeEvent]:
        curve, self.curve, self.waiting_curve = self.curve, [], False
        if not any(curve):
            return []
        force = tuple(round(lbs / LBS_PER_N) for lbs in curve)
        return [StrokeEvent(time, StrokePhase.STROKE_COMPLETE, force_curve_n=force, work_j=self.work_j)]

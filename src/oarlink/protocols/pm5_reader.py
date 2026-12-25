# SPDX-License-Identifier: GPL-3.0-only
"""Reading a Concept2 PM5 over Bluetooth: its notifications as Oarlink's Samples and StrokeEvents.

The other side of `pm5.py` (which offers a PM5 to apps): the same layouts, from Concept2's "PM5
Bluetooth Smart Communications Interface Definition", as Open Rowing Monitor (GPL-3.0) encodes
them in app/peripherals/ble/pm5, read here instead of written. Written new; the status rate
(0x0034, 100 ms) is from the same definition.

Messages read (little endian; multiplexed copies on 0x0080 carry one id byte in front):
- 0x0031 general status: elapsed time (0.01 s), distance (0.1 m), workout, interval and workout
  state, rowing state, stroke state, total work distance, duration, drag factor;
- 0x0032 additional status: speed, stroke rate, heart rate, current and average pace (0.01 s);
- 0x0033 additional status 2: interval count, average power, total calories;
- 0x0035 stroke data: drive length (0.01 m), drive time, recovery time, peak and average force
  (0.1 lbs), work per stroke (0.1 J), stroke count;
- 0x0036 additional stroke data: the stroke's power;
- 0x003D force curve: in lbs, split over up to 15 notifications, sampled in time;
- 0x0043 the newer force curve (firmware from March 2026): the same notifications, one point per
  3.5/3 inch of handle travel. After jonstraveladventures/pm5-force-logger (MIT), which saw it on a
  RowErg and had the distance confirmed by Concept2; written new. It comes just after 0x003D, for
  the same stroke: Oarlink takes this one, and 0x003D when it doesn't come.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..metrics import Average, Capabilities, Counter, Live, Sample, StrokeEvent, StrokePhase
from .pm5 import LBS_PER_N, Char, StrokeState

CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W, Live.STROKE_LENGTH_CM}),
    averages=frozenset({Average.AVG_POWER_W, Average.AVG_PACE_S_PER_500M}),
    heart_rate=True,
    stroke_phases=True,
    force_curve=True,
    # 3-byte fields: elapsed in 0.01 s rolls over after 46.6 hours, distance after 1678 km
    max_step={Counter.DISTANCE_M: 50, Counter.STROKES: 3, Counter.ELAPSED_S: 10},
)

# Status rate written to 0x0034: 3 = every 100 ms (0 = 1 s, 1 = 500 ms, 2 = 250 ms)
SAMPLE_RATE_100MS = 3
HR_INVALID = 255

POINT_CM = 3.5 / 3 * 2.54  # handle travel per point of 0x0043, on a RowErg model B to D
# The points cover about 90 % of the drive length the PM5 reports. Outside these shares POINT_CM
# can't be right (another machine, perhaps): the curve is then spread over the drive length instead.
POINTS_SHARE = (0.75, 1.1)
HOLD_S = 0.5  # how long 0x003D waits for its stroke's 0x0043
SAME_STROKE_S = 0.8  # two curves this close are one stroke's
GIVE_UP = 3  # strokes in a row without 0x0043, after which 0x003D no longer waits


def _u(data: bytes, start: int, size: int) -> int:
    return int.from_bytes(data[start : start + size], "little")


@dataclass
class GeneralStatus:
    elapsed_s: float
    distance_m: float
    workout_type: int
    interval_type: int
    workout_state: int
    rowing_state: int
    stroke_state: int
    total_work_distance_m: int
    drag_factor: int | None


def general_status(data: bytes) -> GeneralStatus | None:
    if len(data) < 18:
        return None
    return GeneralStatus(
        elapsed_s=_u(data, 0, 3) / 100,
        distance_m=_u(data, 3, 3) / 10,
        workout_type=data[6],
        interval_type=data[7],
        workout_state=data[8],
        rowing_state=data[9],
        stroke_state=data[10],
        total_work_distance_m=_u(data, 11, 3),
        drag_factor=data[18] if len(data) > 18 and data[18] else None,
    )


@dataclass
class AdditionalStatus:
    elapsed_s: float
    speed_m_s: float
    stroke_rate_spm: int
    heart_rate_bpm: int | None
    pace_s: float
    average_pace_s: float


def additional_status(data: bytes) -> AdditionalStatus | None:
    if len(data) < 10:
        return None
    hr = data[6]
    return AdditionalStatus(
        elapsed_s=_u(data, 0, 3) / 100,
        speed_m_s=_u(data, 3, 2) / 1000,
        stroke_rate_spm=data[5],
        heart_rate_bpm=None if hr in (0, HR_INVALID) else hr,
        pace_s=_u(data, 7, 2) / 100,
        average_pace_s=_u(data, 9, 2) / 100 if len(data) >= 11 else 0.0,
    )


@dataclass
class AdditionalStatus2:
    elapsed_s: float
    interval_count: int
    average_power_w: int | None
    total_kcal: int


def additional_status_2(data: bytes, multiplexed: bool = False) -> AdditionalStatus2 | None:
    """0x0033; the multiplexed copy leaves out the average power."""
    if len(data) < (6 if multiplexed else 8):
        return None
    if multiplexed:
        return AdditionalStatus2(_u(data, 0, 3) / 100, data[3], None, _u(data, 4, 2))
    return AdditionalStatus2(_u(data, 0, 3) / 100, data[3], _u(data, 4, 2), _u(data, 6, 2))


@dataclass
class StrokeData:
    elapsed_s: float
    distance_m: float
    drive_length_m: float
    drive_time_s: float
    recovery_time_s: float
    stroke_distance_m: float
    peak_force_n: float
    average_force_n: float
    work_j: float | None
    strokes: int


def stroke_data(data: bytes, multiplexed: bool = False) -> StrokeData | None:
    """0x0035; the multiplexed copy leaves out the work per stroke (it comes with 0x0036 there)."""
    if len(data) < (18 if multiplexed else 20):
        return None
    work = None if multiplexed else _u(data, 16, 2) / 10
    count = _u(data, 16, 2) if multiplexed else _u(data, 18, 2)
    return StrokeData(
        elapsed_s=_u(data, 0, 3) / 100,
        distance_m=_u(data, 3, 3) / 10,
        drive_length_m=data[6] / 100,
        drive_time_s=data[7] / 100,
        recovery_time_s=_u(data, 8, 2) / 100,
        stroke_distance_m=_u(data, 10, 2) / 100,
        peak_force_n=_u(data, 12, 2) / 10 / LBS_PER_N,
        average_force_n=_u(data, 14, 2) / 10 / LBS_PER_N,
        work_j=work,
        strokes=count,
    )


@dataclass
class AdditionalStrokeData:
    elapsed_s: float
    power_w: int
    strokes: int
    work_j: float | None  # only in the multiplexed copy


def additional_stroke_data(data: bytes, multiplexed: bool = False) -> AdditionalStrokeData | None:
    if len(data) < 9:
        return None
    work = _u(data, 15, 2) / 10 if multiplexed and len(data) >= 17 else None
    return AdditionalStrokeData(
        elapsed_s=_u(data, 0, 3) / 100, power_w=_u(data, 3, 2), strokes=_u(data, 7, 2), work_j=work
    )


@dataclass
class ForceCurve:
    """Puts the chunks of 0x003D or 0x0043 together; a new chunk 0 starts a new curve."""

    expected: int = 0
    values: list[int] = field(default_factory=list)
    next_chunk: int = 0

    def feed(self, data: bytes) -> tuple[int, ...] | None:
        """The whole curve in N once its last chunk is in, else None."""
        if len(data) < 2:
            return None
        chunks, words, number = data[0] >> 4, data[0] & 0x0F, data[1]
        if number == 0:
            self.expected, self.values, self.next_chunk = chunks, [], 0
        if number != self.next_chunk or chunks != self.expected or len(data) < 2 + 2 * words:
            self.next_chunk = -1  # a chunk lost: wait for the next curve
            return None
        self.values.extend(_u(data, 2 + 2 * i, 2) for i in range(words))
        self.next_chunk += 1
        if self.next_chunk == self.expected:
            curve = tuple(round(v / LBS_PER_N) for v in self.values)
            self.next_chunk = -1
            return curve
        return None


DRIVING = StrokeState.DRIVING


class Pm5Decoder:
    """Turns a PM5's notifications into Samples and StrokeEvents."""

    def __init__(self) -> None:
        self.expect_distance_curve(False)
        self.stroke_state: int | None = None
        self.work_j: float | None = None
        self.drive_cm: float | None = None
        self.drag_factor: int | None = None
        self.model: str | None = None

    def expect_distance_curve(self, offered: bool) -> None:
        """At every connection: whether this PM5 offers 0x0043."""
        self.curve, self.distance_curve = ForceCurve(), ForceCurve()
        self.offered = offered
        self.missed = 0  # strokes in a row without 0x0043
        self.held: tuple[float, tuple[int, ...]] | None = None  # 0x003D, waiting for 0x0043
        self.curve_at = float("-inf")  # when the last stroke's first curve came

    def feed(self, char: int, data: bytes, time: float) -> list[Sample | StrokeEvent]:
        """One notification of characteristic `char` (0x0031...); 0x0080 is taken apart here."""
        if char == Char.MULTIPLEXED:
            if not data:
                return []
            return self._feed(data[0], bytes(data[1:]), time, multiplexed=True)
        return self._feed(char, bytes(data), time, multiplexed=False)

    def _stroke(self, curve: tuple[int, ...], time: float, point_cm: float | None = None) -> StrokeEvent:
        return StrokeEvent(
            time,
            StrokePhase.STROKE_COMPLETE,
            force_curve_n=curve,
            force_curve_cm=point_cm,
            work_j=self.work_j,
        )

    def _by_time(self, curve: tuple[int, ...], time: float) -> list[StrokeEvent]:
        """0x003D is in. It waits a moment when 0x0043 may follow: a stroke may count only once."""
        if time - self.curve_at < SAME_STROKE_S:
            return []
        self.curve_at = time
        if self.offered and self.missed < GIVE_UP:
            self.held = (time, curve)
            return []
        return [self._stroke(curve, time)]

    def _by_distance(self, curve: tuple[int, ...], time: float) -> list[StrokeEvent]:
        self.missed = 0
        if self.held is None:
            if time - self.curve_at < SAME_STROKE_S:
                return []  # too late: this stroke went out with 0x003D
            self.curve_at = time
        self.held = None
        way = sum(1 for f in curve if f > 0) * POINT_CM
        low, high = POINTS_SHARE
        known = self.drive_cm is not None and low <= way / self.drive_cm <= high
        return [self._stroke(curve, time, round(POINT_CM, 3) if known else None)]

    def _overdue(self, time: float) -> list[StrokeEvent]:
        """The held 0x003D once its 0x0043 stays away; the status, ten times a second, keeps the time."""
        if self.held is None or time - self.held[0] <= HOLD_S:
            return []
        curve, self.held = self.held[1], None
        self.missed += 1
        return [self._stroke(curve, time)]

    def _feed(self, char: int, data: bytes, time: float, multiplexed: bool) -> list[Sample | StrokeEvent]:
        out: list[Sample | StrokeEvent] = [*self._overdue(time)]
        if char == Char.GENERAL_STATUS:
            g = general_status(data)
            if g is None:
                return out
            if g.drag_factor:
                self.drag_factor = g.drag_factor
            before, self.stroke_state = self.stroke_state, g.stroke_state
            if before is not None and before != g.stroke_state:
                if g.stroke_state == DRIVING:
                    out.append(StrokeEvent(time, StrokePhase.DRIVE_START))
                elif before == DRIVING:
                    out.append(StrokeEvent(time, StrokePhase.RECOVERY_START))
            out.append(
                Sample(time, counters={Counter.ELAPSED_S: g.elapsed_s, Counter.DISTANCE_M: g.distance_m})
            )
        elif char == Char.ADDITIONAL_STATUS:
            a = additional_status(data)
            if a is None:
                return out
            live = {Live.STROKE_RATE_SPM: float(a.stroke_rate_spm), Live.PACE_S_PER_500M: a.pace_s}
            averages = {Average.AVG_PACE_S_PER_500M: a.average_pace_s} if a.average_pace_s else {}
            out.append(Sample(time, live=live, averages=averages, heart_rate_bpm=a.heart_rate_bpm))
        elif char == Char.ADDITIONAL_STATUS_2:
            b = additional_status_2(data, multiplexed)
            if b is None:
                return out
            averages = {Average.AVG_POWER_W: float(b.average_power_w)} if b.average_power_w else {}
            out.append(Sample(time, counters={Counter.ENERGY_KCAL: float(b.total_kcal)}, averages=averages))
        elif char == Char.STROKE_DATA:
            s = stroke_data(data, multiplexed)
            if s is None:
                return out
            if s.work_j is not None:
                self.work_j = s.work_j
            self.drive_cm = s.drive_length_m * 100 or None
            live = {Live.STROKE_LENGTH_CM: s.drive_length_m * 100} if s.drive_length_m else {}
            out.append(Sample(time, counters={Counter.STROKES: float(s.strokes)}, live=live))
        elif char == Char.ADDITIONAL_STROKE_DATA:
            d = additional_stroke_data(data, multiplexed)
            if d is None:
                return out
            if d.work_j is not None:
                self.work_j = d.work_j
            out.append(Sample(time, live={Live.POWER_W: float(d.power_w)}))
        elif char == Char.FORCE_CURVE:
            curve = self.curve.feed(data)
            if curve is not None and any(curve):
                out.extend(self._by_time(curve, time))
        elif char == Char.FORCE_CURVE_DISTANCE:
            curve = self.distance_curve.feed(data)
            if curve is not None and any(curve):
                out.extend(self._by_distance(curve, time))
        return out

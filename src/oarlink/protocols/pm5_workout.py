# SPDX-License-Identifier: GPL-3.0-only
"""PM5 workouts: the plan an app programs over CSAFE, and the tracker that rows through it
and turns the session's Metrics into PM5 messages.

After Open Rowing Monitor's CsafeManagerService.js, C2toORMMapper.js (createWorkoutPlan),
Pm5RowingService.js and docs/PM5_Interface.md (GPL-3.0), rewritten.

Only the PM5 knows the plan: it shapes what the PM5 reports to the apps, as on a real PM5.
Oarlink's session, the recorder, FTMS and ANT+ go on as before.

How a workout runs here:

- without a plan it is Just Row; a programmed plan waits for the first stroke after the app's
  "prepare to row" (a Just Row workout in progress then ends first);
- an interval ends when its target is reached (distance, time or calories). Time counts while
  rowing, as Oarlink's session counts it, so a time interval waits during a pause (a PM5's
  clock runs on);
- a planned rest runs on the clock; strokes during it do not count, and the next interval
  starts when it is over. As on a PM5, the split data of an interval with a rest go out when
  the rest ends, with the rest in them;
- splits within an interval are reported when they are complete; an interval without
  splits is its own split;
- the workout ends after its last interval, at a reset, when the app terminates it, or
  END_AFTER_S after the last stroke. It is summarised if it had MIN_STROKES strokes, so apps
  do not log a few pulls on the handle;
- every value counts from the start of its workout, interval or split, as on a PM5.

Calories come from the source when it counts them, else from power with Concept2's formula
(kcal/h = 4 * 0.8604 * W + 300) while rowing [Afleiding: the formula as Concept2 publishes it].
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import IntEnum, StrEnum

from ..metrics import Counter, Metrics, SessionState
from . import pm5
from .pm5 import Char, CsafeCommand, Message, StrokeState, WorkoutState, _message, _n

log = logging.getLogger(__name__)

MIN_STROKES = 30
END_AFTER_S = 120.0
REPEATS = 25  # a repeating interval workout is rowed at most this often (as ORM)


class Kind(StrEnum):
    JUST_ROW = "just_row"
    DISTANCE = "distance"  # metres
    TIME = "time"  # seconds
    CALORIES = "calories"  # kcal


_INTERVAL_TYPE = {
    Kind.TIME: pm5.INTERVALTYPE_TIME,
    Kind.DISTANCE: pm5.INTERVALTYPE_DIST,
    Kind.CALORIES: pm5.INTERVALTYPE_CALORIE,
    Kind.JUST_ROW: pm5.INTERVALTYPE_NONE,
}
_DURATION_TYPE = {
    Kind.TIME: pm5.DURATION_TIME,
    Kind.DISTANCE: pm5.DURATION_DISTANCE,
    Kind.CALORIES: pm5.DURATION_CALORIES,
    Kind.JUST_ROW: pm5.DURATION_TIME,
}
_REPEATING = {
    pm5.WORKOUTTYPE_FIXEDTIME_INTERVAL,
    pm5.WORKOUTTYPE_FIXEDDIST_INTERVAL,
    pm5.WORKOUTTYPE_FIXEDCALS_INTERVAL,
}
_JUST_ROW_TYPES = {pm5.WORKOUTTYPE_JUSTROW_NOSPLITS, pm5.WORKOUTTYPE_JUSTROW_SPLITS}


@dataclass(frozen=True)
class Target:
    kind: Kind = Kind.JUST_ROW
    amount: float = 0.0

    @property
    def open(self) -> bool:
        return self.kind is Kind.JUST_ROW or self.amount <= 0


@dataclass(frozen=True)
class Interval:
    target: Target = Target()
    rest_s: float = 0.0
    split: Target | None = None  # None: the interval is its own split


@dataclass(frozen=True)
class Plan:
    workout_type: int
    intervals: tuple[Interval, ...]
    programmed: bool = True


JUST_ROW = Plan(pm5.WORKOUTTYPE_JUSTROW_NOSPLITS, (Interval(),), programmed=False)


# ---------------------------------------------------------------------- building a plan


def _target(data: bytes) -> Target:
    """CSAFE duration: a type byte, then a big-endian uint32 (0.01 s, kcal or m)."""
    if len(data) < 5:
        return Target()
    value = int.from_bytes(data[1:5], "big")
    kind = {
        pm5.DURATION_TIME: Kind.TIME,
        pm5.DURATION_CALORIES: Kind.CALORIES,
        pm5.DURATION_DISTANCE: Kind.DISTANCE,
    }.get(data[0])
    if kind is None or value <= 0:
        return Target()
    return Target(kind, value / 100.0 if kind is Kind.TIME else float(value))


class PlanBuilder:
    """Collects the CSAFE commands that program a workout; build() at "prepare to row"."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.workout_type = pm5.WORKOUTTYPE_JUSTROW_NOSPLITS
        self._intervals: list[Interval] = []
        self._pending_just_row = False
        self._split: Target | None = None

    def command(self, c: CsafeCommand) -> None:
        data = c.data
        if c.command == pm5.PM_SET_WORKOUTINTERVALCOUNT:
            if data and data[0] == 0:
                self.reset()
        elif c.command == pm5.PM_SET_WORKOUTTYPE and data:
            self.workout_type = data[0]
        elif c.command == pm5.PM_SET_INTERVALTYPE and data:
            self._flush()
            self._pending_just_row = data[0] == pm5.INTERVALTYPE_NONE
        elif c.command == pm5.PM_SET_WORKOUTDURATION:
            self._pending_just_row = False
            self._intervals.append(Interval(_target(data)))
        elif c.command == pm5.PM_SET_SPLITDURATION:
            split = _target(data)
            self._split = split
            if self._intervals and not split.open:
                self._intervals[-1] = replace(self._intervals[-1], split=split)
        elif c.command == pm5.PM_SET_RESTDURATION and len(data) >= 2:
            rest = int.from_bytes(data[:2], "big")
            if rest > 0 and self._intervals:
                self._intervals[-1] = replace(self._intervals[-1], rest_s=float(rest))

    def _flush(self) -> None:
        if self._pending_just_row:
            self._intervals.append(Interval())
            self._pending_just_row = False

    def build(self) -> Plan:
        self._flush()
        kind = self.workout_type
        intervals = self._intervals
        if kind in _JUST_ROW_TYPES or not intervals:
            split = self._split if self._split is not None and not self._split.open else None
            plan = Plan(
                kind if kind in _JUST_ROW_TYPES else pm5.WORKOUTTYPE_JUSTROW_NOSPLITS,
                (Interval(split=split),),
            )
        else:
            if kind in _REPEATING:
                intervals = intervals[-1:] * REPEATS
            elif len(intervals) == 1 or kind != pm5.WORKOUTTYPE_VARIABLE_INTERVAL:
                intervals = intervals[:1]
            last = replace(intervals[-1], rest_s=0.0)  # no rest after the last interval
            plan = Plan(kind, (*intervals[:-1], last))
        self.reset()
        return plan


# ---------------------------------------------------------------------- the tracker


@dataclass
class _HeartRates:
    count: int = 0
    total: int = 0
    low: int = 0
    high: int = 0
    last: int = 0

    def add(self, bpm: int | None) -> None:
        if not bpm:
            return
        self.count += 1
        self.total += bpm
        self.low = bpm if self.count == 1 else min(self.low, bpm)
        self.high = max(self.high, bpm)
        self.last = bpm

    @property
    def average(self) -> float:
        return self.total / self.count if self.count else 0.0


@dataclass
class _Totals:
    """Running totals since the tracker started; segments keep a copy of them at their start."""

    elapsed: float = 0.0
    distance: float = 0.0
    strokes: int = 0
    kcal: float = 0.0
    power_ws: float = 0.0
    power_s: float = 0.0
    time: float = 0.0
    heart: _HeartRates = field(default_factory=_HeartRates)

    def mark(self) -> _Totals:
        return replace(self, heart=_HeartRates())


@dataclass(frozen=True)
class Values:
    """A segment's values: from its start to now (or to its end)."""

    elapsed: float = 0.0
    distance: float = 0.0
    strokes: int = 0
    kcal: float = 0.0
    power: float | None = None
    heart_rate: float = 0.0

    @property
    def pace(self) -> float | None:
        return 500.0 * self.elapsed / self.distance if self.distance > 0 else None

    @property
    def speed(self) -> float | None:
        return self.distance / self.elapsed if self.elapsed > 0 else None

    @property
    def spm(self) -> float | None:
        return self.strokes * 60.0 / self.elapsed if self.elapsed > 0 else None

    @property
    def kcal_per_hour(self) -> float | None:
        return self.kcal * 3600.0 / self.elapsed if self.elapsed > 0 else None

    def amount(self, kind: Kind) -> float:
        return {Kind.DISTANCE: self.distance, Kind.TIME: self.elapsed, Kind.CALORIES: self.kcal}.get(
            kind, 0.0
        )

    def __add__(self, other: Values) -> Values:
        elapsed = self.elapsed + other.elapsed
        power = None
        if elapsed > 0 and (self.power is not None or other.power is not None):
            power = ((self.power or 0) * self.elapsed + (other.power or 0) * other.elapsed) / elapsed
        return Values(
            elapsed,
            self.distance + other.distance,
            self.strokes + other.strokes,
            self.kcal + other.kcal,
            power,
        )


class Phase(IntEnum):
    WAITING = 0
    WORK = 1
    REST = 2
    ENDED = 3


@dataclass(frozen=True)
class _Split:
    """A completed split or interval, as 0x0037 and 0x0038 report it."""

    interval: Values
    split: Values
    rest_s: float
    interval_type: int
    number: int


def kcal_per_hour(power_w: float) -> float:
    return 4 * 0.8604 * power_w + 300


# No drive or recovery flag for this long: the stroke data goes out at each new stroke instead
FLAGS_GONE_S = 10.0


class Pm5Tracker:
    """Turns the session's Metrics into PM5 messages: status on a timer, the rest on events."""

    def __init__(
        self,
        wall_clock: Callable[[], dt.datetime] = dt.datetime.now,
        end_after_s: float = END_AFTER_S,
        min_strokes: int = MIN_STROKES,
    ) -> None:
        self.wall_clock = wall_clock
        self.end_after_s = end_after_s
        self.min_strokes = min_strokes
        self.latest: Metrics | None = None
        self.plan = JUST_ROW
        self.phase = Phase.WAITING
        self.index = 0  # the interval being rowed (or rested after)
        self.number = 0  # the PM5's interval count
        self._now = _Totals()
        self._workout = self._interval = self._split = _Totals()
        self._started: dt.datetime | None = None
        self._last_stroke_time = 0.0
        self._rest_end = 0.0
        self._rested: _Split | None = None  # reported when the rest ends
        self._shown: Values | None = None  # the interval's values, frozen during a rest or after the end
        self._work = Values()  # completed intervals, without rest
        self._rest_total_s = 0.0
        self._last_split = Values()
        self._drive_start: float | None = None
        self._recovery_start: float | None = None
        self._flag_time: float | None = None  # the last drive or recovery flag (Metrics clock)
        self._drive_s = self._recovery_s = 0.0
        self._stroke_distance_m = 0.0
        self._distance_at_stroke = 0.0
        self._force_n: tuple[int, ...] = ()
        self._work_j: float | None = None
        self._reports = 0  # splits reported in this workout
        self._rested_since_end = False  # after a workout's end, a new one waits for a pause (or terminate)

    # ------------------------------------------------------------------ the plan

    @property
    def interval(self) -> Interval:
        return self.plan.intervals[min(self.index, len(self.plan.intervals) - 1)]

    @property
    def in_workout(self) -> bool:
        return self.phase in (Phase.WORK, Phase.REST)

    def program(self, plan: Plan) -> list[Message]:
        """The app's plan: it starts at the next stroke. A workout in progress ends first."""
        out = self._end(summary=True) if self.in_workout else []
        self.plan = plan
        self.phase = Phase.WAITING
        self._shown = None
        log.info(
            "PM5 workout programmed: type %d, %s",
            plan.workout_type,
            ", ".join(
                f"{i.target.kind.value} {i.target.amount:g}" + (f" + rest {i.rest_s:g} s" if i.rest_s else "")
                for i in plan.intervals[:3]
            )
            + (" ..." if len(plan.intervals) > 3 else ""),
        )
        return out

    def terminate(self) -> list[Message]:
        """The app ends the workout (EXR does so when it connects, and before it programs one).
        The next stroke starts a new Just Row at once, as on a PM5: no pause is needed, unlike after
        a workout that ended by itself. EXR connected while rowing showed 0 s/m and 0:00 until a
        pause (Pi test of 16 December 2026)."""
        out = self._end(summary=True) if self.in_workout else []
        self.plan = JUST_ROW
        self._rested_since_end = True
        if self.phase is Phase.WAITING:
            self._shown = None
        return out

    # ------------------------------------------------------------------ values

    def _values(self, mark: _Totals) -> Values:
        now = self._now
        power_s = now.power_s - mark.power_s
        return Values(
            elapsed=max(now.elapsed - mark.elapsed, 0.0),
            distance=max(now.distance - mark.distance, 0.0),
            strokes=max(now.strokes - mark.strokes, 0),
            kcal=max(now.kcal - mark.kcal, 0.0),
            power=(now.power_ws - mark.power_ws) / power_s if power_s > 0 else None,
            heart_rate=mark.heart.average,
        )

    def interval_values(self) -> Values:
        if self._shown is not None:
            return self._shown
        if self.phase is not Phase.WORK:
            return Values()
        return self._clamped(self._values(self._interval), self.interval.target)

    @staticmethod
    def _clamped(v: Values, target: Target) -> Values:
        if target.open:
            return v
        if target.kind is Kind.DISTANCE:
            return replace(v, distance=min(v.distance, target.amount))
        if target.kind is Kind.TIME:
            return replace(v, elapsed=min(v.elapsed, target.amount))
        return replace(v, kcal=min(v.kcal, target.amount))

    def workout_values(self) -> Values:
        if self.phase is Phase.WORK:
            return self._work + self.interval_values()
        return self._work

    def _split_values(self) -> Values:
        return self._values(self._split) if self.phase is Phase.WORK else Values()

    # ------------------------------------------------------------------ events

    def _account(self, prev: Metrics | None, m: Metrics) -> None:
        now = self._now
        step = max(m.time - prev.time, 0.0) if prev is not None else 0.0
        rowing = m.state is SessionState.ROWING
        now.elapsed, now.distance, now.strokes, now.time = m.elapsed_s, m.distance_m, m.strokes, m.time
        if Counter.ENERGY_KCAL in m.capabilities.counters:
            now.kcal = m.energy_kcal
        elif rowing and m.power_w:
            now.kcal += kcal_per_hour(m.power_w) * step / 3600.0
        if rowing and m.power_w is not None:
            now.power_ws += m.power_w * step
            now.power_s += step
        if self.phase is Phase.WORK:
            self._workout.heart.add(m.heart_rate_bpm)
            self._split.heart.add(m.heart_rate_bpm)

    def update(self, m: Metrics) -> list[Message]:
        """Take the session's newest Metrics; return what to send now (besides status)."""
        prev = self.latest
        self.latest = m
        reset = prev is not None and (m.strokes < prev.strokes or m.distance_m < prev.distance_m - 1)
        out: list[Message] = []
        if reset:
            out += self._end(summary=True) if self.in_workout else []
            self._now = _Totals()
            self._account(None, m)
            self.phase, self._shown = Phase.WAITING, None
            return out
        self._account(prev, m)
        new_stroke = prev is not None and m.strokes > prev.strokes
        if self.phase is Phase.REST and m.time >= self._rest_end:
            out += self._rest_over()
        if self.phase is Phase.WORK and m.time - self._last_stroke_time > self.end_after_s:
            return out + self._end(summary=True)
        if self.phase is Phase.ENDED and m.state is not SessionState.ROWING:
            self._rested_since_end = True
        may_begin = self.phase is Phase.WAITING or (self.phase is Phase.ENDED and self._rested_since_end)
        if may_begin and new_stroke and prev is not None:
            self._begin(prev)
        if self.phase is not Phase.WORK:
            return out
        if m.stroke_complete and m.force_curve_n and not m.capabilities.force_relative:  # apps read pounds
            self._force_n = m.force_curve_n
        if m.stroke_complete and m.work_j is not None:
            self._work_j = m.work_j
        if new_stroke:
            self._last_stroke_time = m.time
            self._stroke_distance_m = m.distance_m - self._distance_at_stroke
            self._distance_at_stroke = m.distance_m
        out += self._stroke_messages(m, new_stroke)
        out += self._check_targets()
        return out

    def _stroke_messages(self, m: Metrics, new_stroke: bool) -> list[Message]:
        out = []
        if m.drive_start or m.recovery_start:
            self._flag_time = m.time
        # Stroke data at the recovery's start when the drive flags come; else at each new stroke.
        # A source that should send flags may not: a live SmartRow sent none on 19 Dec 2026 (only
        # its V3 records carry them), so EXR, which takes its strokes from 0x0036, never moved.
        phases = (
            m.capabilities.stroke_phases
            and self._flag_time is not None
            and m.time - self._flag_time <= FLAGS_GONE_S
        )
        if m.drive_start:
            if self._recovery_start is not None:
                self._recovery_s = m.time - self._recovery_start
            self._drive_start = m.time
            out.append(self.stroke_data())
        if m.recovery_start:
            if self._drive_start is not None:
                self._drive_s = m.time - self._drive_start
            self._recovery_start = m.time
        if (m.recovery_start and phases) or (new_stroke and not phases):
            out += [self.stroke_data(), self.additional_stroke_data()]
        return out

    def force_curve_due(self, m: Metrics) -> tuple[int, ...]:
        """The force curve to send for this Metrics, if any."""
        if m.capabilities.force_relative:
            return ()
        return m.force_curve_n if m.stroke_complete and self.phase is Phase.WORK else ()

    def _begin(self, before: Metrics) -> None:
        """The first stroke: the workout starts with the totals just before it."""
        if self.phase is Phase.ENDED and self.plan.programmed:
            self.plan = JUST_ROW  # a programmed workout is rowed once; after it, Just Row
        self.phase = Phase.WORK
        self.index = self.number = self._reports = 0
        start = replace(
            self._now.mark(), elapsed=before.elapsed_s, distance=before.distance_m, strokes=before.strokes
        )
        self._workout, self._interval, self._split = start, start.mark(), start.mark()
        self._started = self.wall_clock()
        self._shown = self._rested = None
        self._work, self._last_split, self._rest_total_s = Values(), Values(), 0.0
        self._drive_start = self._recovery_start = None
        self._drive_s = self._recovery_s = 0.0
        self._stroke_distance_m = 0.0
        self._distance_at_stroke = before.distance_m
        self._force_n, self._work_j = (), None
        self._last_stroke_time = self.latest.time if self.latest else 0.0
        log.debug("PM5 workout started (%s)", "programmed" if self.plan.programmed else "Just Row")

    def _check_targets(self) -> list[Message]:
        interval = self.interval
        target = interval.target
        raw = self._values(self._interval)
        if not target.open and raw.amount(target.kind) >= target.amount:
            return self._interval_done()
        split = interval.split
        if split is not None and not split.open and self._split_values().amount(split.kind) >= split.amount:
            return self._split_done()
        return []

    def _split_report(self, split: Values, rest_s: float = 0.0) -> _Split:
        return _Split(
            interval=self.interval_values(),
            split=split,
            rest_s=rest_s,
            interval_type=_INTERVAL_TYPE[self.interval.target.kind],
            number=self.number + 1,
        )

    def _split_done(self) -> list[Message]:
        split = self._clamped(self._split_values(), self.interval.split or Target())
        report = self._split_report(split)
        self.number += 1
        self._last_split = split
        self._split = self._now.mark()
        return self.split_messages(report)

    def _interval_done(self) -> list[Message]:
        interval = self.interval
        done = self.interval_values()
        split = self._clamped(self._split_values(), interval.split or interval.target)
        self._work = self._work + done
        last = self.index >= len(self.plan.intervals) - 1
        if interval.rest_s > 0 and not last:
            self._rested = self._split_report(split)
            self._shown = done
            self.number += 1  # a PM5 counts the rest as an interval of its own
            self._last_split = split
            self.phase = Phase.REST
            self._rest_end = self._now.time + interval.rest_s
            return []
        report = self._split_report(split)
        self._shown = done
        out = self.split_messages(report)
        self.number += 1
        self._last_split = split
        if last:
            self._shown = done
            return out + self._end(summary=True, final_split=False)
        self._next_interval()
        return out

    def _rest_over(self) -> list[Message]:
        rest_s = self.interval.rest_s
        self._rest_total_s += rest_s
        report = replace(self._rested, rest_s=rest_s) if self._rested is not None else None
        self._next_interval()
        out = [self.stroke_data(), self.additional_stroke_data()]  # all 0, as a PM5 does
        out += self.status()
        if report is not None:
            out += self.split_messages(report)
        self.number += 1
        return out

    def _next_interval(self) -> None:
        self.index += 1
        self.phase = Phase.WORK
        self._interval = self._split = self._now.mark()
        self._shown = self._rested = None
        self._last_stroke_time = self._now.time

    def _end(self, summary: bool, final_split: bool = True) -> list[Message]:
        """End the workout; its summary if it was long enough to be one."""
        if not self.in_workout:
            return []
        out: list[Message] = []
        if self.phase is Phase.WORK and final_split:
            done = self.interval_values()
            split = self._split_values()
            if done.strokes or done.distance:
                out += self.split_messages(self._split_report(split))
                self.number += 1
            self._work = self._work + done
            self._shown = done
        if self.phase is Phase.REST and self._rested is not None:
            out += self.split_messages(self._rested)
            self.number += 1
        self.phase = Phase.ENDED
        self._rested_since_end = False
        if self._work.strokes < self.min_strokes:
            self.phase, self._shown = Phase.WAITING, None
            return []
        return out + (self.workout_end() if summary else [])

    # ------------------------------------------------------------------ status (timer)

    def _workout_state(self) -> WorkoutState:
        if self.phase is Phase.ENDED:
            return WorkoutState.WORKOUT_END
        if self.phase is Phase.REST:
            return WorkoutState.INTERVAL_REST
        if self.phase is not Phase.WORK:
            return WorkoutState.WAIT_TO_BEGIN
        if len(self.plan.intervals) == 1:
            return WorkoutState.WORKOUT_ROW
        if self.interval.target.kind is Kind.DISTANCE:
            return WorkoutState.INTERVAL_WORK_DISTANCE
        return WorkoutState.INTERVAL_WORK_TIME

    def _rowing(self, m: Metrics) -> bool:
        return self.phase is Phase.WORK and m.state is SessionState.ROWING

    def _stroke_state(self, m: Metrics) -> StrokeState:
        if not self._rowing(m):
            return StrokeState.WAITING_FOR_MIN_SPEED
        if self._drive_start is not None and (
            self._recovery_start is None or self._drive_start > self._recovery_start
        ):
            return StrokeState.DRIVING
        return StrokeState.RECOVERY

    def _live(self, m: Metrics, value: float | None) -> float | None:
        return value if self._rowing(m) else None

    def _m(self) -> Metrics:
        assert self.latest is not None
        return self.latest

    def status(self) -> list[Message]:
        """0x0031, 0x0032, 0x0033 and 0x003E: sent on the app's chosen rate."""
        if self.latest is None:
            return []
        return [
            self.general_status(),
            self.additional_status(),
            self.additional_status_2(),
            self.additional_status_3(),
        ]

    def general_status(self) -> Message:
        m = self._m()
        v = self.interval_values()
        target = self.interval.target
        interval_type = pm5.INTERVALTYPE_REST if self.phase is Phase.REST else _INTERVAL_TYPE[target.kind]
        duration = 0.0 if target.open else target.amount * (100 if target.kind is Kind.TIME else 1)
        body = (
            _n(v.elapsed, 100, 3)
            + _n(v.distance, 10, 3)
            + bytes(
                [
                    self.plan.workout_type,
                    interval_type,
                    self._workout_state(),
                    pm5.RowingState.ACTIVE if self._rowing(m) else pm5.RowingState.INACTIVE,
                    self._stroke_state(m),
                ]
            )
            + _n(self.workout_values().distance, 1, 3)  # total work distance
            + _n(duration, 1, 3)
            + bytes([_DURATION_TYPE[target.kind], 0])  # duration type, drag factor (unknown)
        )
        return _message(Char.GENERAL_STATUS, body, body)

    def additional_status(self) -> Message:
        m = self._m()
        v = self.interval_values()
        pace = self._live(m, m.pace_s_per_500m)
        speed = 500.0 / pace if pace else None
        rest_left = max(self._rest_end - self._now.time, 0.0) if self.phase is Phase.REST else 0.0
        head = (
            _n(v.elapsed, 100, 3)
            + _n(speed, 1000, 2)
            + _n(self._live(m, m.stroke_rate_spm), 1, 1)
            + _n(m.heart_rate_bpm, 1, 1)  # 0 when unknown, as ORM: apps show 255 otherwise
            + _n(pace, 100, 2)
            + _n(v.pace, 100, 2)
            + _n(0, 1, 2)  # rest distance
            + _n(rest_left, 100, 3)
        )
        erg = bytes([pm5.ERG_MODEL_D])
        return _message(Char.ADDITIONAL_STATUS, head + erg, head + _n(self._live(m, m.power_w), 1, 2) + erg)

    def additional_status_2(self) -> Message:
        m = self._m()
        v = self.interval_values()
        split = self._split_values()
        head = _n(v.elapsed, 100, 3) + bytes([min(self.number, 255)])
        tail = (
            _n(self.workout_values().kcal, 1, 2)
            + _n(split.pace, 100, 2)
            + _n(split.power, 1, 2)
            + _n(split.kcal_per_hour, 1, 2)
            + _n(self._last_split.elapsed, 100, 3)
            + _n(self._last_split.distance, 1, 3)
        )
        power = _n(self._live(m, m.power_w), 1, 2)
        return _message(Char.ADDITIONAL_STATUS_2, head + power + tail, head + tail)

    def additional_status_3(self) -> Message:
        m = self._m()
        if self.phase is Phase.ENDED:
            op = pm5.OperationalState.IDLE
        elif self._rowing(m):
            op = pm5.OperationalState.WORKOUT
        elif self.in_workout:
            op = pm5.OperationalState.PAUSE
        else:
            op = pm5.OperationalState.READY
        # state, not verified, screen 1, no error, no calibration (3), no game, no score
        body = bytes([op, 0]) + _n(1, 1, 2) + _n(0, 1, 2) + bytes([0, 0, 0, 0]) + _n(0, 1, 2)
        return _message(Char.ADDITIONAL_STATUS_3, body, body)

    # ------------------------------------------------------------------ strokes

    def stroke_data(self) -> Message:
        v = self.interval_values()
        force = self._force_n if self.phase is Phase.WORK else ()
        peak = max(force) if force else None
        average = sum(force) / len(force) if force else None
        m = self._m()
        working = self.phase is Phase.WORK
        stroke_length = m.stroke_length_cm / 100.0 if m.stroke_length_cm and working else None
        head = (
            _n(v.elapsed, 100, 3)
            + _n(v.distance, 10, 3)
            + _n(stroke_length, 100, 1)
            + _n(self._drive_s if working else 0, 100, 1)
            + _n(self._recovery_s if working else 0, 100, 2)
            + _n(self._stroke_distance_m if working else 0, 100, 2)
            + _n(peak * pm5.LBS_PER_N if peak else None, 10, 2)
            + _n(average * pm5.LBS_PER_N if average else None, 10, 2)
        )
        work = _n(self._work_j if working else None, 10, 2)
        count = _n(v.strokes, 1, 2)
        return _message(Char.STROKE_DATA, head + work + count, head + count)

    def _projected(self, v: Values) -> tuple[float | None, float | None]:
        """(work time, work distance) at the end of the interval, at the pace so far."""
        target = self.interval.target
        speed = v.speed
        if target.open or not speed or self.phase is not Phase.WORK:
            return None, None
        if target.kind is Kind.DISTANCE:
            return v.elapsed + (target.amount - v.distance) / speed, target.amount
        if target.kind is Kind.TIME:
            return target.amount, v.distance + (target.amount - v.elapsed) * speed
        return None, None

    def additional_stroke_data(self) -> Message:
        m = self._m()
        v = self.interval_values()
        work_time, work_distance = self._projected(v)
        body = (
            _n(v.elapsed, 100, 3)
            + _n(self._live(m, m.power_w), 1, 2)
            + _n(0, 1, 2)  # stroke calories: not measured
            + _n(v.strokes, 1, 2)
            + _n(work_time, 1, 3)
            + _n(work_distance, 1, 3)
        )
        work = _n(self._work_j if self.phase is Phase.WORK else None, 10, 2)
        return _message(Char.ADDITIONAL_STROKE_DATA, body, body + work)

    # ------------------------------------------------------------------ splits

    def split_messages(self, r: _Split) -> list[Message]:
        """0x0037 and 0x0038 about a completed split or interval."""
        split = r.split
        self._reports += 1
        number = bytes([min(r.number, 255)])
        data = (
            _n(r.interval.elapsed, 100, 3)
            + _n(r.interval.distance, 10, 3)
            + _n(split.elapsed, 10, 3)
            + _n(split.distance, 1, 3)
            + _n(r.rest_s, 1, 2)
            + _n(0, 1, 2)  # rest distance
            + bytes([r.interval_type])
            + number
        )
        additional = (
            _n(r.interval.elapsed, 100, 3)
            + _n(split.spm, 1, 1)
            + _n(split.heart_rate, 1, 1)
            + bytes([0])  # rest heart rate
            + _n(split.pace, 10, 2)
            + _n(split.kcal, 1, 2)
            + _n(split.kcal_per_hour, 1, 2)
            + _n(split.speed, 1000, 2)
            + _n(split.power, 1, 2)
            + bytes([255])  # drag factor unknown
            + number
            + bytes([pm5.ERG_MODEL_D])
        )
        return [
            _message(Char.SPLIT_DATA, data, data),
            _message(Char.ADDITIONAL_SPLIT_DATA, additional, additional),
        ]

    # ------------------------------------------------------------------ end of the workout

    def workout_end(self) -> list[Message]:
        """0x0039, 0x003A, 0x003C and 0x003F, as a PM5 sends them when a workout ends."""
        w = self._work
        hr = self._workout.heart
        when = self._started or self.wall_clock()
        stamp = _n(pm5.c2_date(when), 1, 2) + _n(pm5.c2_time(when), 1, 2)
        summary = (
            stamp
            + _n(w.elapsed, 100, 3)
            + _n(w.distance, 10, 3)
            + _n(w.spm, 1, 1)
            + bytes(min(v, 255) for v in (hr.last, round(hr.average), hr.low, hr.high))
            + bytes([255, 0, self.plan.workout_type])  # drag factor unknown, no recovery HR
        )
        first = self.plan.intervals[0]
        size_target = first.split if first.split is not None and not first.split.open else first.target
        size = w.elapsed if size_target.open else size_target.amount
        additional_tail = (
            _n(size, 1, 2)
            + bytes([min(max(self._reports, 1), 255)])  # number of splits or intervals
            + _n(w.kcal, 1, 2)
            + _n(w.power, 1, 2)
            + _n(0, 1, 3)  # rest distance
            + _n(self._rest_total_s, 1, 2)
            + _n(w.kcal_per_hour, 1, 2)
        )
        summary_2 = stamp + _n(w.pace, 10, 2) + bytes([0]) + _n(0, 1, 2) + bytes([pm5.ERG_MODEL_D])
        workout_hash = int(when.timestamp()).to_bytes(8, "little")
        logged = workout_hash + _n(0, 1, 4) + _n(0, 1, 2) + bytes([pm5.ERG_MODEL_D])
        return [
            _message(Char.WORKOUT_SUMMARY, summary + _n(w.pace, 10, 2), summary),
            _message(
                Char.ADDITIONAL_WORKOUT_SUMMARY,
                stamp + bytes([_INTERVAL_TYPE[first.target.kind]]) + additional_tail,
                stamp + additional_tail,
            ),
            _message(Char.ADDITIONAL_WORKOUT_SUMMARY_2, None, summary_2),
            _message(Char.LOGGED_WORKOUT, logged, logged),
        ]

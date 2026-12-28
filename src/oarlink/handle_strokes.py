# SPDX-License-Identifier: GPL-3.0-only
"""Drive and recovery from a phone on the handle, live, for rowers that don't send that timing.

The handle goes out and back once a stroke. Its acceleration along the way it moves gives its speed,
and the two moments that speed is zero are the catch and the finish:

- the way it moves is the direction with the most acceleration in it (the phone may sit on the handle
  any way round); the drive is the faster of the two ways;
- adding up acceleration drifts, so it is only ever done over one stroke, from the fastest moment of
  one drive to that of the next. Over that time the handle is back where it was and as fast as it
  was, and those two facts take the drift out;
- so a stroke's catch and finish are known at the fastest moment of the next drive, a stroke later.

With the drive's ends known, adding up its speed gives the way the handle went (the median over a row
was 132 cm where the SmartRow gave 138). Together with a seat sensor that gives Kleshnev's Rowing
Style Factor (4.1.7): how far the seat goes while the handle goes the first fifth of the stroke.

The recordings it was checked
with, against a SmartRow's finish and a seat pod's catch, are in the notes of 23 to 25 December 2026.
"""

from __future__ import annotations

import itertools
import math
import statistics
from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

STEP_S = 0.02
GAP_S = 0.5  # a longer gap in the samples starts again
AXIS_S = 20.0  # how long the direction is learnt over
AXIS_FROM_S = 3.0
STILL_S, STILL_MAX = 1.5, 0.35  # at rest: no sample this far (m/s2) from the first, for so long
FOUND_MIN = 3  # so many strokes timed: the direction is right
LEAK_S = 0.8  # the rough speed, only to find each drive's fastest moment
SMOOTH_N = 5  # samples averaged (0.1 s): what comes out belongs to the middle one
PERIOD_MIN_S, PERIOD_MAX_S = 1.1, 6.0  # 55 a minute to 10; longer is a pause
FAST_MIN = 0.5  # m/s: a drive slower than this is someone moving the phone about
FALL = 0.6  # past the fastest moment once the rough speed is down to this share of it
AIM_AT = 0.45  # ... and a drive is one that reaches this share of the ones before it
WAY_STEP_S, WAY_N = 0.04, 25  # the start of the drive: 1 s
EARLY = 0.2  # the part of the stroke the Rowing Style Factor is about
CURVE_N = 61  # points of a stroke's speed, catch to catch, for the phone's own screen
SHARE_LO, SHARE_HI = 0.15, 0.65  # of the stroke spent on the drive; outside it, not a rowing stroke


@dataclass(frozen=True)
class HandleStroke:
    """One whole stroke: catch, finish and the next catch, on the clock of the samples."""

    catch: float
    finish: float
    next_catch: float
    way: tuple[float, ...] = ()  # cm the handle has gone, every WAY_STEP_S from the catch on
    length_cm: float = 0.0

    @property
    def drive_s(self) -> float:
        return self.finish - self.catch

    @property
    def recovery_s(self) -> float:
        return self.next_catch - self.finish


def resampled(values: Sequence[tuple[float, float]], start: float, end: float) -> list[float]:
    """(time, value)s as CURVE_N even points from start to end, each the mean of 0.1 s around it."""
    times = [t for t, _ in values]
    out = []
    for i in range(CURVE_N):
        t = start + (end - start) * i / (CURVE_N - 1)
        a, b = bisect_left(times, t - 0.05), bisect_right(times, t + 0.05)
        near = values[a:b] or values[max(0, a - 1) : a + 1]
        out.append(round(sum(v for _, v in near) / len(near), 2))
    return out


def style_factor(
    strokes: Sequence[HandleStroke], seat: Mapping[float, Sequence[float]]
) -> tuple[float, int] | None:
    """(Rowing Style Factor in %, strokes) over a row: the median. seat: by a stroke's catch, how far the
    seat has gone from the front at the same moments as the stroke's way. A single stroke scatters by some
    10 points, so only the row's figure says something."""
    lengths = [s.length_cm for s in strokes if s.length_cm > 0]
    if not lengths:
        return None
    early = EARLY * statistics.median(lengths)
    got = []
    for s in strokes:
        gone = seat.get(s.catch)
        k = next((i for i, w in enumerate(s.way) if w >= early), None)
        if not k or gone is None or len(gone) <= k:
            continue
        part = (early - s.way[k - 1]) / (s.way[k] - s.way[k - 1])
        got.append((gone[k - 1] + (gone[k] - gone[k - 1]) * part) / early * 100)
    return (statistics.median(got), len(got)) if got else None


class HandleStrokes:
    """add() takes the samples in order and gives a stroke when one is complete."""

    def __init__(self) -> None:
        self.curve: list[float] = []  # the last stroke's speed (m/s), catch to catch: CURVE_N points
        self._start()

    def _start(self) -> None:
        self._last: tuple[float, tuple[float, float, float]] | None = None
        self._next_t: float | None = None
        self._raw: deque[tuple[float, float, float]] = deque(maxlen=SMOOTH_N)
        self._kept: deque[tuple[float, float, float, float]] = deque(maxlen=int(PERIOD_MAX_S * 1.5 / STEP_S))
        self._still: tuple[float, tuple[float, float, float]] | None = None  # at rest since, and how
        self._cov = [0.0] * 6
        self._mean = [0.0] * 3
        self._n = 0
        self._axis = (1.0, 0.0, 0.0)
        self._way = 1.0  # +1: the drive goes along the axis, -1: against it
        self._votes = 0
        self._speed = 0.0
        self._top: tuple[float, float] | None = None  # the drive under way: its fastest so far, when
        self._armed = True
        self._found = 0  # strokes timed
        self._usual: deque[float] = deque(maxlen=5)
        self._drive_t = math.inf  # when the last drive was, or the start
        self._before: float | None = None  # the drive before: its fastest moment
        self._catch: float | None = None  # its catch, once known
        self._begun: list[tuple[float, float]] = []  # ... and its (time, speed) from there on

    def add(self, t: float, ax: float, ay: float, az: float) -> list[HandleStroke]:
        now = (ax, ay, az)
        if self._last is None or not 0 < t - self._last[0] <= GAP_S:
            if self._last is not None and t <= self._last[0]:
                return []
            self._start()
            self._last, self._next_t = (t, now), t
            return []
        t0, before = self._last
        out = []
        assert self._next_t is not None
        while self._next_t <= t:  # even steps: a browser's samples come as they like
            k = (self._next_t - t0) / (t - t0)
            x, y, z = (before[i] + (now[i] - before[i]) * k for i in range(3))
            stroke = self._step(self._next_t, (x, y, z))
            if stroke is not None:
                out.append(stroke)
            self._next_t += STEP_S
        self._last = (t, now)
        return out

    # ------------------------------------------------------------------ one step

    def _step(self, t: float, a: tuple[float, float, float]) -> HandleStroke | None:
        self._raw.append(a)
        n = len(self._raw)
        self._rest(t, a)
        x, y, z = (sum(r[i] for r in self._raw) / n for i in range(3))
        t -= (n - 1) / 2 * STEP_S
        self._kept.append((t, x, y, z))
        self._learn(x, y, z)
        if self._n * STEP_S < AXIS_FROM_S:
            return None
        along = self._along(x, y, z)
        self._speed += along * STEP_S - self._speed * STEP_S / LEAK_S
        return self._drive(t, self._way * self._speed)

    def _rest(self, t: float, a: tuple[float, float, float]) -> None:
        """Hard swings before the row (the phone strapped on, the handle taken) are forgotten once it lies
        still: in replays of real rows with such swings put before them, they hid the strokes after them.
        Not in a pause between strokes: what they taught still holds."""
        if self._found >= FOUND_MIN:
            return
        if self._still is None or math.dist(a, self._still[1]) > STILL_MAX:
            self._still = (t, a)
        elif t - self._still[0] >= STILL_S and self._n * STEP_S > STILL_S:
            self._cov, self._mean, self._n = [0.0] * 6, [0.0] * 3, 0
            self._usual.clear()
            self._speed, self._top = 0.0, None

    def _learn(self, x: float, y: float, z: float) -> None:
        self._n += 1
        keep = max(STEP_S / AXIS_S, 1 / self._n)
        m, c = self._mean, self._cov
        for i, v in enumerate((x, y, z)):
            m[i] += (v - m[i]) * keep
        dx, dy, dz = x - m[0], y - m[1], z - m[2]
        for i, v in enumerate((dx * dx, dy * dy, dz * dz, dx * dy, dx * dz, dy * dz)):
            c[i] += (v - c[i]) * keep
        if self._n % 10:
            return
        ax, ay, az = self._axis
        for _ in range(4):  # towards the direction with the most in it; it turns slowly
            nx = c[0] * ax + c[3] * ay + c[4] * az
            ny = c[3] * ax + c[1] * ay + c[5] * az
            nz = c[4] * ax + c[5] * ay + c[2] * az
            size = math.sqrt(nx * nx + ny * ny + nz * nz)
            if size < 1e-9:
                self._axis = (0.6, 0.6, 0.53)
                return
            ax, ay, az = nx / size, ny / size, nz / size
        self._axis = (ax, ay, az)

    def _along(self, x: float, y: float, z: float) -> float:
        m, a = self._mean, self._axis
        return (x - m[0]) * a[0] + (y - m[1]) * a[1] + (z - m[2]) * a[2]

    def _drive(self, t: float, speed: float) -> HandleStroke | None:
        """Follows the rough speed; at a drive's fastest moment the stroke before is worked out."""
        self._drive_t = min(self._drive_t, t)
        if t - self._drive_t > PERIOD_MAX_S:  # nothing went as fast as "usual": it was no rowing
            self._usual.clear()
            self._drive_t = t
        aim = max(FAST_MIN, AIM_AT * statistics.median(self._usual)) if self._usual else FAST_MIN
        if not self._armed:
            self._armed = speed < 0
            return None
        if self._top is None:
            if speed >= aim:
                self._top = (speed, t)
            return None
        if speed > self._top[0]:
            self._top = (speed, t)
            return None
        if speed > FALL * self._top[0]:
            return None
        top, at = self._top
        self._top, self._armed = None, False
        self._usual.append(top)
        self._drive_t = at
        before, self._before = self._before, at
        if before is None or not PERIOD_MIN_S <= at - before <= PERIOD_MAX_S:
            self._catch = None
            return None
        return self._stroke(before, at)

    def _travel(self, catch: float, finish: float) -> tuple[tuple[float, ...], float]:
        """The handle's way through a drive: it stands still at both ends."""
        acc = [self._way * self._along(*r[1:]) for r in self._kept if catch <= r[0] <= finish]
        speeds = [v * STEP_S for v in itertools.accumulate(acc)]
        if not speeds:
            return (), 0.0
        off, n = speeds[-1], len(speeds)
        way = list(itertools.accumulate((v - off * (i + 1) / n) * STEP_S * 100 for i, v in enumerate(speeds)))
        every = round(WAY_STEP_S / STEP_S)
        return (0.0, *(round(w, 1) for w in way[every - 1 :: every][: WAY_N - 1])), way[-1]

    def _right_way(self, speeds: list[float]) -> bool:
        """The drive is the faster way: turns the axis round when the strokes say it lies the wrong way."""
        self._votes = min(6, self._votes + 1) if sum(s**3 for s in speeds) > 0 else self._votes - 1
        if self._votes > -2:
            return True
        self._way, self._votes = -self._way, 0
        self._before = self._catch = None
        self._usual.clear()
        return False

    def _stroke(self, a: float, b: float) -> HandleStroke | None:
        """From one drive's fastest moment (a) to the next's (b): its finish and the next catch."""
        part = [r for r in self._kept if a <= r[0] <= b]
        begun, self._begun = self._begun, []
        if len(part) < 20:
            self._catch = None
            return None
        acc = [self._way * self._along(*r[1:]) for r in part]
        mean = sum(acc) / len(acc)  # as fast at the end as at the start
        speeds, v = [], 0.0
        for s in acc:
            v += (s - mean) * STEP_S
            speeds.append(v)
        middle = sum(speeds) / len(speeds)  # and back where it was
        speeds = [s - middle for s in speeds]
        if not self._right_way(speeds):
            return None
        finish = next((i for i in range(1, len(speeds)) if speeds[i - 1] > 0 >= speeds[i]), None)
        catch = next((i for i in range(len(speeds) - 1, 0, -1) if speeds[i - 1] <= 0 < speeds[i]), None)
        caught, self._catch = self._catch, None
        if finish is None or catch is None or catch <= finish or max(speeds) < FAST_MIN:
            return None

        def when(i: int) -> float:
            u, w = speeds[i - 1], speeds[i]
            return part[i - 1][0] + STEP_S * u / (u - w)

        done, self._catch = when(finish), when(catch)
        went = [(r[0], v) for r, v in zip(part, speeds, strict=True)]
        self._begun = went[catch:]
        if caught is None:
            return None
        stroke = HandleStroke(caught, done, self._catch, *self._travel(caught, done))
        share = stroke.drive_s / (stroke.next_catch - stroke.catch)
        if not SHARE_LO <= share <= SHARE_HI:
            return None
        self._found += 1
        self.curve = resampled([*begun, *went], stroke.catch, stroke.next_catch)
        return stroke

# SPDX-License-Identifier: GPL-3.0-only
"""The statistics under Open Rowing Monitor's flywheel model, ported to Python.

Ported from JaapvanEkris/openrowingmonitor (GPL-3.0) `app/engine/utils/`: Series.js,
WeighedSeries.js, BinarySearchTree.js (only its weighted median), TSLinearSeries.js,
TSQuadraticSeries.js, WLSLinearSeries.js, Gaussian.js, MovingWindowRegressor.js,
CyclicErrorFilter.js and curveMetrics.js, as on its main branch (0.9.7, commit 502d077).

JavaScript's `undefined` in arithmetic is NaN here, so a value that is not known yet keeps
spreading the way it does in Open Rowing Monitor; `jmax`/`jmin` keep NaN like Math.max and
Math.min do. Where ORM keeps the Theil-Sen slopes in a binary search tree, this keeps them in
a list and works the weighted median out when it is asked for: the same rules, with less work
in Python per impulse.

The results are ORM's to about 1e-5 or better (tests/test_flywheel.py), not to the last bit:
V8's Math.exp and Math.pow round differently from C's in the last bit, and the cyclic error
filter carries such differences on into which slope a median lands on.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import accumulate

NAN = math.nan


def jmax(*values: float) -> float:
    """Math.max: NaN if any value is NaN."""
    if any(math.isnan(v) for v in values):
        return NAN
    return max(values)


def jmin(*values: float) -> float:
    if any(math.isnan(v) for v in values):
        return NAN
    return min(values)


def jpow(base: float, exponent: float) -> float:
    """Math.pow: NaN (not a complex number or an error) for a negative base and a broken exponent."""
    try:
        return math.pow(base, exponent)
    except ValueError:
        return NAN
    except OverflowError:
        return math.inf


def jdiv(a: float, b: float) -> float:
    """a / b as JavaScript does it: Infinity or NaN instead of an error."""
    if b == 0:
        if a == 0 or math.isnan(a):
            return NAN
        return math.copysign(math.inf, a) * (math.copysign(1.0, b))
    return a / b


def _sq(value: float) -> float:
    return value * value


def _bad(value: float | None) -> bool:
    return value is None or value != value


class Series:
    """A list of the last `max_length` values (0: no limit)."""

    def __init__(self, max_length: int = 0) -> None:
        self.max_length = max_length
        self.values: list[float] = []

    def push(self, value: float) -> None:
        if value != value:  # NaN
            return
        values = self.values
        if self.max_length > 0 and len(values) >= self.max_length:
            del values[0]
        values.append(value)

    def length(self) -> int:
        return len(self.values)

    def at_begin(self) -> float:
        return self.values[0] if self.values else 0.0

    def at_end(self) -> float:
        return self.values[-1] if self.values else 0.0

    def get(self, position: int) -> float:
        if 0 <= position < len(self.values):
            return self.values[position]
        return NAN

    def sum(self) -> float:
        return sum(self.values) if self.values else 0.0

    def average(self) -> float:
        return self.sum() / len(self.values) if self.values else 0.0

    def reset(self) -> None:
        self.values = []


class WeighedSeries:
    def __init__(self, max_length: int = 0, default: float = NAN) -> None:
        self.data = Series(max_length)
        self.weights = Series(max_length)
        self.weighted = Series(max_length)
        self.default = default

    def push(self, value: float, weight: float) -> None:
        if value != value or weight != weight:
            return
        self.data.push(value)
        self.weights.push(weight)
        self.weighted.push(value * weight)

    def length(self) -> int:
        return self.data.length()

    def weighed_average(self) -> float:
        if self.data.length() > 0 and self.weights.sum() != 0:
            return self.weighted.sum() / self.weights.sum()
        return self.default

    def reliable(self) -> bool:
        return self.data.length() > 0

    def reset(self) -> None:
        self.data.reset()
        self.weights.reset()
        self.weighted.reset()


class MedianBag:
    """Labelled values with weights and their weighted median (ORM's LabelledBinarySearchTree)."""

    def __init__(self) -> None:
        self.items: list[tuple[float, float, float]] = []  # (label, value, weight)
        self._median: float | None = None

    def push(self, label: float, value: float, weight: float = 1.0) -> None:
        if _bad(value):
            return
        self.items.append((label, value, weight))
        self._median = None

    def remove(self, label: float) -> None:
        self.items = [item for item in self.items if item[0] != label]
        self._median = None

    def weighted_median(self) -> float:
        if self._median is None:
            self._median = _weighted_median(self.items)
        return self._median

    def reset(self) -> None:
        self.items = []
        self._median = None


def _weighted_median(items: list[tuple[float, float, float]]) -> float:
    """The value where half the weight lies below; the mean of two values when half falls exactly
    between them (as ORM's tree finds an undershooting and an overshooting node)."""
    if not items:
        return NAN
    ordered = sorted(items, key=_by_value)
    weights = [item[2] for item in ordered]
    cumulative = list(accumulate(weights))
    total = cumulative[-1]
    if total == 0:
        return NAN
    half = total / 2
    if min(weights) >= 0:
        k = bisect_left(cumulative, half)  # the first that reaches half
        if k >= len(ordered):
            return ordered[-1][1]
        value = ordered[k][1]
        if cumulative[k] == half:
            j = bisect_right(cumulative, half)  # the first past half
            if j < len(ordered) and ordered[j][1] != value:
                return (value + ordered[j][1]) / 2
        return value
    # negative weights (a fit below zero): walk it as the tree does
    for k, reached in enumerate(cumulative):
        if half <= reached:
            value = ordered[k][1]
            if half == reached:
                for j in range(k + 1, len(ordered)):
                    if cumulative[j] > half:
                        return (value + ordered[j][1]) / 2 if ordered[j][1] != value else value
            return value
    return ordered[-1][1]


def _by_value(item: tuple[float, float, float]) -> float:
    return item[1]


def _fit(sse: float, sst: float) -> float:
    if sse == 0:
        return 1.0
    if sse > sst:
        return 0.01
    if sst != 0:
        return 1 - sse / sst
    return 0.01


class TSLinearSeries:
    """Theil-Sen linear regression: the weighted median of the slopes between all pairs."""

    def __init__(self, max_length: int = 0) -> None:
        self.max_length = max_length
        self.X = Series(max_length)
        self.Y = Series(max_length)
        self.weight = Series(max_length)
        self.WY = Series(max_length)
        self.A = MedianBag()
        self._a: float | None = 0.0
        self._b: float | None = 0.0
        self._sst: float | None = 0.0
        self._fit: float | None = 0.0

    def push(self, x: float, y: float, w: float = 1.0) -> None:
        if _bad(x) or _bad(y):
            return
        if self.max_length > 0 and self.X.length() >= self.max_length:
            self.A.remove(self.X.get(0))
        self.X.push(x)
        self.Y.push(y)
        self.weight.push(w)
        self.WY.push(w * y)
        n = self.X.length()
        xs, ys, ws = self.X.values, self.Y.values, self.weight.values
        last = n - 1
        for i in range(last):
            slope = (ys[last] - ys[i]) / (xs[last] - xs[i]) if xs[i] != xs[last] else 0.0
            self.A.push(xs[i], slope, ws[i] * w)
        self._a = None if n > 1 else 0.0
        self._b = None
        self._sst = None
        self._fit = None

    def slope(self) -> float:
        if self._a is None:
            self._a = self.A.weighted_median()
        return self._a

    def length(self) -> int:
        return self.X.length()

    def _intercept(self) -> float:
        if self._b is None:
            if self.X.length() > 1:
                a = self.slope()
                bag = MedianBag()
                for i, (x, y, w) in enumerate(
                    zip(self.X.values, self.Y.values, self.weight.values, strict=True)
                ):
                    bag.push(i, y - a * x, w)
                self._b = bag.weighted_median()
            else:
                self._b = 0.0
        return self._b

    def intercept(self) -> float:
        return self._intercept()

    def goodness_of_fit(self) -> float:
        self._intercept()
        if self._fit is None:
            n = self.X.length()
            if n >= 2:
                mean_y = jdiv(self.WY.sum(), self.weight.sum())
                sse = 0.0
                sst = 0.0
                for x, y, w in zip(self.X.values, self.Y.values, self.weight.values, strict=True):
                    sse += w * _sq(y - self.project_x(x))
                    sst += w * _sq(y - mean_y)
                self._sst = sst
                self._fit = _fit(sse, sst)
            else:
                self._fit = 0.0
        return self._fit

    def local_goodness_of_fit(self, position: int) -> float:
        if self._sst is None:
            self.goodness_of_fit()
        n = self.X.length()
        if n >= 2 and position < n:
            sst = self._sst if self._sst is not None else NAN
            error = self.weight.get(position) * _sq(
                self.Y.get(position) - self.project_x(self.X.get(position))
            )
            if error == 0:
                return 1.0
            if error > sst:
                return 0.01
            if sst != 0:
                return min(max(1 - (error * n) / sst, 0.0), 1.0)
            return 0.01
        return 0.0

    def project_x(self, x: float) -> float:
        if self.X.length() >= 2:
            return self.slope() * x + self._intercept()
        return 0.0

    def reset(self) -> None:
        if self.X.length() > 0:
            self.X.reset()
            self.Y.reset()
            self.weight.reset()
            self.WY.reset()
            self.A.reset()
            self._a = 0.0
            self._b = 0.0
            self._fit = 0.0


class TSQuadraticSeries:
    """Theil-Sen quadratic regression: the weighted median of the quadratic term over all triples,
    then a Theil-Sen line through what is left."""

    def __init__(self, max_length: int = 0) -> None:
        self.max_length = max_length
        self.X = Series(max_length)
        self.Y = Series(max_length)
        self.weight = Series(max_length)
        self.WY = Series(max_length)
        self.A = MedianBag()
        self.residu = TSLinearSeries(max_length)
        self._a = 0.0
        self._b: float | None = 0.0
        self._c: float | None = 0.0
        self._sst: float | None = 0.0
        self._fit: float | None = 0.0

    def push(self, x: float, y: float, w: float = 1.0) -> None:
        if _bad(x) or _bad(y):
            return
        if self.max_length > 0 and self.X.length() >= self.max_length:
            self.A.remove(self.X.get(0))
        self.X.push(x)
        self.Y.push(y)
        self.weight.push(w)
        self.WY.push(w * y)
        self._a = 0.0
        self._b = 0.0
        self._c = 0.0
        self._sst = 0.0
        self._fit = 0.0
        n = self.X.length()
        if n >= 3:
            xs, ys, ws = self.X.values, self.Y.values, self.weight.values
            k = n - 1
            x3, y3 = xs[k], ys[k]
            for i in range(n - 2):
                x1, y1, w1 = xs[i], ys[i], ws[i]
                for j in range(i + 1, n - 1):
                    x2, y2 = xs[j], ys[j]
                    if x1 != x2 and x1 != x3 and x2 != x3:
                        a = (x1 * (y3 - y2) + y1 * (x2 - x3) + (x3 * y2 - x2 * y3)) / (
                            (x1 - x2) * (x1 - x3) * (x2 - x3)
                        )
                    else:
                        a = 0.0
                    self.A.push(x1, a, w1 * ws[j] * w)
            self._a = self.A.weighted_median()
            self.residu.reset()
            self._b = None
            self._c = None
            self._sst = None
            self._fit = None

    def _fill_residu(self) -> None:
        if self.residu.length() == 0:
            for x, y, w in zip(self.X.values, self.Y.values, self.weight.values, strict=True):
                self.residu.push(x, y - self._a * (x * x), w)

    def coefficient_a(self) -> float:
        return self._a

    def coefficient_b(self) -> float:
        if self._b is None:
            if self.X.length() >= 3:
                self._fill_residu()
                self._b = self.residu.slope()
            else:
                self._b = 0.0
        return self._b

    def coefficient_c(self) -> float:
        self.coefficient_b()
        if self._c is None:
            if self.X.length() >= 3:
                self._fill_residu()
                self._c = self.residu.intercept()
            else:
                self._c = 0.0
        return self._c

    def length(self) -> int:
        return self.X.length()

    def reliable(self) -> bool:
        return self.X.length() >= 3

    def project_x(self, x: float) -> float:
        if self.X.length() >= 3:
            return self._a * x * x + self.coefficient_b() * x + self.coefficient_c()
        return 0.0

    def goodness_of_fit(self) -> float:
        if self._fit is None:
            self.coefficient_c()
            if self.X.length() >= 3:
                mean_y = jdiv(self.WY.sum(), self.weight.sum())
                sse = 0.0
                sst = 0.0
                for x, y, w in zip(self.X.values, self.Y.values, self.weight.values, strict=True):
                    sse += w * _sq(y - self.project_x(x))
                    sst += w * _sq(y - mean_y)
                self._sst = sst
                self._fit = _fit(sse, sst)
            else:
                self._fit = 0.0
        return self._fit

    def local_goodness_of_fit(self, position: int) -> float:
        if self._sst is None:
            self.goodness_of_fit()
        n = self.X.length()
        if n >= 3 and position < n:
            sst = self._sst if self._sst is not None else NAN
            error = _sq(self.Y.get(position) - self.project_x(self.X.get(position)))
            if error == 0:
                return 1.0
            if error > sst:
                return 0.01
            if sst != 0:
                return min(max(1 - (error * n) / sst, 0.0), 1.0)
            return 0.01
        return 0.0

    def reset(self) -> None:
        if self.X.length() > 0:
            self.X.reset()
            self.Y.reset()
            self.weight.reset()
            self.WY.reset()
            self.A.reset()
            self.residu.reset()
            self._a = 0.0
            self._b = 0.0
            self._c = 0.0
            self._fit = 0.0


class WLSLinearSeries:
    """Weighted least squares line."""

    def __init__(self, max_length: int = 0) -> None:
        self.X = Series(max_length)
        self.weight = Series(max_length)
        self.WX = Series(max_length)
        self.WY = Series(max_length)
        self.WXX = Series(max_length)
        self.WYY = Series(max_length)
        self.WXY = Series(max_length)
        self._slope = 0.0
        self._intercept = 0.0
        self._fit = 0.0

    def push(self, x: float, y: float, w: float = 1.0) -> None:
        if _bad(x) or _bad(y):
            return
        weight = 1.0 if (_bad(w) or w <= 0) else w
        self.X.push(x)
        self.weight.push(weight)
        self.WX.push(weight * x)
        self.WY.push(weight * y)
        self.WXX.push(weight * x * x)
        self.WYY.push(weight * y * y)
        self.WXY.push(weight * x * y)
        sw, swx, swy = self.weight.sum(), self.WX.sum(), self.WY.sum()
        swxx, swyy, swxy = self.WXX.sum(), self.WYY.sum(), self.WXY.sum()
        denominator = sw * swxx - swx * swx
        if self.X.length() >= 2 and denominator != 0:
            self._slope = (sw * swxy - swx * swy) / denominator
            self._intercept = (swy - self._slope * swx) / sw
            mean_y = swy / sw
            b, a = self._intercept, self._slope
            sse = swyy - 2 * b * swy - 2 * a * swxy + b * b * sw + 2 * a * b * swx + a * a * swxx
            sst = swyy - mean_y * mean_y * sw
            self._fit = 1 - sse / sst if sst != 0 else 0.0
        else:
            self._slope = 0.0
            self._intercept = 0.0
            self._fit = 0.0

    def slope(self) -> float:
        return self._slope

    def intercept(self) -> float:
        return self._intercept

    def goodness_of_fit(self) -> float:
        return self._fit if self.X.length() >= 2 else 0.0

    def reset(self) -> None:
        for series in (self.X, self.weight, self.WX, self.WY, self.WXX, self.WYY, self.WXY):
            series.reset()
        self._slope = 0.0
        self._intercept = 0.0
        self._fit = 0.0


def gaussian_weight(begin: float, end: float, position: float) -> float:
    if begin <= position <= end:
        half = (end - begin) / 2
        distance = abs((half + begin - position) / half) if half else NAN
        return math.exp(-0.5 * _sq(distance))
    return 0.0


class MovingRegressor:
    """The flywheel's position against time: a quadratic fit over each window it is part of,
    weighted by fit and by a Gaussian over the window, averaged per point."""

    def __init__(self, flank_length: int) -> None:
        self.flank_length = flank_length
        self.fit = TSQuadraticSeries(flank_length)
        self.a: list[WeighedSeries] = []
        self.b: list[WeighedSeries] = []
        self.c: list[WeighedSeries] = []

    def push(self, x: float, y: float, w: float = 1.0) -> None:
        fit = self.fit
        fit.push(x, y, w)
        if len(self.a) >= self.flank_length:
            del self.a[0], self.b[0], self.c[0]
        self.a.append(WeighedSeries(self.flank_length, 0.0))
        self.b.append(WeighedSeries(self.flank_length, 0.0))
        self.c.append(WeighedSeries(self.flank_length, 0.0))
        if not fit.reliable():
            return
        begin, end = fit.X.at_begin(), fit.X.at_end()
        a, b, c = fit.coefficient_a(), fit.coefficient_b(), fit.coefficient_c()
        overall = fit.goodness_of_fit()
        for i in range(len(self.a)):
            weight = overall * fit.local_goodness_of_fit(i) * gaussian_weight(begin, end, fit.X.get(i))
            self.a[i].push(a, weight)
            self.b[i].push(b, weight)
            self.c[i].push(c, weight)

    def _full(self, position: int) -> bool:
        return len(self.a) == self.flank_length and position < len(self.a)

    def first_derivative(self, position: int = 0) -> float:
        if self._full(position):
            return (
                self.a[position].weighed_average() * 2 * self.fit.X.get(position)
                + self.b[position].weighed_average()
            )
        return NAN

    def second_derivative(self, position: int = 0) -> float:
        if self._full(position):
            return self.a[position].weighed_average() * 2
        return NAN

    def reset(self) -> None:
        self.fit.reset()
        self.a, self.b, self.c = [], [], []


class CurveMetrics:
    """A curve over the drive (force, velocity or power on the handle)."""

    def __init__(self) -> None:
        self.points: list[float] = []
        self.max = 0.0
        self.peak_position = 0
        self.total_value_time = 0.0
        self.total_time = 0.0

    def push(self, delta_time: float, value: float) -> None:
        if value > 0:
            self.points.append(value)
            if value >= self.max:
                self.peak_position = len(self.points)
                self.max = max(self.max, value)
            self.total_value_time += delta_time * value
            self.total_time += delta_time
        else:
            self.points.append(0.0)

    def peak(self) -> float:
        return self.max if self.max > 0 else 0.0

    def average(self) -> float:
        if self.total_time > 0 and self.total_value_time > 0:
            return self.total_value_time / self.total_time
        return 0.0

    def curve(self) -> list[float]:
        return list(self.points)

    def reset(self) -> None:
        self.points = []
        self.max = 0.0
        self.peak_position = 0
        self.total_value_time = 0.0
        self.total_time = 0.0


@dataclass
class Filtered:
    clean: float
    goodness_of_fit: float
    raw: float = NAN


class CyclicErrorFilter:
    """Corrects the error of each magnet's position (magnets that are not evenly spaced), learnt
    from recoveries, where the flywheel slows down along a known curve."""

    def __init__(self, settings: Mapping[str, float], delta_time: TSLinearSeries) -> None:
        magnets = int(settings["numOfImpulsesPerRevolution"])
        self.enabled = bool(
            settings["autoAdjustDragFactor"]
            and magnets > 1
            and settings["systematicErrorNumberOfDatapoints"] > 0
            and settings["systematicErrorAgressiveness"] > 0
        )
        self.magnets = magnets
        self.flank_length = int(settings["flankLength"])
        self.agressiveness = min(max(settings["systematicErrorAgressiveness"], 0), 1.5)
        self.inv_agressiveness = min(max(1 - self.agressiveness, 0), 1)
        self.samples = max(round(settings["systematicErrorNumberOfDatapoints"] / magnets), 5)
        self.minimum_dt = settings["minimumTimeBetweenImpulses"]
        self.maximum_dt = settings["maximumTimeBetweenImpulses"]
        self.raw = Series(self.flank_length)
        self.clean = Series(self.flank_length)
        self.fit = Series(self.flank_length)
        self.regressor = delta_time
        self.border = self.minimum_dt if self.minimum_dt > 0 else 0.0001
        self.recorded_relative: list[float] = []
        self.recorded_absolute: list[float] = []
        self.recorded_raw: list[float] = []
        self.filters: list[WLSLinearSeries] = []
        self.slope: list[float] = []
        self.intercept: list[float] = []
        self.start_position: float | None = None
        self.lower: int | None = None
        self.upper: int | None = None
        self.slope_sum = float(magnets)
        self.intercept_sum = 0.0
        self.slope_correction = 1.0
        self.intercept_correction = 0.0
        self.reset_filter_configuration()

    def apply(self, raw_value: float, position: int) -> Filtered:
        if self.start_position is None:
            self.start_position = position + self.flank_length
        magnet = position % self.magnets
        self.raw.push(raw_value)
        if self.enabled:
            clean = raw_value * self.slope[magnet] * self.slope_correction + (
                self.intercept[magnet] - self.intercept_correction
            )
            self.clean.push(clean)
            self.fit.push(
                self.filters[magnet].goodness_of_fit() * self._domain_fit(raw_value) * self._domain_fit(clean)
            )
        else:
            self.clean.push(raw_value)
            self.fit.push(self._domain_fit(raw_value) * self._domain_fit(raw_value))
        return Filtered(self.clean.at_end(), self.fit.at_end())

    def _domain_fit(self, value: float) -> float:
        if value < self.minimum_dt:
            return min(max(1 - (self.minimum_dt - value) / self.border, 0.001), 1)
        if value > self.maximum_dt:
            return min(max(1 - (value - self.maximum_dt) / self.border, 0.001), 1)
        return 1.0

    def at_begin(self) -> Filtered:
        if self.clean.length() >= self.flank_length:
            return Filtered(self.clean.at_begin(), self.fit.at_begin(), self.raw.at_begin())
        return Filtered(NAN, 0.0, NAN)

    def record(self, relative: float, absolute: float, raw_value: float) -> None:
        if self.enabled and self.minimum_dt <= raw_value <= self.maximum_dt:
            self.recorded_relative.append(relative)
            self.recorded_absolute.append(absolute)
            self.recorded_raw.append(raw_value)

    def process_next(self) -> None:
        if not self.enabled or len(self.recorded_raw) < 1:
            return
        if self.lower is None or self.upper is None:
            self.lower = math.ceil(len(self.recorded_relative) * 0.1)
            self.upper = math.floor(len(self.recorded_relative) * 0.9)
        start = self.start_position if self.start_position is not None else NAN
        if self.lower < self.upper and self.recorded_relative[self.lower] > start:
            self._learn(self.lower)
        self.lower += 1
        if self.lower < self.upper and self.recorded_relative[self.upper] > start:
            self._learn(self.upper)
        self.upper -= 1

    def _learn(self, cursor: int) -> None:
        perfect = self.regressor.project_x(self.recorded_absolute[cursor])
        corrected = self.inv_agressiveness * self.recorded_raw[cursor] + self.agressiveness * perfect
        fit = self.regressor.goodness_of_fit() * self.regressor.local_goodness_of_fit(cursor)
        self._update(
            int(self.recorded_relative[cursor]) % self.magnets, self.recorded_raw[cursor], corrected, fit
        )

    def _update(self, magnet: int, raw_value: float, corrected: float, fit: float) -> None:
        self.slope_sum -= self.slope[magnet]
        self.intercept_sum -= self.intercept[magnet]
        self.filters[magnet].push(raw_value, corrected, fit)
        self.slope[magnet] = self.filters[magnet].slope()
        self.slope_sum += self.slope[magnet]
        if self.slope_sum != 0:
            self.slope_correction = self.magnets / self.slope_sum
        self.intercept[magnet] = self.filters[magnet].intercept()
        self.intercept_sum += self.intercept[magnet]
        self.intercept_correction = self.intercept_sum / self.magnets

    def force_flush(self) -> None:
        self.clear_buffer()

    def clear_buffer(self) -> None:
        if self.enabled and self.recorded_raw:
            self.recorded_relative = []
            self.recorded_absolute = []
            self.recorded_raw = []
            self.lower = None
            self.upper = None

    def reset_filter_configuration(self) -> None:
        increment = (self.maximum_dt - self.minimum_dt) / self.samples
        self.lower = None
        self.clear_buffer()
        for i in range(self.magnets):
            if i < len(self.filters):
                self.filters[i].reset()
            else:
                self.filters.append(WLSLinearSeries(self.samples))
            for j in range(self.samples + 1):
                point = self.maximum_dt - j * increment
                self.filters[i].push(point, point, 0.5)
            if i < len(self.slope):
                self.slope[i] = 1.0
                self.intercept[i] = 0.0
            else:
                self.slope.append(1.0)
                self.intercept.append(0.0)
        self.slope_sum = float(self.magnets)
        self.intercept_sum = 0.0
        self.slope_correction = 1.0
        self.intercept_correction = 0.0
        self.start_position = None

    def reset(self) -> None:
        self.slope_sum = float(self.magnets)
        self.intercept_sum = 0.0
        self.reset_filter_configuration()
        self.raw.reset()
        self.clean.reset()
        self.fit.reset()

# SPDX-License-Identifier: GPL-3.0-only
"""A long row's first minutes against its last, at the same power.

A fade over a long steady row shows nowhere else: each effort is judged against the rowing just
before it, which faded too. So strokes of about the same power are taken from minutes 3 to 18 and
from the last 15 minutes, and what the rower did for that power is compared: the peak force, the
stroke rate, the work of a stroke, the stall and the heart rate.

The limits below are SmartRowBridge's, set on a few rowers' sessions: a guide, no norm.

Ported from SmartRowBridge's coach.py (early_late, GPL-3.0, commit acb6527).
"""

from __future__ import annotations

import itertools
import statistics
from typing import Any

from .coach import CUT_OFF_PCT, GAP_S, _pct, back_share, cut_off, stall_at

MIN_ROWING_S = 1680.0  # rows this long or longer (28 min: a 30-minute class counts), pauses left out
EARLY_S = (180.0, 1080.0)  # minutes 3 to 18: after the first strokes settle
LATE_S = 900.0  # the last 15 minutes
COVER = 0.75  # at least this much of a window is rowing, not a pause
MATCH = 0.15  # strokes this close to the row's Easy power are compared
MIN_STROKES = 60  # of them in each window
SAME_POWER_PCT = 5.0  # the two windows' average power: further apart, no verdict
FADE_PEAK_PCT, FADE_RATE_SPM = -8.0, 1.0  # faded: the peak force down and the rate up this much
FADE_STALL_POINTS = 25.0  # or this many more strokes in a hundred with a stall

Row = tuple[Any, ...]  # a stroke-log row (coach.IntervalCoach.stroke_log)
T, POWER, SPM, HR, LENGTH, FORCE = 0, 2, 3, 4, 5, 6


def _rowing_s(rows: list[Row]) -> float:
    gaps: list[float] = [b[T] - a[T] for a, b in itertools.pairwise(rows)]
    return sum(d for d in gaps if 0 < d < GAP_S)


def compare(log: list[Row], easy_power: float | None = None) -> dict[str, Any] | None:
    """{"early", "late", "change", "same_power", "faded", "verdict"} for a long row; None for a
    shorter one, with too few strokes of about the same power, or an end that is mostly a pause.
    verdict: "faded", "held", or None when the two ends weren't at the same power."""
    rows = [r for r in log if r[POWER] and r[SPM] and r[FORCE] and max(r[FORCE]) > 0]
    if len(rows) < 2 * MIN_STROKES or _rowing_s(rows) < MIN_ROWING_S:
        return None
    # Near the Easy power, not the median: with intervals that falls between the two, where few strokes are
    power = easy_power or statistics.median(r[POWER] for r in rows)
    first, last = rows[0][T], rows[-1][T]

    def window(a: float, b: float) -> list[Row]:
        inside = [r for r in rows if a <= r[T] <= b]
        if _rowing_s(inside) < COVER * (b - a):
            return []
        return [r for r in inside if abs(r[POWER] - power) <= MATCH * power]

    late_from = max(last - LATE_S, first + EARLY_S[1])
    early, late = window(first + EARLY_S[0], first + EARLY_S[1]), window(late_from, last)
    if min(len(early), len(late)) < MIN_STROKES:
        return None
    e, s = _figures(early), _figures(late)

    def pct(key: str) -> float | None:
        return round((s[key] / e[key] - 1) * 100, 1) if e[key] and s[key] else None

    change = {
        "power_pct": pct("power_w"),
        "peak_pct": pct("peak_n"),
        "spm": round(s["spm"] - e["spm"], 1),
        "work_pct": pct("work_j"),
        "stall_points": s["stall_pct"] - e["stall_pct"],
        "hr_per_watt_pct": pct("beats_per_w"),
        "finish_pct": pct("finish"),
        "length_cm": round(s["length_cm"] - e["length_cm"], 1) if e["length_cm"] and s["length_cm"] else None,
    }
    same = abs(change["power_pct"] or 0) <= SAME_POWER_PCT
    faded = []
    if same and (change["peak_pct"] or 0) <= FADE_PEAK_PCT and change["spm"] >= FADE_RATE_SPM:
        faded.append("lighter, quicker strokes")
    if same and change["stall_points"] >= FADE_STALL_POINTS:
        faded.append("more stall")
    return {
        "early": e,
        "late": s,
        "change": change,
        "same_power": same,
        "early_s": list(EARLY_S),
        "late_s": round(last - late_from),
        "faded": faded,
        "verdict": None if not same else "faded" if faded else "held",
    }


def _figures(rows: list[Row]) -> dict[str, Any]:
    hr = [(r[HR], r[POWER]) for r in rows if r[HR]]
    lengths = [r[LENGTH] for r in rows if r[LENGTH]]
    half = len(rows) / 2
    cut = sum(cut_off(r[FORCE]) for r in rows) * 100 / len(rows) >= CUT_OFF_PCT
    return {
        "strokes": len(rows),
        "power_w": round(statistics.fmean(r[POWER] for r in rows), 1),
        "spm": round(statistics.fmean(r[SPM] for r in rows), 1),
        "peak_n": round(statistics.fmean(max(r[FORCE]) for r in rows)),
        "work_j": round(statistics.fmean(r[POWER] * 60 / r[SPM] for r in rows)),
        "stall_pct": round(sum(stall_at(r[FORCE]) is not None for r in rows) * 100 / len(rows)),
        "heart_rate": round(statistics.fmean(h for h, _ in hr)) if len(hr) >= half else None,
        "beats_per_w": round(sum(h for h, _ in hr) / sum(p for _, p in hr), 4) if len(hr) >= half else None,
        "finish": None if cut else round(statistics.median(back_share(r[FORCE]) for r in rows), 4),
        "length_cm": round(statistics.median(lengths), 1) if len(lengths) >= half else None,
    }


def findings(found: dict[str, Any] | None, efforts: int = 0, newtons: bool = True) -> list[str]:
    """One sentence on it; nothing when the two ends can't be compared. The heart rate has its own
    (coach.heart_rate_findings). newtons: the rower's force has a unit (not Capabilities.force_relative)."""
    if not found or not found["verdict"]:
        return []
    e, s, c = found["early"], found["late"], found["change"]
    parts = [f"peak force {_pct(round(c['peak_pct'] or 0))}"]
    if newtons:
        parts[0] += f" ({e['peak_n']} to {s['peak_n']} N)"
    parts.append(f"stroke rate {e['spm']:.1f} to {s['spm']:.1f}")
    if abs(c["stall_points"]) >= FADE_STALL_POINTS:
        parts.append(f"strokes with a stall {e['stall_pct']}% to {s['stall_pct']}%")
    line = (
        f"The last {round(found['late_s'] / 60)} minutes against minutes 3 to 18, at about the same power "
        f"({s['power_w']:.0f} and {e['power_w']:.0f} W): your stroke {found['verdict']}, {', '.join(parts)}."
    )
    if found["verdict"] == "faded" and efforts:
        line += " The intervals don't show this: each is compared with the Easy rowing just before it."
    return [line]

# SPDX-License-Identifier: GPL-3.0-only
"""Technique by the seat: five measures per stroke, each graded against a target for the stroke rate.

With the seat sensor (seat.py, phases.py) every stroke has its catch, legs flat, finish, the knees
rise before the next catch, and the legs' top speed in the drive. From those, as a share of the
whole stroke (catch to next catch):

    rhythm ........ the drive (catch to finish); lower is better: a sharp drive, a calm recovery
    legs_rhythm ... the legs pushing (catch to legs flat); lower is better: a sharp leg push
    legs_stopped .. the seat still at the back (legs flat to knees rise); higher is better: the
                    body swings while the seat waits ("swing")
    style ......... when in the drive the legs reach their top speed, as a share of the drive;
                    lower is better: legs first, the back opens late
    legs_speed .... the legs' (seat's) top speed in the drive, m/s; higher is better

The measures, their order of learning (rhythm, then swing, then style) and the targets follow the
Quiske Rowing app's Virtual Coach for a static indoor rower (Quiske Ltd, "The Quiske Guide to
measuring Rowing Technique", June 2022, and the Concept2 profile of the app's own settings). The
targets were set for a Concept2; a WaterRower or a SmartRow is a static rower too, but its targets
may differ. Quiske also grades "seat timing" (legs start against handle start); Oarlink leaves it
out: the pulley's drive flag comes on too late after the handle starts to time that.

Grades: "good" (the target met), "near" (within the margin) or "off". The three levels move the
targets: Easy 2 percentage points looser (legs speed 0.09 m/s lower), Moderate 1 (0.03 m/s),
Challenging none. Quiske suggests starting at Easy and moving up once rowing well.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from typing import Any

from . import phases

Row = Sequence[Any]  # a stroke-log row (coach.IntervalCoach.stroke_log)

LEVELS = ("easy", "moderate", "challenging")
LEVEL_PCT = {"easy": 2.0, "moderate": 1.0, "challenging": 0.0}  # percentage points looser
LEVEL_SPEED_MS = {"easy": 0.09, "moderate": 0.03, "challenging": 0.0}  # m/s lower

# Target lines in % of the stroke: gradient x stroke rate + offset (Quiske, Concept2 profile)
RHYTHM_LINE = (0.92, 12.85)  # below
LEGS_RHYTHM_LINE = (0.75, 7.5)  # below
LEGS_STOPPED_LINE = (-1.0, 60.0)  # above
STYLE_PCT = 33.1  # below, at any rate
LEGS_SPEED_MS = 1.15  # above, at any rate
MARGIN = {"rhythm": 3.0, "legs_rhythm": 3.0, "legs_stopped": 4.0, "style": 3.0, "legs_speed": 0.17}
HIGHER_IS_BETTER = {"legs_stopped", "legs_speed"}

ORDER = ("rhythm", "legs_stopped", "style", "legs_rhythm", "legs_speed")  # what to work on first
NAMES = {
    "rhythm": "Rhythm",
    "legs_rhythm": "Legs rhythm",
    "legs_stopped": "Legs stopped",
    "style": "Style",
    "legs_speed": "Legs speed",
}
FOCUS_GOOD_PCT = 70.0  # a measure is mastered when at least this share of the strokes meets its target
MIN_STROKES = 10  # fewer measured strokes: no technique reported
LIVE_STROKES = 5  # the live tiles: median of the last few strokes ...
LIVE_MIN = 3  # ... of which at least this many measured
LIVE_STALE_S = 8.0


def target(measure: str, spm: float, level: str = "easy") -> float:
    """The target for this measure at this stroke rate and level."""
    pct = LEVEL_PCT[level]
    if measure == "rhythm":
        return RHYTHM_LINE[0] * spm + RHYTHM_LINE[1] + pct
    if measure == "legs_rhythm":
        return LEGS_RHYTHM_LINE[0] * spm + LEGS_RHYTHM_LINE[1] + pct
    if measure == "legs_stopped":
        return LEGS_STOPPED_LINE[0] * spm + LEGS_STOPPED_LINE[1] - pct
    if measure == "style":
        return STYLE_PCT
    if measure == "legs_speed":
        return LEGS_SPEED_MS - LEVEL_SPEED_MS[level]
    raise ValueError(f"unknown measure {measure!r}")


def grade(measure: str, value: float, spm: float, level: str = "easy") -> str:
    """good, near or off."""
    aim, margin = target(measure, spm, level), MARGIN[measure]
    if measure in HIGHER_IS_BETTER:
        return "good" if value > aim else "near" if value > aim - margin else "off"
    return "good" if value < aim else "near" if value < aim + margin else "off"


def _get(row: Row | None, i: int) -> float | None:
    return row[i] if row is not None and len(row) > i and row[i] else None


def stroke(prev: Row | None, row: Row) -> dict[str, Any] | None:
    """The measures of the stroke in `prev`, which `row`'s catch completes; None without the seat's
    times (or across a missing stroke or a pause)."""
    off = phases.previous_finish(prev, row)
    catch0, legs0, catch1 = _get(prev, phases.I_CATCH), _get(prev, phases.I_LEGS), _get(row, phases.I_CATCH)
    if not (off and catch0 and legs0 and catch1):
        return None
    period, drive = catch1 - catch0, off - catch0
    if not (0 < drive < period) or catch1 - off > phases.MAX_RECOVERY_S:
        return None
    out = {
        "spm": 60.0 / period,
        "rhythm": 100.0 * drive / period,
        "legs_rhythm": 100.0 * (legs0 - catch0) / period,
    }
    knees = _get(row, phases.I_KNEES)
    if knees and legs0 < knees <= catch1:
        out["legs_stopped"] = 100.0 * (knees - legs0) / period
    peak_v, peak_t = _get(prev, phases.I_PEAK_V), _get(prev, phases.I_PEAK_T)
    if peak_v and peak_t and catch0 <= peak_t <= max(off, legs0):
        out["legs_speed"] = peak_v / 100.0
        out["style"] = 100.0 * (peak_t - catch0) / drive
    return out


def _strokes(pairs: Sequence[tuple[Row | None, Row]]) -> list[dict[str, Any]]:
    return [m for p, r in pairs if (m := stroke(p, r))]


def _medians(strokes: list[dict[str, Any]], level: str, with_share: bool) -> dict[str, Any]:
    spm = statistics.median(m["spm"] for m in strokes)
    out = {}
    for k in ORDER:
        got = [m for m in strokes if k in m]
        if not got:
            continue
        value = statistics.median(m[k] for m in got)
        d = {
            "value": round(value, 2 if k == "legs_speed" else 1),
            "target": round(target(k, spm, level), 2 if k == "legs_speed" else 1),
            "grade": grade(k, value, spm, level),
        }
        if with_share:
            good = sum(grade(k, m[k], m["spm"], level) == "good" for m in got)
            d["good_pct"] = round(100.0 * good / len(got))
        out[k] = d
    return {"spm": round(spm, 1), "measures": out}


def summarise(pairs: Sequence[tuple[Row | None, Row]], level: str = "easy") -> dict[str, Any] | None:
    """Medians, targets and grades over the strokes, with each measure's share of strokes on target,
    and the measure to work on next (the first in ORDER not yet mostly on target)."""
    strokes = _strokes(pairs)
    if len(strokes) < MIN_STROKES:
        return None
    out = {"strokes": len(strokes), "level": level, **_medians(strokes, level, with_share=True)}
    m = out["measures"]
    out["focus"] = next((k for k in ORDER if k in m and m[k]["good_pct"] < FOCUS_GOOD_PCT), None)
    return out


def live(log: list[Row], now: float, level: str = "easy") -> dict[str, Any] | None:
    """The live tiles: the last few measured strokes; None without the seat sensor or when not rowing."""
    if not log or now - log[-1][0] > LIVE_STALE_S:
        return None
    rows = log[-(LIVE_STROKES + 1) :]
    strokes = _strokes([(rows[i - 1], rows[i]) for i in range(1, len(rows))])
    if len(strokes) < LIVE_MIN:
        return None
    return {"level": level, **_medians(strokes, level, with_share=False)}


def line(summary: dict[str, Any] | None) -> str | None:
    """One line for the session's description: the measures against their targets."""
    if not summary:
        return None
    m = summary["measures"]
    parts = []
    for k in ORDER:
        if k in m:
            unit = " m/s" if k == "legs_speed" else "%"
            sign = ">" if k in HIGHER_IS_BETTER else "<"
            d = m[k]
            aim = f"{sign}{d['target']:g}"
            parts.append(f"{NAMES[k].lower()} {d['value']:g}{unit} ({aim}, {d['good_pct']}% of strokes)")
    text = f"Technique ({summary['level']}, {summary['spm']:g} spm): " + "; ".join(parts) + "."
    if summary.get("focus"):
        text += f" Work on: {NAMES[summary['focus']].lower()}."
    return text

# SPDX-License-Identifier: GPL-3.0-only
"""How the force curve changes over a session: a mean curve for each quarter of its strokes, and the
force at one place in the drive, stroke by stroke.

Both after Jaap van Ekris (openrowingmonitor discussion #272, 21 Dec 2026): one average curve for a
session hides how the stroke changes as you tire, and a curve scaled to its own peak hides that the
whole of it got weaker. So: newtons, not shares of a peak.

For the Sessions page the quarters are of the Easy rowing: with efforts in, a quarter mostly tells
how many of them fell in it (session of 19 Dec 2026: 127, 146, 128 and 128 W). A place in the drive is
a share of the handle's way from the catch to the finish: the samples of a curve are evenly spaced
over that way, not over time.
"""

from __future__ import annotations

import statistics
from typing import Any

from .coach import drive_end

POINTS = 24
PLACES = (20, 35, 50, 65, 80)  # % of the drive offered on the page
SAID = ((20, "early in the drive"), (50, "in the middle"), (80, "late in it"))  # in the sentence
MIN_STROKES = 40  # ten a quarter; fewer: no quarters
EASY_FROM_S = 120.0  # as rhythm.easy_pairs: after the warm-up ...
BEFORE_S, AFTER_S = 5.0, 35.0  # ... and not in an effort, just before it or recovering from it
CHANGE_PCT = 5.0  # a smaller change between the first and last quarter is not called one ...
SURE = 2.0  # ... nor one within this many standard errors of the strokes' own spread
MAX_SERIES = 240  # strokes in the series; more are averaged in groups


def at(curve: list[float], x: float) -> float:
    """The curve at x (0-1 of its length), between its samples."""
    pos = x * (len(curve) - 1)
    i = min(int(pos), len(curve) - 2)
    f = pos - i
    return float(curve[i] * (1 - f) + curve[i + 1] * f)


def quarters_of(items: list[Any]) -> list[list[Any]]:
    n = len(items)
    return [items[k * n // 4 : (k + 1) * n // 4] for k in range(4)]


def with_curve(strokes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The strokes that have a force curve, each with its drive's part of it as "drive_n"."""
    out = []
    for s in strokes:
        force = s.get("force_n") or []
        curve = force[: drive_end(force) + 1]
        if len(curve) >= 4:
            out.append({**s, "drive_n": curve})
    return out


def easy(strokes: list[dict[str, Any]], intervals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    spans = [
        (i["started_at_s"], i["started_at_s"] + i["duration_s"]) for i in intervals if "started_at_s" in i
    ]
    return [
        s
        for s in strokes
        if s["t"] >= EASY_FROM_S and not any(a - BEFORE_S <= s["t"] <= b + AFTER_S for a, b in spans)
    ]


def _mean(strokes: list[dict[str, Any]], key: str) -> float | None:
    got = [s[key] for s in strokes if s.get(key)]  # 0 or None: not measured
    return round(sum(got) / len(got), 1) if got else None


def quarters(strokes: list[dict[str, Any]], points: int = POINTS) -> list[dict[str, Any]]:
    """A mean curve per quarter of these strokes (from with_curve), catch to finish, in newton."""
    out = []
    for q in quarters_of(strokes):
        if not q:
            continue
        curve = [round(sum(at(s["drive_n"], k / (points - 1)) for s in q) / len(q), 1) for k in range(points)]
        top = max(curve)
        out.append(
            {
                "from_s": q[0]["t"],
                "to_s": q[-1]["t"],
                "strokes": len(q),
                "power_w": _mean(q, "power_w"),
                "spm": _mean(q, "spm"),
                "curve_n": curve,
                "peak_n": top,
                "peak_at_pct": round(100 * curve.index(top) / (points - 1)),
            }
        )
    return out


def changes(strokes: list[dict[str, Any]]) -> dict[int, float | None]:
    """% change of the force at each of SAID's places, first quarter to last; None when it is small
    or within the strokes' own spread."""
    first, *_, last = quarters_of(strokes)
    out: dict[int, float | None] = {}
    for place, _words in SAID:
        a, b = ([at(s["drive_n"], place / 100) for s in q] for q in (first, last))
        before, after = statistics.fmean(a), statistics.fmean(b)
        error = (statistics.variance(a) / len(a) + statistics.variance(b) / len(b)) ** 0.5
        pct = 100 * (after - before) / before if before else 0.0
        out[place] = round(pct) if abs(pct) >= CHANGE_PCT and abs(after - before) > SURE * error else None
    return out


def sentence(kind: str, qs: list[dict[str, Any]], change: dict[int, float | None]) -> str:
    first, last = qs[0], qs[-1]
    what = "In your Easy rowing" if kind == "easy" else "Over the session"
    watts = (
        f" ({first['power_w']:.0f} W, then {last['power_w']:.0f} W)"
        if first["power_w"] and last["power_w"]
        else ""
    )
    parts = [
        f"{abs(change[p]):.0f}% {'more' if change[p] > 0 else 'less'} {words}"  # type: ignore[arg-type,operator]
        for p, words in SAID
        if change[p] is not None
    ]
    if not parts:
        return f"{what} your stroke kept its force from the first quarter to the last{watts}."
    listed = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return f"{what}, the last quarter against the first{watts}: force {listed}."


def _series(strokes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The force at each of PLACES per stroke (or per few strokes, when there are many)."""
    n, groups = len(strokes), min(len(strokes), MAX_SERIES)
    out = []
    for k in range(groups):
        part = strokes[k * n // groups : (k + 1) * n // groups]
        out.append(
            {
                "t": round(sum(s["t"] for s in part) / len(part), 1),
                "n": [round(sum(at(s["drive_n"], p / 100) for s in part) / len(part)) for p in PLACES],
            }
        )
    return out


def for_page(strokes: list[dict[str, Any]], intervals: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What the Sessions page draws; None without enough strokes with a curve."""
    curved = with_curve(strokes)
    kind, chosen = "easy", easy(curved, intervals)
    if len(chosen) < MIN_STROKES and not intervals:
        kind, chosen = "all", curved  # a short row without efforts: all of it
    if len(chosen) < MIN_STROKES:
        return None
    qs = quarters(chosen)
    change = changes(chosen)
    return {
        "rowing": kind,
        "strokes": len(chosen),
        "quarters": qs,
        "places": list(PLACES),
        "series": _series(chosen),
        "text": sentence(kind, qs, change),
    }

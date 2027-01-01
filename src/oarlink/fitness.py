# SPDX-License-Identifier: GPL-3.0-only
"""How your fitness moves, from the saved rows, for Progress (30 Dec 2026, after a rower's question whether
Oarlink adapts as you get fitter): a short answer, and a proposal when your FTP or maximum heart rate seem
to have been passed.

Only a proposal, never a change by itself: a row is not a test, and a strap can misread. Each sentence is
written out whole, as a translation goes by the whole sentence.
"""

from __future__ import annotations

import statistics
import time
from typing import Any

from .coach import EASY_BOUNDS

DAY_S = 86400
FTP_DAYS, FTP_BEST_S = 42, "1200"  # the best 20 minutes of the last six weeks
FTP_SHARE = 0.95  # of the best 20 minutes: the usual rule, from cycling (Allen and Coggan)
FTP_MORE = 1.03  # less than this above the FTP in use says nothing
HR_DAYS = 90
HR_HELD_S = 20.0  # a heart rate counts once held this long: a strap's peak of a few beats doesn't
HR_GAP_S = 10.0  # no stroke for this long: not held
HR_MOST = 225  # above this it is the strap
FITTER_ROWS = 6  # with fewer rows the first and last third are a row each: chance
CHANGE = 0.03  # watts per heartbeat and best power: a smaller change is none
HR_FALL_CHANGE = 3.0  # bpm, as in the findings


def held_heart_rate(rows: list[dict[str, Any]]) -> int | None:
    """The highest heart rate held for HR_HELD_S in a session's strokes; None without one."""
    best, start = 0, 0
    beats = [(float(r["t"]), int(r.get("heart_rate") or 0)) for r in rows]
    for i, (t, bpm) in enumerate(beats):
        if not 0 < bpm <= HR_MOST:
            start = i + 1
            continue
        if i > start and t - beats[i - 1][0] > HR_GAP_S:
            start = i
        while start + 1 <= i and t - beats[start + 1][0] >= HR_HELD_S:
            start += 1
        if t - beats[start][0] >= HR_HELD_S:
            best = max(best, min(b for _, b in beats[start : i + 1]))
    return best or None


def proposals(points: list[dict[str, Any]], numbers: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """What the rower may want to change: {"key" (the setting), "value", "text", "note", "button"}; a note in
    place of the button where intervals.icu gives the number: setting it here would stop following that."""
    out = []
    recent = [p for p in points if now - p["started_at"] <= FTP_DAYS * DAY_S]
    powers = [w for p in recent if (w := ((p.get("bests") or {}).get("power_w") or {}).get(FTP_BEST_S))]
    if powers:
        best, ftp = max(powers), numbers.get("ftp_next_w") or numbers.get("ftp_w")
        value = round(best * FTP_SHARE)
        text = None
        if not ftp:
            # Without an FTP nearly any row would propose one: only 20 minutes that were hard work
            easy = [
                p["steady_power_w"] for p in recent if p.get("steady_power_w") and not p.get("steady_odd")
            ]
            if easy and best >= statistics.median(easy) * EASY_BOUNDS[2]:
                text = (
                    f"Your best 20 minutes in the last six weeks were {best:.0f} W. Your FTP may be about "
                    f"{value} W. Once set, your power zones no longer depend on that day's Easy rowing."
                )
        elif value >= ftp * FTP_MORE:
            text = (
                f"Your best 20 minutes in the last six weeks were {best:.0f} W. Your FTP may be about "
                f"{value} W now, not {ftp} W."
            )
        if text:
            out.append(_proposal("ftp_w", value, text, numbers.get("ftp_from"), f"Use {value} W"))
    highs = [h for p in points if now - p["started_at"] <= HR_DAYS * DAY_S and (h := p.get("hr_high"))]
    most = numbers.get("max_hr")
    if highs and most and max(highs) > most:
        text = (
            f"Your heart rate stayed at {max(highs)} bpm or more for 20 seconds in the last three months. "
            f"That is above your maximum of {most} bpm."
        )
        source = "intervals.icu" if numbers.get("max_hr_from") == "intervals.icu" else None
        out.append(_proposal("max_hr", max(highs), text, source, f"Use {max(highs)} bpm"))
    return out


def _proposal(key: str, value: int, text: str, source: str | None, button: str) -> dict[str, Any]:
    there = source == "intervals.icu"
    note = "It comes from intervals.icu: change it there." if there else None
    return {"key": key, "value": value, "text": text, "note": note, "button": None if there else button}


def fitter(points: list[dict[str, Any]], trend: Any) -> dict[str, Any] | None:
    """The short answer for the top of Progress: {"verdict", "lines"}; None with too few rows. `trend` is
    session_views._trend: the first against the last third of the rows."""
    lines, ways = [], []

    def enough(key: str) -> bool:
        return sum(1 for p in points if p.get(key) is not None and not p.get("brief")) >= FITTER_ROWS

    if enough("watts_per_beat") and (t := trend(points, "watts_per_beat")) and t[0]:
        change = t[1] / t[0] - 1
        ways.append(0 if abs(change) < CHANGE else 1 if change > 0 else -1)
        lines.append(f"Watts per heartbeat at steady pace: {t[0]:.2f}, now {t[1]:.2f}")
    if enough("hr_recovery") and (t := trend(points, "hr_recovery")):
        fall = t[1] - t[0]
        ways.append(0 if abs(fall) < HR_FALL_CHANGE else 1 if fall > 0 else -1)
        lines.append(f"Heart rate's fall in the minute after an effort: {t[0]:.0f} bpm, now {t[1]:.0f} bpm")
    bests = [w for p in points if (w := ((p.get("bests") or {}).get("power_w") or {}).get(FTP_BEST_S))]
    if len(bests) >= FITTER_ROWS:
        half = len(bests) // 2
        before, lately = max(bests[:half]), max(bests[half:])
        # Rows, not tests: a lower best says that you rowed easier, not that you lost something
        ways.append(1 if lately >= before * (1 + CHANGE) else 0)
        lines.append(f"Best 20 minutes: {before:.0f} W, now {lately:.0f} W")
    if not lines:
        return None
    if 1 in ways and -1 in ways:
        verdict = "Some signs are up, others down."
    elif 1 in ways:
        verdict = "You are getting fitter."
    elif -1 in ways:
        verdict = "Not fitter lately. Tiredness, heat or a hard week can do that too."
    else:
        verdict = "About as fit as at the start of this period."
    return {"verdict": verdict, "lines": lines}


def proposals_now(points: list[dict[str, Any]], numbers: dict[str, Any] | None) -> list[dict[str, Any]]:
    return proposals(points, numbers, time.time()) if numbers else []

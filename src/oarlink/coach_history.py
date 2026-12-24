# SPDX-License-Identifier: GPL-3.0-only
"""What the coach learns from your saved rows (recording.py): your Easy stroke from the last row,
your usual finish at each intensity, your usual stall, and your last measured stroke parts.

Ported from SmartRowBridge's sessions.py (GPL-3.0): latest_fresh_easy, learned_finish,
usual_stall and last_rhythm, reading the coach's summary that Oarlink saves under "coach" in
each session record.
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import recording
from .coach import EXPECT_MIN, EXPECT_RANGE, FRESH_MAX_AGE_DAYS, cut_off

USUAL_STALL_MIN = 5  # efforts needed before "your usual" stall range is given


def _records(directory: Path, now: float, days: float) -> Iterator[dict[str, Any]]:
    """Newest first: the coach summary of each saved session within `days`, with its id and start."""
    for session_id in reversed(recording.list_ids(directory)):
        try:
            record = recording.read(directory, session_id)
        except (OSError, ValueError):
            continue
        if now - float(record.get("started_at") or 0) > days * 86400:
            return  # newest first: the rest are older still
        coach = record.get("coach")
        if isinstance(coach, dict):
            yield {**coach, "id": record.get("id", session_id), "source": record.get("source")}


def latest_fresh_easy(
    directory: Path, now: float | None = None, max_age_days: float = FRESH_MAX_AGE_DAYS
) -> dict[str, Any] | None:
    """The fresh Easy stroke of the most recent saved session that has one, if it is no older than
    max_age_days: what the next session's Easy rowing is judged against."""
    now = time.time() if now is None else now
    for record in _records(directory, now, max_age_days):
        fresh = record.get("fresh_easy")
        if fresh and fresh.get("curve"):
            if cut_off(fresh["curve"]) and "smartrow" not in str(record["source"] or "").lower():
                return None  # saved before 0.2.0, which read only the first part of a PM5's drive
            return {
                **fresh,
                "session": record["id"],
                "expect": learned_finish(directory, now),
                "stall_usual": usual_stall(directory, now),
                "rhythm_last": last_rhythm(directory, now),
            }
    return None


def last_rhythm(directory: Path, now: float | None = None, days: float = 30) -> dict[str, Any] | None:
    """The Easy rhythm of the most recent session timed with the seat sensor (rhythm.session_rhythm,
    source "seat"), with its id: what the next session's stroke parts are compared with."""
    now = time.time() if now is None else now
    for record in _records(directory, now, days):
        easy = (record.get("rhythm") or {}).get("easy")
        if easy and easy.get("source") == "seat" and easy.get("phases"):
            return {**easy, "session": record["id"]}
    return None


def learned_finish(
    directory: Path, now: float | None = None, days: float = 60, last: int = 20
) -> dict[str, float]:
    """Your usual finish at each intensity, as a share of your Easy one: the median of your last
    `last` efforts at it (within `days`), once there are EXPECT_MIN. Empty without enough. Only
    efforts judged against the Easy rowing just before them count ("reference": "local")."""
    now = time.time() if now is None else now
    seen: dict[str, list[float]] = {}
    for record in _records(directory, now, days):
        for i in reversed(record.get("intervals") or []):
            k, r = i.get("intensity"), i.get("easy_finish_ratio")
            if k and r and i.get("reference") == "local" and len(seen.setdefault(k, [])) < last:
                seen[k].append(r)
    lo, hi = EXPECT_RANGE
    return {
        k: round(min(hi, max(lo, statistics.median(v))), 3) for k, v in seen.items() if len(v) >= EXPECT_MIN
    }


def usual_stall(
    directory: Path, now: float | None = None, days: float = 60, last: int = 30
) -> list[int] | None:
    """Your usual stall after the peak in efforts: the middle half (25th to 75th percentile) of the
    stall % of your last `last` efforts of 20 strokes or more within `days`. None with too few."""
    now = time.time() if now is None else now
    pcts: list[float] = []
    for record in _records(directory, now, days):
        for i in reversed(record.get("intervals") or []):
            if i.get("strokes", 0) >= 20 and i.get("stall_pct") is not None and len(pcts) < last:
                pcts.append(i["stall_pct"])
    if len(pcts) < USUAL_STALL_MIN:
        return None
    q = statistics.quantiles(pcts, n=4)
    return [max(0, round(q[0])), round(q[2])]

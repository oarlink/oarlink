# SPDX-License-Identifier: GPL-3.0-only
"""Give planned Peloton rows on the intervals.icu calendar the class's skyline.

Ported from SmartRowBridge (GPL-3.0) tools/peloton_calendar.py. A planned row in the next eight weeks
whose description links a Peloton row class (members.onepeloton.com/...classId=...) gets one step per
stretch of the class's plan, as intervals.icu draws planned bike workouts: each stretch's real length,
the middle of Peloton's intensity band as a % of FTP, no step text. The rest of the description is
kept. A class not in the cache yet is left for the next run (the weekly update adds new classes). The
steps are for planning only: Oarlink follows a planned workout only from a FIT file in its workouts
folder, never from the calendar.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import aiohttp

from ..uploads import IntervalsIcu, _check
from .plans import PELOTON_LEVELS, _read_json, plan

DAYS_AHEAD = 56
CLASS_LINK = re.compile(r"onepeloton\.com/classes/rowing\S*?classId=([0-9a-f]{32})")
STEP_LINE = re.compile(r"^\s*-\s")  # a workout step line in an intervals.icu description
# The middle of each of Peloton's bands, as % of FTP (edges as the coach's: 44/72/88/116; Recovery
# taken from 30, Max to 140): one value per step draws a solid bar.
BAND_PCT = {"Recovery": 37, "Easy": 58, "Moderate": 80, "Challenging": 102, "Max": 128}
ROW_TYPES = {"Rowing", "VirtualRow"}


def _length(seconds: int) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m}m{s}s" if m and s else f"{m}m" if m else f"{s}s"


def steps(stretches: list[tuple[int, int, str]]) -> list[str]:
    """intervals.icu workout lines for a class plan [(start s, length s, intensity)]: from the first
    target to the last; a stretch without a target between two (rare) as Recovery."""
    out: list[str] = []
    end: int | None = None
    for start, length, label in stretches:
        if label not in BAND_PCT:
            continue
        if end is not None and start - end >= 5:
            out.append(f"- {_length(start - end)} {BAND_PCT['Recovery']}%")
        out.append(f"- {_length(length)} {BAND_PCT[label]}%")
        end = start + length
    return out


def new_description(description: str, lines: list[str]) -> str:
    """The description with its step lines (if any) replaced by the class's steps, at the end."""
    kept = [line for line in (description or "").splitlines() if not STEP_LINE.match(line)]
    while kept and not kept[-1].strip():
        kept.pop()
    while kept and not kept[0].strip():
        kept.pop(0)
    return "\n".join(kept + ([""] if kept else []) + lines) + "\n"


def class_plan(cache: Path, class_id: str) -> list[tuple[int, int, str]] | None:
    details = _read_json(cache / "classes" / f"{class_id}.json", None)
    if not details:
        return None
    return plan(details, PELOTON_LEVELS) or None


async def add_skylines(
    http: aiohttp.ClientSession, intervals: IntervalsIcu, cache: Path, today: date, dry_run: bool = False
) -> list[str]:
    """Add the skylines; returns one line per planned Peloton row looked at."""
    auth = intervals._auth()
    params = {
        "oldest": today.isoformat(),
        "newest": (today + timedelta(days=DAYS_AHEAD)).isoformat(),
        "category": "WORKOUT",
    }
    async with http.get(f"{intervals.api}/athlete/0/events", headers=auth, params=params) as r:
        events: list[dict[str, Any]] = await _check(r) or []
    said = []
    for e in events:
        found = CLASS_LINK.search(e.get("description") or "")
        if not found or (e.get("type") and e["type"] not in ROW_TYPES):
            continue
        name = " ".join(
            x for x in ((e.get("start_date_local") or "")[:10], e.get("name") or "planned row") if x
        )
        stretches = class_plan(cache, found.group(1))
        if not stretches:
            said.append(f"{name}: class not in the cache yet (next run)")
            continue
        lines = steps(stretches)
        current = [x.strip() for x in (e.get("description") or "").splitlines() if STEP_LINE.match(x)]
        if current == lines:
            said.append(f"{name}: has its skyline")
            continue
        if not dry_run:
            body = {"description": new_description(e.get("description") or "", lines)}
            async with http.put(f"{intervals.api}/athlete/0/events/{e['id']}", headers=auth, json=body) as r:
                await _check(r)
        said.append(f"{name}: {'would add' if dry_run else 'added'} {len(lines)} steps")
    return said

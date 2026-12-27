# SPDX-License-Identifier: GPL-3.0-only
"""The coach's report on a saved session, as text: the description the uploads carry to
intervals.icu and Strava.

Ported from SmartRowBridge's intervals.py (GPL-3.0, commit 7053228): effort_line, coach_line,
note_for and drill_note (the calendar note, for intervals.icu's "note" mode). Reads the coach's summary that Oarlink saves under "coach" in the
session record (recording.py, outputs/coach.py).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from . import translate
from .claude_report import text as claude_text
from .coach import EASY_BOUNDS, SHORTER_CM, bands_text, bands_text_from, over_text
from .technique import line as technique_line

FIRST_LINE = "Rowed with Oarlink"


def _clock(seconds: float) -> str:
    h, rest = divmod(round(seconds), 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def _signed(value: int) -> str:
    return f"{value:+d}".replace("-", "−")


def effort_line(i: dict[str, Any]) -> str:
    """'I3 Moderate · 0:56 at 132 W · finish -7%, strokes 4 cm shorter · HR 126'."""
    notes = []
    if i.get("rating") in ("short", "ok"):
        notes.append(f"finish {_signed(i['finish_pct'])}%")
    elif i.get("rating") == "unknown":
        notes.append(
            "finish not read (no Easy rowing before it)"
            if i.get("no_reference")
            else "finish not read (curve cut off)"
        )
    if i.get("length_delta_cm", 0) <= SHORTER_CM:
        notes.append(f"strokes {abs(round(i['length_delta_cm']))} cm shorter")
    over = i.get("over")
    stall_told = (
        i.get("transition")
        or i.get("small_stall")
        or i.get("habitual_stall")
        or (i.get("no_reference") and i.get("stall_pct", 0) >= 10)
    )
    slipped = [r for r in (over or {}).get("slipped", []) if not (stall_told and r == "stall grew")]
    if slipped:  # its last third against its first
        skip = ("stall grew",) if stall_told else ()
        notes.append(f"{over_text(over or {}, only_slipped=True, skip=skip)} over it")
    elif over and over.get("built"):
        notes.append(f"built over it (power +{round(over['change']['power_pct'])}%)")
    elif over and i.get("no_reference") and over["held"]:
        notes.append("held over it")
    elif not over and i.get("fade_pct", 0) <= -10 and i.get("rating") != "unknown":
        notes.append(f"faded {abs(i['fade_pct'])}% over the effort")
    if i.get("legs_late"):
        notes.append("late push")
    if i.get("peak_wanders"):
        notes.append("peak wandered")
    if i.get("uneven"):
        notes.append("uneven strokes")
    if i.get("transition"):
        notes.append(f"stall after the peak on {i['stall_pct']}%")
    elif i.get("small_stall"):
        notes.append(f"small stall on {i['stall_pct']}%")
    elif i.get("habitual_stall"):
        notes.append(f"stall on {i['stall_pct']}%, as in Easy")
    elif i.get("no_reference") and i.get("stall_pct", 0) >= 10:
        notes.append(f"stall on {i['stall_pct']}%")
    parts = [
        f"I{i['index']}" + (f" {i['intensity']}" if i.get("intensity") else ""),
        f"{_clock(i['duration_s'])} at {i['power_w']} W",
        ", ".join(notes) or "good",
    ]
    if i.get("rhythm"):
        parts.append(f"rhythm 1:{i['rhythm']['ratio']:.1f}")
    if i.get("hr_peak"):
        parts.append(f"HR {i['hr_peak']}")
    return " · ".join(parts)


def to_look_at(i: dict[str, Any]) -> bool:
    """Something the coach noted about this effort (so it didn't simply keep its shape)."""
    return bool(
        i.get("rating") in ("ok", "short")
        or i.get("length_delta_cm", 0) <= SHORTER_CM
        or i.get("legs_late")
        or i.get("transition")
        or i.get("uneven")
    )


def _count(n: int) -> str:
    return {1: "one", 2: "both", 3: "all three"}.get(n, "all of them")


def coach_line(summary: dict[str, Any]) -> str:
    """One line on what the coach saw: 'Coach: 3 Moderate efforts (145-156 W); the finish eased in all three.'"""
    efforts = summary.get("intervals") or []
    if not efforts:
        return "Coach: Easy rowing, no efforts."
    kinds = []
    for k in ("Moderate", "Challenging", "Max"):
        n = sum(1 for i in efforts if (i.get("intensity") or "Moderate") == k)
        if n:
            kinds.append(f"{n} {k}")
    watts = [round(i["power_w"]) for i in efforts]
    span = f"{min(watts)} W" if min(watts) == max(watts) else f"{min(watts)}-{max(watts)} W"
    listed = kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " and " + kinds[-1]
    head = f"Coach: {listed} effort{'s' if len(efforts) > 1 else ''} ({span})"
    eased = [i for i in efforts if i.get("rating") in ("ok", "short")]
    unread = [i for i in efforts if i.get("rating") == "unknown"]
    shorter = [i for i in efforts if i.get("length_delta_cm", 0) <= SHORTER_CM]
    notes = []
    for label, these in (
        ("the finish eased", eased),
        ("strokes were shorter", shorter),
        ("the push came late", [i for i in efforts if i.get("legs_late")]),
        ("the force stalled after the peak", [i for i in efforts if i.get("transition")]),
        ("strokes were uneven", [i for i in efforts if i.get("uneven")]),
        ("the finish wasn't read (curves cut off)", unread),
    ):
        if these:
            where = (
                _count(len(these))
                if len(these) == len(efforts)
                else ", ".join(f"I{i['index']}" for i in these)
            )
            notes.append(f"{label} in {where}")
    kept = "it kept its shape" if len(efforts) == 1 else "all kept their shape"
    return head + ("; " + "; ".join(notes) if notes else f"; {kept}") + "."


def _said(record: dict[str, Any], text: str) -> str:
    """In the pages' language (record["language"], from uploads.py); English without one."""
    words = translate.words(record.get("language", "en"))
    return words.lines(text) if words else text


def report(record: dict[str, Any]) -> str:
    """The description for a saved session, in the pages' language: what was rowed and, with the
    coach, what it saw. Without the coach's summary only the first line."""
    text = _said(record, _report(record))
    claude = claude_text(record.get("claude"), lambda x: _said(record, x)) if record.get("coach") else None
    return f"{text}\n\n{claude}" if claude and not (record["coach"]).get("drill") else text


def _report(record: dict[str, Any]) -> str:
    summary = record.get("coach")
    if not summary:
        return FIRST_LINE
    started = datetime.fromtimestamp(float(record["started_at"]))
    if summary.get("drill"):
        return "\n".join(
            [FIRST_LINE, "", _drill_line(record, summary, started), "", *summary.get("findings", [])]
        )
    intervals = summary.get("intervals") or []
    lines = [
        FIRST_LINE,
        "",
        f"Rowed at {started.strftime('%H:%M')}: {summary.get('avg_power_w', 0)} W average, "
        f"Easy rowing {summary.get('steady_power_w', 0)} W, {summary.get('strokes', 0)} strokes.",
    ]
    hr = summary.get("heart_rate")
    if hr:
        lines[-1] += f" Heart rate {hr['avg']} average, {hr['max']} max."
    # the zones as the session used them (saved with it); older sessions: from their Easy power
    saved = summary.get("power_bands")
    bands = bands_text_from(saved) if saved else bands_text(summary.get("ftp"), summary.get("steady_power_w"))
    if bands and intervals:
        easy = next((b[1] for b in saved or [] if b[0] == "Easy"), None)
        easy_w = round(easy / EASY_BOUNDS[0]) if easy else summary.get("steady_power_w")
        source = None if summary.get("ftp") else f"set from Easy rowing at {easy_w} W"
        lines += ["", f"Intensities{', ' + source if source else ''}: {bands}."]
    findings = summary.get("findings") or []
    if findings:
        lines += ["", "What the coach saw:"] + [f"- {f}" for f in findings]
    tech = technique_line(summary.get("technique"))
    if tech:
        lines += ["", tech]
    if intervals:
        lines += ["", "Efforts (finish against your usual stroke at that intensity):"]
        lines += [effort_line(i) for i in intervals]
    return "\n".join(lines)


def _drill_line(record: dict[str, Any], summary: dict[str, Any], started: datetime) -> str:
    """A drills session: what was rowed (SmartRowBridge's drill_note)."""
    totals = record.get("totals") or {}
    km = float(totals.get("distance_m") or 0) / 1000
    line = (
        f"Rowed at {started.strftime('%H:%M')}: {_clock(summary.get('rowing_s', 0))}, {km:.2f} km, "
        f"{summary.get('avg_power_w', 0)} W average, {summary.get('strokes', 0)} strokes."
    )
    hr = summary.get("heart_rate")
    if hr:
        line += f" Heart rate {hr['avg']} average, {hr['max']} max."
    return line


def note_for(record: dict[str, Any]) -> dict[str, Any]:
    """The intervals.icu calendar note for a saved session: on the day it was rowed, the report as
    its description, one note per session (its uid: a second send updates it)."""
    started = datetime.fromtimestamp(float(record["started_at"]))
    summary = record.get("coach") or {}
    totals = record.get("totals") or {}
    rowing_s = summary.get("rowing_s") or totals.get("elapsed_s") or 0
    km = float(totals.get("distance_m") or 0) / 1000
    title = f"Oarlink: {_clock(rowing_s)} \u00b7 {km:.2f} km"
    intervals = summary.get("intervals") or []
    if summary.get("drill") or record.get("drill"):
        title += " \u00b7 drills"
    elif intervals:
        faded = sum(1 for i in intervals if i.get("rating") == "short")
        title += f" \u00b7 {len(intervals)} effort{'s' if len(intervals) > 1 else ''}"
        noted = sum(1 for i in intervals if to_look_at(i))
        title += (
            f", {faded} faded" if faded else f", {noted} to look at" if noted else ", all kept their shape"
        )
    description = report(record)
    if not summary:
        description += "\n\n" + _said(
            record,
            f"Rowed at {started.strftime('%H:%M')}: {_clock(rowing_s)}, {km:.2f} km"
            + (f", {totals['avg_power_w']} W average" if totals.get("avg_power_w") else "")
            + f", {totals.get('strokes', 0)} strokes.",
        )
    return {
        "category": "NOTE",
        "start_date_local": started.strftime("%Y-%m-%dT00:00:00"),
        "name": _said(record, title),
        "description": description,
        "uid": f"oarlink-{record['id']}",
    }

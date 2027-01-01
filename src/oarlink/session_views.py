# SPDX-License-Identifier: GPL-3.0-only
"""Saved sessions as the coach page (web/coach.js) reads them: the list, one session, its strokes,
and the progress over weeks.

Ported from SmartRowBridge's sessions.py (GPL-3.0, commit 7053228): list_sessions, read_session,
read_strokes, session_point, progress_findings and progress. SmartRowBridge saved the coach's
summary as the session file itself; Oarlink saves its own record (recording.py) with the coach's
summary under "coach", so view() first lays a record out as SmartRowBridge's was: the record's
totals, overlaid with the coach's summary when there is one (a session rowed without the coach,
for example on an S4, has the totals only).

Reading every record for the list or the progress view would be slow on a Pi with a year of
sessions, so each session's view is kept until its file changes.
"""

from __future__ import annotations

import contextlib
import itertools
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import fit, recording, rhythm, uploads
from .coach import dips, peak_position, stroke_shape
from .fitness import fitter, held_heart_rate
from .session_digests import Digests, Stamp

EASY_FROM_S = 120.0  # Easy rowing for the dips: after the warm-up (coach.FRESH_FROM_S) ...
AFTER_EFFORT_S = 35.0  # ... and not in an effort or this soon after one (rhythm.AFTER_EFFORT_S)
KEEP_WHOLE = 20  # sessions kept in memory as their page shows them
UPLOAD_NAMES = {"intervals": "intervals.icu", "strava": "Strava"}

# ---------------------------------------------------------------------------- one session


def view(record: dict[str, Any], marks: dict[str, Any] | None = None) -> dict[str, Any]:
    """An Oarlink session record laid out as SmartRowBridge's session file (what coach.js reads)."""
    totals = record.get("totals") or {}
    columns = record.get("columns") or []
    rows = record.get("rows") or []
    lengths: list[float] = []
    if "length_cm" in columns:
        k = columns.index("length_cm")
        lengths = [r[k] for r in rows if r[k]]
    started = float(record.get("started_at") or 0)
    ended = float(record.get("ended_at") or started)
    elapsed = float(totals.get("elapsed_s") or ended - started)
    out: dict[str, Any] = {
        "version": 1,
        "id": record.get("id"),
        "source": record.get("source"),
        "started_at": round(started),
        "ended_at": round(ended),
        "saved_at": round(ended),
        "complete": bool(record.get("complete")),
        "finished": bool(record.get("complete")),
        "distance_m": round(float(totals.get("distance_m") or 0)),
        "elapsed_s": round(elapsed),
        "strokes": int(totals.get("strokes") or len(rows)),
        "rowing_s": round(elapsed),
        "avg_power_w": totals.get("avg_power_w") or 0,
        "avg_length_cm": round(sum(lengths) / len(lengths), 1) if lengths else 0,
    }
    if record.get("drill"):
        out["drill"] = True
    coach = record.get("coach")
    if isinstance(coach, dict):
        out.update(coach)
        add_shape(out)
        whole = fit.whole_strokes(record) if record.get("columns") and record.get("rows") else []  # once
        if record.get("force_curves") and whole:
            add_dips(out, whole)
        if not record.get("drill") and whole:  # SmartRowBridge 2ae3c23
            rows = _from_the_first(whole)
            out["bests"] = session_bests(rows)
            out["steadiness"] = steadiness(rows, out.get("steady_power_w"))
    if phone := record.get("phone_rhythm"):
        lines = [] if (out.get("rhythm") or {}).get("easy") else [_phone_line(phone)]
        if phone.get("style_pct"):
            lines.append(_style_line(phone["style_pct"]))
        out["findings"] = [*(out.get("findings") or []), *lines]
    marks = marks or {}
    out["uploads"] = {
        "intervals_activity": bool((marks.get("intervals") or {}).get("activity_id")),
        "intervals_note": bool((marks.get("intervals") or {}).get("event_id")),
        "strava": bool((marks.get("strava") or {}).get("activity_id")),
        # turned down by it: why, how often tried, and whether Oarlink still tries by itself
        "failed": [
            {
                "name": UPLOAD_NAMES.get(key, key),
                "error": str(mark.get("error") or ""),
                "tries": mark["tries"],
                "trying": mark["tries"] < uploads.GIVE_UP_AFTER,
            }
            for key, mark in sorted(marks.items())
            if isinstance(mark, dict) and mark.get("tries")
        ],
    }
    return out


def _phone_line(r: dict[str, Any]) -> str:
    """The rhythm a phone on the handle timed (handle.HandleSensor.summary), for a rower that doesn't."""
    line = (
        f"Rhythm (phone on the handle, {r['strokes']} strokes at {r['spm']:.0f} a minute): "
        f"drive {r['drive_s']:.1f} s, recovery {r['recovery_s']:.1f} s, 1:{r['ratio']:.1f}"
    )
    if r["spm"] > rhythm.LOW_RATE_SPM:
        return line + "."
    return f"{line}; aim 1:{rhythm.aim_ratio(r['spm']):.1f}."


def _style_line(pct: int) -> str:
    """Kleshnev's Rowing Style Factor (4.1.7), from a seat sensor and a phone on the handle together. No
    verdict: 20 ms between the two sensors moves it by 4 to 11 points."""
    return (
        f"Rowing style factor {pct} %: how far the seat went while the handle went the first fifth of the "
        "stroke. Kleshnev aims at about 90 % on the water; over 100 % the seat runs ahead of the handle, "
        "under 80 % the back opens early. Use it to compare your own rows."
    )


def strokes(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The session's strokes as SmartRowBridge's strokes file had them (t from the first stroke), each
    with the power, rate and force curve of one and the same stroke (fit.whole_strokes)."""
    return _from_the_first(fit.whole_strokes(record))


def _from_the_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same strokes, their time counted from the first one."""
    t0 = rows[0]["t"] if rows else 0.0
    for row in rows:
        row["t"] = round(row["t"] - t0, 2)
    return rows


# ---------------------------------------------------------------------------- the folder


class SessionViews:
    """The saved sessions in `directory`, each read once until its file changes."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._cache: dict[str, tuple[Stamp, dict[str, Any]]] = {}  # the last few, whole
        self._digests = Digests(directory)  # of all of them, what the list and Progress show

    def _stamp(self, session_id: str) -> Stamp | None:
        try:
            st = recording.session_path(self.directory, session_id).stat()
        except (OSError, ValueError):
            return None
        try:
            marks = uploads.marks_path(self.directory, session_id).stat().st_mtime
        except OSError:
            marks = 0.0
        from .claude_report import report_path

        with contextlib.suppress(OSError):  # a report written later shows too
            marks += report_path(self.directory, session_id).stat().st_mtime
        return st.st_mtime, st.st_size, marks

    def record(self, session_id: str) -> dict[str, Any] | None:
        """The saved record itself, or None (the id is checked, so it can't reach outside)."""
        if not recording.ID_PATTERN.match(session_id):
            return None
        try:
            return recording.read(self.directory, session_id)
        except (OSError, ValueError):
            return None

    def session(self, session_id: str, record: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """One session's view, or None; `record` when it has been read already."""
        stamp = self._stamp(session_id) if recording.ID_PATTERN.match(session_id) else None
        if stamp is None:
            return None
        cached = self._cache.get(session_id)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        record = record or self.record(session_id)
        if record is None:
            return None
        out = view(record, uploads.read_marks(self.directory, session_id))
        from .claude_report import read_report

        claude = read_report(self.directory, session_id)
        if claude:
            out["claude"] = {
                k: claude[k]
                for k in ("summary", "went_well", "to_watch", "next_session", "next_workout", "language")
                if k in claude
            }
        for old in list(self._cache)[: max(0, len(self._cache) - KEEP_WHOLE + 1)]:
            self._cache.pop(old, None)
        self._cache[session_id] = (stamp, out)
        return out

    def strokes(self, session_id: str) -> list[dict[str, Any]] | None:
        record = self.record(session_id)
        if record is None:
            return None
        return strokes(record) or None

    def _digest(self, session_id: str) -> dict[str, Any] | None:
        """{"headline", "point"} of one session: its line in the list, and its numbers for Progress
        (None when it is not complete or too short); worked out once, then kept on the card."""
        stamp = self._stamp(session_id)
        if stamp is None:
            return None
        if (kept := self._digests.get(session_id, stamp)) is not None:
            return kept
        raw = self.record(session_id)
        record = self.session(session_id, raw) if raw is not None else None
        if raw is None or record is None:
            return None
        intervals = record.get("intervals") or []
        headline = {
            "id": record.get("id", session_id),
            "started_at": record.get("started_at"),
            "complete": record.get("complete", False),
            "rowing_s": record.get("rowing_s", 0),
            "distance_m": record.get("distance_m", 0),
            "avg_power_w": record.get("avg_power_w", 0),
            "intervals": len(intervals),
            "short": sum(1 for i in intervals if i.get("rating") == "short"),
            "drill": bool(record.get("drill")),
        }
        point = None
        if record.get("complete") and record.get("rowing_s", 0) >= 300:
            point = session_point(record)
            # the strokes are in the saved record, the zones in its view (21 Dec 2026: the view
            # alone gave no time per zone on the Pi)
            bands, tops = record.get("power_bands"), record.get("hr_zones")
            # without the force curves, which are most of the work and say nothing here
            point["hr_high"] = held_heart_rate(strokes({**raw, "force_curves": {}}))
            point["zones"] = zone_seconds({**raw, "force_curves": {}, "power_bands": bands, "hr_zones": tops})
        digest = {"headline": headline, "point": point}
        self._digests.put(session_id, stamp, digest)
        return digest

    def _all(self) -> list[dict[str, Any]]:
        """Every saved session's digest, newest first."""
        ids = recording.list_ids(self.directory)
        out = [d for i in reversed(ids) if (d := self._digest(i)) is not None]
        self._digests.keep_only(ids)
        return out

    def unread(self) -> list[str]:
        """The sessions whose digest still has to be worked out, newest first: all of them after an update."""
        out = []
        for i in reversed(recording.list_ids(self.directory)):
            stamp = self._stamp(i)
            if stamp is not None and self._digests.get(i, stamp) is None:
                out.append(i)
        return out

    def read(self, session_id: str) -> None:
        """Work out one digest ahead of the page that will ask for it; keep() writes them to the card."""
        self._digest(session_id)

    def keep(self) -> None:
        self._digests.keep_only(recording.list_ids(self.directory))

    def list_sessions(self) -> list[dict[str, Any]]:
        """Newest first: the headline of every saved session (for the page's history)."""
        return [d["headline"] for d in self._all()]

    def progress(self, weeks: int | None = None, now: float | None = None) -> dict[str, Any]:
        """Trends over the saved sessions: per session, per week, and a few plain sentences."""
        now = time.time() if now is None else now
        oldest = now - weeks * 7 * 86400 if weeks else 0
        points = [
            dict(d["point"])
            for d in reversed(self._all())  # oldest first
            if d["point"] is not None and (d["headline"].get("started_at") or 0) >= oldest
        ]
        rowed = points
        points = [p for p in points if not p.get("drill")]  # drills count as rowing done, not in the trends
        _one_rowers_force(points)
        by_week: dict[str, dict[str, Any]] = {}
        for p in rowed:
            day = datetime.fromtimestamp(p["started_at"])
            monday = (day - timedelta(days=day.weekday())).strftime("%Y-%m-%d")
            w = by_week.setdefault(monday, {"week": monday, "sessions": 0, "distance_m": 0, "rowing_s": 0})
            for kind in ("power", "hr"):  # time per zone this week (open point 10)
                total = w.setdefault(f"{kind}_zones_s", {})
                for name, s in (p.get("zones") or {}).get(kind, {}).items():
                    total[name] = total.get(name, 0) + s
            w["sessions"] += 1
            w["distance_m"] += p["distance_m"]
            w["rowing_s"] += p["rowing_s"]
        if by_week:  # weeks with no rows show as zero, from the first week rowed to this one
            day = datetime.strptime(min(by_week), "%Y-%m-%d")
            this_week = datetime.fromtimestamp(now)
            this_week = (this_week - timedelta(days=this_week.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            while day <= this_week:
                monday = day.strftime("%Y-%m-%d")
                by_week.setdefault(monday, {"week": monday, "sessions": 0, "distance_m": 0, "rowing_s": 0})
                day += timedelta(days=7)
        return {
            "weeks": weeks,
            "sessions": points,
            "by_week": sorted(by_week.values(), key=lambda w: w["week"]),
            "bests": overall_bests(points),
            "fitter": fitter(points, _trend),
            "findings": progress_findings(points, weeks, now),
        }


# ---------------------------------------------------------------------------- progress over weeks

LONG_EFFORT_S = 90.0  # efforts at least this long are "longer" (where shape slipped first)
BRIEF_ROW_S = 480  # rows under 8 minutes: kept in the list and totals, drawn faint, left out of trends
STEADY_KEYS = ("steady_power_w", "watts_per_beat")  # both come from the row's steady stretch


def _mean(values: list[Any]) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _weighted_finish(intervals: list[dict[str, Any]]) -> float | None:
    total = sum(i["duration_s"] for i in intervals)
    return sum(i["finish_pct"] * i["duration_s"] for i in intervals) / total if total else None


def add_shape(summary: dict[str, Any]) -> None:
    """The curve's shape (coach.stroke_shape: fullness, catch build, Kleshnev's force points) for the
    Easy stroke and each effort, worked out from the saved average curves when the summary predates
    them (fullness and catch build before 14 Dec 2026, the force points before 16 Dec 2026)."""
    for i in summary.get("intervals") or []:
        if "rise70_pct" not in i and i.get("curve"):
            i.update(stroke_shape(i["curve"]))
            if i.get("steady_curve"):
                i.update({f"steady_{k}": v for k, v in stroke_shape(i["steady_curve"]).items()})
    easy = (summary.get("fresh_easy") or {}).get("curve") or summary.get("steady_curve")
    if easy and "rise70_pct" not in (summary.get("easy_shape") or {}):
        summary["easy_shape"] = {**stroke_shape(easy), **(summary.get("easy_shape") or {})}


def add_dips(summary: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """How uneven the force curves run (coach.dips), stroke by stroke from the saved curves
    (fit.whole_strokes): the mean over the Easy strokes and over each effort's strokes. Any saved session
    has them."""
    spans = [
        (i, float(i["started_at_s"]), float(i["started_at_s"]) + float(i.get("duration_s") or 0))
        for i in summary.get("intervals") or []
        if i.get("started_at_s") is not None
    ]
    easy: list[float] = []
    per: dict[int, list[float]] = {}
    for row in rows:
        t = float(row["t"])
        d = dips(row["force_n"]) if row.get("force_n") else None
        if d is None:
            continue
        inside = [k for k, (_, a, b) in enumerate(spans) if a <= t <= b]
        if inside:
            per.setdefault(inside[0], []).append(d)
        elif t >= EASY_FROM_S and not any(a <= t <= b + AFTER_EFFORT_S for _, a, b in spans):
            easy.append(d)
    for k, (i, _, _) in enumerate(spans):
        got = per.get(k)
        i["dips_pct"] = round(sum(got) / len(got), 2) if got else None
    if len(easy) >= 20:
        summary.setdefault("easy_shape", {})["dips_pct"] = round(sum(easy) / len(easy), 2)


def _efforts_mean(intervals: list[dict[str, Any]], key: str) -> float | None:
    """Mean over the efforts, weighted by their strokes (the ones that have the value)."""
    got = [(i[key], i.get("strokes") or 1) for i in intervals if i.get(key) is not None]
    return round(sum(v * n for v, n in got) / sum(n for _, n in got), 1) if got else None


MAX_STROKE_GAP_S = 6.0  # longer between two strokes: a pause, not time in a zone


def zone_seconds(record: dict[str, Any]) -> dict[str, dict[str, float]]:
    """Time per power zone (the session's power_bands) and per heart-rate zone (its hr_zones), from
    its strokes: each stroke counts until the next, pauses left out (open point 10, 21 Dec 2026)."""
    rows = strokes(record) if record.get("rows") else []  # an old or partial record: no strokes
    bands = record.get("power_bands") or []
    hz = record.get("hr_zones") or {}
    tops, names = hz.get("tops") or [], hz.get("names") or []
    power: dict[str, float] = {}
    heart: dict[str, float] = {}
    for a, b in itertools.pairwise(rows):
        dt = b["t"] - a["t"]
        if not 0 < dt <= MAX_STROKE_GAP_S:
            continue
        w = a.get("power_w") or 0
        for name, lo, hi in bands:
            if (lo is None or w >= lo) and (hi is None or w < hi):
                power[name] = power.get(name, 0.0) + dt
                break
        bpm = a.get("heart_rate")
        if bpm and tops and len(names) >= len(tops):
            k = next((i for i, top in enumerate(tops) if bpm <= top), len(tops) - 1)
            heart[names[k]] = heart.get(names[k], 0.0) + dt
    return {"power": {k: round(v) for k, v in power.items()}, "hr": {k: round(v) for k, v in heart.items()}}


def session_point(record: dict[str, Any]) -> dict[str, Any]:
    """One session's numbers for the progress charts."""
    iv = record.get("intervals") or []
    long = [i for i in iv if i["duration_s"] >= LONG_EFFORT_S]
    short = [i for i in iv if i["duration_s"] < LONG_EFFORT_S]
    hr = record.get("heart_rate") or {}
    recoveries = [i.get("hr_recovery") for i in iv if i.get("hr_recovery") is not None]
    fresh = record.get("fresh_easy") or {}
    interval_power = _mean([i["power_w"] for i in iv])
    finish_long = _weighted_finish(long)
    finish_short = _weighted_finish(short)
    recovery = _mean(recoveries)
    return {
        "id": record.get("id"),
        "drill": bool(record.get("drill")),
        "started_at": record.get("started_at"),
        "rowing_s": record.get("rowing_s", 0),
        "distance_m": record.get("distance_m", 0),
        "avg_power_w": record.get("avg_power_w"),
        "steady_power_w": record.get("steady_power_w"),
        "steady_length_cm": record.get("steady_length_cm"),
        "intervals": len(iv),
        "good": sum(1 for i in iv if i["rating"] == "good" and not i.get("legs_late")),
        "short": sum(1 for i in iv if i["rating"] == "short"),
        "interval_power_w": round(interval_power) if interval_power is not None else None,
        "finish_long": round(finish_long) if finish_long is not None else None,
        "finish_short": round(finish_short) if finish_short is not None else None,
        "hr_avg": hr.get("avg"),
        "watts_per_beat": hr.get("watts_per_beat"),
        "drift_pct": hr.get("drift_pct"),
        "hr_recovery": round(recovery) if recovery is not None else None,
        # The fresh Easy stroke (Easy rowing 2-8 minutes in): how your own stroke changes over weeks.
        "easy_length_cm": round(fresh.get("measured_length_cm") or fresh["length_cm"], 1)
        if fresh.get("length_cm")
        else None,
        "easy_back_pct": round(fresh["back_share"] * 100, 1) if fresh.get("back_share") else None,
        "easy_peak_pct": round(peak_position(fresh["curve"])) if fresh.get("curve") else None,
        # The curve's shape (coach.stroke_shape): the fresh Easy stroke's, and the efforts' (weighted)
        "easy_fullness_pct": stroke_shape(fresh["curve"])["fullness_pct"] if fresh.get("curve") else None,
        "easy_catch_cm": stroke_shape(fresh["curve"])["catch_cm"] if fresh.get("curve") else None,
        "effort_fullness_pct": _efforts_mean(
            [{**i, **stroke_shape(i["curve"])} for i in iv if i.get("curve")], "fullness_pct"
        ),
        "easy_dips_pct": (record.get("easy_shape") or {}).get("dips_pct"),
        "bests": record.get("bests"),
        "steadiness": record.get("steadiness"),
        "source": record.get("source"),
        # Peak force (N), for how strength moves; not of a rower whose force has no unit
        "easy_peak_n": round(max(fresh["curve"]))
        if fresh.get("curve") and not (fresh.get("force_relative") or record.get("force_relative"))
        else None,
        "effort_peak_n": round(peak) if (peak := _efforts_mean(iv, "peak_n")) is not None else None,
        "effort_dips_pct": _efforts_mean(iv, "dips_pct"),
        "effort_catch_cm": _efforts_mean(
            [{**i, **stroke_shape(i["curve"])} for i in iv if i.get("curve")], "catch_cm"
        ),
        # Kleshnev's A70: how far into the drive the force reaches 70 % of its peak (coach.force_points)
        "easy_rise70_pct": stroke_shape(fresh["curve"])["rise70_pct"] if fresh.get("curve") else None,
        "effort_rise70_pct": _efforts_mean(
            [{**i, **stroke_shape(i["curve"])} for i in iv if i.get("curve")], "rise70_pct"
        ),
        **_rhythm_point(record),
        **_trend_flags(record, iv),
    }


def _trend_flags(record: dict[str, Any], intervals: list[dict[str, Any]]) -> dict[str, bool]:
    """Why a row should be left out of the trend lines, if it should. `brief`: under 8 minutes.
    `steady_odd`: its steady power came out above its own efforts, so the steady stretch was
    mis-read; its steady power and watts per beat are left out."""
    flags = {}
    if record.get("rowing_s", 0) < BRIEF_ROW_S:
        flags["brief"] = True
    steady = record.get("steady_power_w")
    mean = _mean([i["power_w"] for i in intervals])
    if steady and mean is not None and steady > mean:
        flags["steady_odd"] = True
    return flags


def in_trend(point: dict[str, Any], key: str) -> bool:
    """Whether this row's `key` counts in the trend lines and the findings."""
    return not point.get("brief") and not (key in STEADY_KEYS and point.get("steady_odd"))


def _rhythm_point(record: dict[str, Any]) -> dict[str, Any]:
    """The Easy rhythm timed with the seat sensor (rhythm.py, source "seat"); empty without it."""
    easy = (record.get("rhythm") or {}).get("easy") or {}
    ph = easy.get("phases") or {}
    if easy.get("source") != "seat" or not ph:
        return {}
    return {
        "rhythm_ratio": easy.get("ratio"),
        "rhythm_drive_s": ph.get("drive"),
        "rhythm_parked_s": ph.get("parked"),
        "rhythm_slide_s": ph.get("slide"),
        "rhythm_load_s": ph.get("load"),
        "rhythm_body_s": ph.get("body"),
    }


def _one_rowers_force(points: list[dict[str, Any]]) -> None:
    """Peak force of the rower used last only: a pulley and a Concept2 don't measure alike."""
    keys = ("easy_peak_n", "effort_peak_n")
    last = next((p for p in reversed(points) if any(p.get(k) is not None for k in keys)), None)
    for p in points:
        if last is not None and p.get("source") != last.get("source"):
            p.update(dict.fromkeys(keys))


def _trend(points: list[dict[str, Any]], key: str) -> tuple[float, float] | None:
    """Average of the first and of the last third of the sessions that have `key` (oldest first)."""
    values = [p[key] for p in points if p.get(key) is not None and in_trend(p, key)]
    if len(values) < 2:
        return None
    third = max(1, len(values) // 3)
    return sum(values[:third]) / third, sum(values[-third:]) / third


def _day(epoch: float) -> str:
    d = datetime.fromtimestamp(epoch)
    return f"{d.day} {d.strftime('%b')}"


def _signed_pct(value: float) -> str:
    """+11%, or a negative one with a real minus sign (U+2212), as elsewhere."""
    return f"{value:+.0f}%".replace("-", "\u2212")


def progress_findings(points: list[dict[str, Any]], weeks: int | None, now: float | None = None) -> list[str]:
    """Each sentence is written out whole, not put together: a translation goes by the whole sentence
    (28 Dec 2026: five of them stood in English on the Dutch page; tests/test_lang.py tries them all)."""
    if not points:
        return ["No saved sessions in this period yet."]
    out = []
    km = sum(p["distance_m"] for p in points) / 1000
    span = f"in the last {weeks} weeks" if weeks else "in all"
    now = time.time() if now is None else now
    active_weeks = max(1.0, (now - points[0]["started_at"]) / (7 * 86400))
    if weeks:
        active_weeks = min(active_weeks, weeks)
    rate = f" ({len(points) / active_weeks:.1f} a week)"
    out.append(f"{len(points)} session{'s' if len(points) > 1 else ''} and {km:.0f} km {span}{rate}.")
    if len(points) < 2:
        return out

    t = _trend(points, "steady_power_w")
    if t:
        a, b = t
        change = (b - a) / a * 100 if a else 0
        out.append(
            f"Steady power went from about {a:.0f} W to {b:.0f} W ({_signed_pct(change)})."
            if abs(change) >= 3
            else f"Steady power held at about {b:.0f} W."
        )
    t = _trend(points, "watts_per_beat")
    if t:
        a, b = t
        change = (b - a) / a * 100 if a else 0
        if change >= 3:
            out.append(
                f"Watts per heartbeat at steady pace rose from {a:.2f} to {b:.2f} ({_signed_pct(change)}): "
                "more power for the same heart rate, a sign of growing aerobic fitness."
            )
        elif change <= -3:
            out.append(
                f"Watts per heartbeat at steady pace fell from {a:.2f} to {b:.2f} ({_signed_pct(change)}): "
                "more heart rate for the same power, which often means fatigue, heat or a hard week."
            )
        else:
            out.append(f"Watts per heartbeat at steady pace held at about {b:.2f}.")
    long = [p for p in points if p.get("finish_long") is not None and in_trend(p, "finish_long")]
    if len(long) == 1:
        p = long[0]
        out.append(
            f"Longer efforts (1:30 or more) so far: finish {_signed_pct(p['finish_long'])} on "
            f"{_day(p['started_at'])}; the aim is within 5% of Easy."
        )
    elif long:
        trend = _trend(points, "finish_long")
        assert trend is not None
        a, b = trend
        if b - a >= 3:
            out.append(f"Finish in longer efforts improved from {_signed_pct(a)} to {_signed_pct(b)}.")
        elif a - b >= 3:
            out.append(f"Finish in longer efforts slipped from {_signed_pct(a)} to {_signed_pct(b)}.")
        else:
            out.append(
                f"Finish in longer efforts is steady at about {_signed_pct(b)}."
                if b >= -5
                else f"Finish in longer efforts is steady at about {_signed_pct(b)}: "
                "still the thing to work on."
            )
    t = _trend(points, "interval_power_w")
    if t and t[0] and abs(t[1] - t[0]) / t[0] >= 0.03:
        out.append(f"Interval power went from about {t[0]:.0f} W to {t[1]:.0f} W.")
    t = _trend(points, "effort_peak_n")
    if t and t[0]:  # with the same resistance: how strength moves
        out.append(
            f"Peak force in efforts went from about {t[0]:.0f} N to {t[1]:.0f} N."
            if abs(t[1] - t[0]) / t[0] >= 0.03
            else f"Peak force in efforts held at about {t[1]:.0f} N."
        )
    length, back = _trend(points, "easy_length_cm"), _trend(points, "easy_back_pct")
    if length and back:
        longer, later = abs(length[1] - length[0]) >= 2, abs(back[1] - back[0]) >= 1
        if longer:
            out.append(f"Your Easy stroke went from {length[0]:.0f} to {length[1]:.0f} cm.")
        if later:
            out.append(
                f"The force in the back half of your Easy drive went from {back[0]:.1f}% to {back[1]:.1f}%."
            )
        if not longer and not later:
            out.append(f"Your Easy stroke held its length (about {length[1]:.0f} cm) and shape.")
    peak = _trend(points, "easy_peak_pct")
    if peak:  # where the Easy stroke's force peaks: earlier = the legs drive sooner
        out.append(
            f"Your Easy stroke's peak force came {'earlier' if peak[1] < peak[0] else 'later'} in the drive: "
            f"{peak[0]:.0f}% to {peak[1]:.0f}% of the way through."
            if abs(peak[1] - peak[0]) >= 3
            else f"Your Easy stroke's peak force held at about {peak[1]:.0f}% of the way through the drive."
        )
    rec = _trend(points, "hr_recovery")
    if rec:  # heart rate's fall in the minute after an effort: faster = fitter
        out.append(
            f"In the minute after efforts, heart rate fell about {rec[0]:.0f} bpm early in the period and "
            f"{rec[1]:.0f} bpm lately."
        )
        if abs(rec[1] - rec[0]) >= 3:
            out.append("That is a faster recovery." if rec[1] > rec[0] else "That is a slower recovery.")
    ratio, parked, drive = (_trend(points, k) for k in ("rhythm_ratio", "rhythm_parked_s", "rhythm_drive_s"))
    if ratio and drive and parked:  # rows timed with the seat sensor
        r0, r1 = f"1:{ratio[0]:.1f}", f"1:{ratio[1]:.1f}"
        out.append(
            f"Rhythm in Easy rowing (seat sensor) went from {r0} to {r1}."
            if r0 != r1
            else f"Rhythm in Easy rowing (seat sensor) held at {r1}."
        )
        out.append(
            f"The drive went from {drive[0]:.2f} to {drive[1]:.2f} s, and the seat's wait after the finish "
            f"from {parked[0]:.2f} to {parked[1]:.2f} s."
        )
    st = _trend(points, "steadiness")
    if st:
        a, b = st
        out.append(
            f"Steadiness in Easy rowing held at about {b:.0f} of 100 "
            "(every stroke the same as the one before)."
            if abs(b - a) < 1
            else f"Steadiness in Easy rowing went from {a:.0f} to {b:.0f} of 100 "
            "(every stroke the same as the one before)."
        )
    news = new_bests(points)
    if news:
        out.append(
            f"New best in your last row: {news[0]}."
            if len(news) == 1
            else f"New bests in your last row: {', '.join(news)}."
        )
    return out


# ---------------------------------------------------------------------------- bests and steadiness
# Ported from SmartRowBridge's sessions.py (GPL-3.0, commit 2ae3c23, 12 Dec 2026): session_bests,
# steadiness, new_bests and overall_bests, worked out from the record's strokes (strokes()) once per
# file, as the session view is cached.

BEST_DISTANCES = (500, 1000, 2000, 5000, 6000, 10000, 21097, 42195)  # metres
BEST_DURATIONS = (60, 300, 1200)  # seconds
HOLD_MAX_S = 10.0  # a stroke's power counts until the next stroke, for at most this long


def session_bests(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """The fastest time over each BEST_DISTANCES stretch and the highest average power over each
    BEST_DURATIONS stretch anywhere in one row ("bests so far": rows, not tests). Distance resets
    split the row; a stretch never spans one."""
    pts = [
        (float(s["t"]), float(s["distance_m"]), float(s.get("power_w") or 0))
        for s in rows
        if s.get("t") is not None and s.get("distance_m") is not None
    ]
    out: dict[str, dict[str, float]] = {"time_s": {}, "power_w": {}}
    pieces: list[list[tuple[float, float, float]]] = []
    cur: list[tuple[float, float, float]] = []
    for p in pts:
        if cur and (p[1] < cur[-1][1] or p[0] <= cur[-1][0]):
            pieces.append(cur)
            cur = []
        cur.append(p)
    if cur:
        pieces.append(cur)
    for piece in pieces:
        if len(piece) < 2:
            continue
        t = [p[0] for p in piece]
        d = [p[1] for p in piece]
        for metres in BEST_DISTANCES:
            if d[-1] - d[0] < metres:
                continue
            j, best = 0, None
            for i in range(len(piece)):
                while j < len(piece) and d[j] - d[i] < metres:
                    j += 1
                if j == len(piece):
                    break
                span = d[j] - d[j - 1]  # the end lands between strokes j-1 and j: interpolated
                frac = (d[i] + metres - d[j - 1]) / span if span else 1.0
                secs = t[j - 1] + frac * (t[j] - t[j - 1]) - t[i]
                if best is None or secs < best:
                    best = secs
            if best is not None:
                key = str(metres)
                if key not in out["time_s"] or best < out["time_s"][key]:
                    out["time_s"][key] = round(best, 1)
        work = [0.0]  # up to each stroke: each stroke's power held until the next (at most HOLD_MAX_S)
        for k in range(1, len(piece)):
            work.append(work[-1] + piece[k - 1][2] * min(t[k] - t[k - 1], HOLD_MAX_S))
        for secs in BEST_DURATIONS:
            if t[-1] - t[0] < secs:
                continue
            j, best = 0, None
            for i in range(len(piece)):
                while j < len(piece) and t[j] - t[i] < secs:
                    j += 1
                if j == len(piece):
                    break
                avg = (work[j] - work[i]) / (t[j] - t[i])
                if best is None or avg > best:
                    best = avg
            if best is not None:
                key = str(secs)
                if key not in out["power_w"] or best > out["power_w"][key]:
                    out["power_w"][key] = round(best)
    return out


def _unit_curve(curve: list[float], n: int = 24) -> list[float] | None:
    """A force curve scaled to its own peak and resampled to n points."""
    if not curve or len(curve) < 4:
        return None
    peak = max(curve)
    if peak <= 0:
        return None
    m = len(curve)
    out = []
    for k in range(n):
        x = k * (m - 1) / (n - 1)
        i = min(int(x), m - 2)
        f = x - i
        out.append((curve[i] * (1 - f) + curve[i + 1] * f) / peak)
    return out


STEADY_BAND = 0.20  # Easy strokes for steadiness: within 20 % of the row's steady power
STEADY_MIN_PAIRS = 30


def steadiness(rows: list[dict[str, Any]], steady_power_w: float | None) -> float | None:
    """Steadiness of Easy rowing, 0-100: 100 minus the average change from one stroke's curve to the
    next (RMS over the stroke, % of the peak), over Easy strokes after the first minute. The coach's
    consistency measure as one number to follow week to week. None with too few strokes."""
    if not steady_power_w:
        return None
    lo, hi = steady_power_w * (1 - STEADY_BAND), steady_power_w * (1 + STEADY_BAND)
    changes: list[float] = []
    prev: tuple[float, list[float]] | None = None
    for s in rows:
        easy = (s.get("t") or 0) >= 60 and lo <= (s.get("power_w") or 0) <= hi
        curve = _unit_curve(s.get("force_n") or []) if easy else None
        if easy and curve is not None and prev is not None and s["t"] - prev[0] <= HOLD_MAX_S:
            changes.append(
                (sum((a - b) ** 2 for a, b in zip(curve, prev[1], strict=True)) / len(curve)) ** 0.5
            )
        prev = (s["t"], curve) if easy and curve is not None else None
    if len(changes) < STEADY_MIN_PAIRS:
        return None
    return round(100 - 100 * sum(changes) / len(changes), 1)


def _clock(secs: float) -> str:
    if secs < 600:
        m, sec = divmod(round(secs, 1), 60)
        return f"{int(m)}:{sec:04.1f}"
    m, s = divmod(round(secs), 60)
    return f"{m}:{s:02d}" if m < 60 else f"{m // 60}:{m % 60:02d}:{s:02d}"


def new_bests(points: list[dict[str, Any]]) -> list[str]:
    """The bests the latest row set (against every earlier row), as short phrases."""
    rows = [p for p in points if p.get("bests")]
    if len(rows) < 2:
        return []
    last, before = rows[-1], overall_bests(rows[:-1])
    out = []
    for key, v in (last["bests"].get("time_s") or {}).items():
        cur = before["time_s"].get(key)
        if cur is not None and v < cur["value"]:
            if key == "21097":
                out.append(f"half marathon in {_clock(v)}")
            elif key == "42195":
                out.append(f"marathon in {_clock(v)}")
            else:
                out.append(
                    f"{int(key) // 1000} km in {_clock(v)}" if int(key) >= 1000 else f"{key} m in {_clock(v)}"
                )
    for key, v in (last["bests"].get("power_w") or {}).items():
        cur = before["power_w"].get(key)
        if cur is not None and v > cur["value"]:
            out.append(f"{v} W over {int(key) // 60} min")
    return out


def overall_bests(points: list[dict[str, Any]]) -> dict[str, Any]:
    """The best of each across sessions, with the session that set it."""
    out: dict[str, Any] = {"time_s": {}, "power_w": {}, "steadiness": None}
    for p in points:
        b = p.get("bests") or {}
        for key, v in (b.get("time_s") or {}).items():
            cur = out["time_s"].get(key)
            if cur is None or v < cur["value"]:
                out["time_s"][key] = {"value": v, "id": p["id"], "started_at": p["started_at"]}
        for key, v in (b.get("power_w") or {}).items():
            cur = out["power_w"].get(key)
            if cur is None or v > cur["value"]:
                out["power_w"][key] = {"value": v, "id": p["id"], "started_at": p["started_at"]}
        st = p.get("steadiness")
        if st is not None and (out["steadiness"] is None or st > out["steadiness"]["value"]):
            out["steadiness"] = {"value": st, "id": p["id"], "started_at": p["started_at"]}
    return out

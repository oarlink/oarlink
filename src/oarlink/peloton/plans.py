# SPDX-License-Identifier: GPL-3.0-only
"""Peloton's row classes, ranked by their class plans, for the coach page's Classes view.

Ported from SmartRowBridge (GPL-3.0) tools/peloton_plans.py: downloading the rowing catalogue and each
class's details (Peloton's unofficial members API, with your own sign-in, one request a second), your
workout history (which classes you took, when), reading a class plan (the pace levels the instructor
calls, minute by minute), and the index the Classes view reads: per class its plan ("skyline"), the
time at each level, the longest block, Max sprints, an intensity worked out from the plan (each minute
weighted by its level, as cycling's intensity factor) and the load, the class type, whether you took
it (linked to Oarlink's own session of that row) or bookmarked it. Left out: SmartRowBridge's
frequency report and its drill and outline reports (CSV files for the developer).

Keep the data for yourself: it is Peloton's.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from . import auth

log = logging.getLogger(__name__)

API = "https://api.onepeloton.com"
ROW_DISCIPLINES = ("caesar", "rowing")  # Peloton's internal name for the Row is "caesar"
# The Row's pace intensities as Peloton numbers them (Recovery is -1, Easy 0), used when a reply
# doesn't name them itself.
PELOTON_LEVELS = {-1: "Recovery", 0: "Easy", 1: "Moderate", 2: "Challenging", 3: "Max"}
LEVEL_CODES = {name: code for code, name in PELOTON_LEVELS.items()}
CLASS_LENGTHS = (60, 45, 30, 20)


class Refused(Exception):
    """Peloton refused the sign-in (401/403)."""


class GaveUp(Exception):
    """Peloton didn't answer after several tries."""


def _key(value: Any) -> str:
    """One spelling per level: -1, -1.0 and "-1" are all "-1"."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(f)) if f.is_integer() else str(f)


# ------------------------------------------------------------------ download


class Client:
    """Peloton's members API, gently: one request a second, a few tries on 429 and server errors."""

    def __init__(
        self,
        token: str,
        delay: float = 1.0,
        opener: Callable[..., Any] = urllib.request.urlopen,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.headers = {
            "User-Agent": "oarlink-peloton/1 (personal use)",
            "Peloton-Platform": "web",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        }
        self.delay, self.last = delay, 0.0
        self.opener, self.sleep = opener, sleep

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        wait = self.delay - (time.monotonic() - self.last)
        if wait > 0:
            self.sleep(wait)
        url = f"{API}{path}" + (f"?{urllib.parse.urlencode(params, doseq=True)}" if params else "")
        for attempt in range(4):
            self.last = time.monotonic()
            try:
                with self.opener(urllib.request.Request(url, headers=self.headers), timeout=30) as r:
                    reply: dict[str, Any] = json.loads(r.read().decode("utf-8"))
                    return reply
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    raise Refused(f"Peloton refused the request (HTTP {exc.code})") from None
                if exc.code == 429 or exc.code >= 500:
                    self.sleep(10 * (attempt + 1))
                    continue
                raise
            except urllib.error.URLError:
                self.sleep(5 * (attempt + 1))
        raise GaveUp(f"Gave up on {path} after several tries")


def signed_in(auth_path: Path, delay: float = 1.0) -> Client:
    """A client with the saved sign-in (auth.SignInNeeded when there is none, or Peloton refuses it)."""
    return Client(auth.access_token(auth_path), delay)


def list_rows(client: Client, limit: int = 50) -> list[dict[str, Any]]:
    """Every rowing class in the library (newest first)."""
    for category in ROW_DISCIPLINES:
        out: list[dict[str, Any]] = []
        page = 0
        while True:
            reply = client.get(
                "/api/v2/ride/archived",
                browse_category=category,
                content_format="audio,video",
                limit=limit,
                page=page,
                sort_by="original_air_time",
                desc="true",
            )
            data = reply.get("data") or []
            out += [r for r in data if r.get("fitness_discipline") in ROW_DISCIPLINES]
            page += 1
            if not data or page >= (reply.get("page_count") or 0):
                break
        if out:
            return out
    return []


def class_minutes(ride: dict[str, Any]) -> int:
    return round((ride.get("duration") or 0) / 60)


def fetch(
    client: Client,
    cache: Path,
    minutes: tuple[int, ...] | list[int] | None = None,
    refresh: bool = False,
    drills: bool = False,
    title: str | None = None,
    most: int | None = None,
) -> int:
    """The catalogue, then the details of each class not in the cache yet, longest classes first.
    Resumable: classes already cached are skipped. Returns how many were downloaded."""
    (cache / "classes").mkdir(parents=True, exist_ok=True)
    listing = cache / "catalogue.json"
    if listing.exists() and not refresh:
        rides = _read_json(listing, [])
    else:
        rides = list_rows(client)
        if not rides:
            raise GaveUp("No rowing classes came back")
        _write(listing, rides)
    if drills:
        rides = [r for r in rides if drill_match(r)]
    if title:
        rides = [r for r in rides if title.lower() in (r.get("title") or "").lower()]
    lengths = Counter(class_minutes(r) for r in rides)
    wanted = set(minutes) if minutes else set(lengths)
    done = 0
    for length in sorted(wanted, reverse=True):
        todo = [
            r
            for r in rides
            if class_minutes(r) == length and not (cache / "classes" / f"{r['id']}.json").exists()
        ]
        if most is not None:
            todo = todo[:most]
        if todo:
            log.info("Peloton: %d %d-minute classes to download", len(todo), length)
        for ride in todo:
            details = client.get(f"/api/ride/{ride['id']}/details")
            _write(cache / "classes" / f"{ride['id']}.json", details)
            done += 1
    return done


def fetch_history(client: Client, cache: Path, full: bool = False) -> int:
    """Your own workouts (which class, when), for "taken before" on the Classes view: saved as
    history.json, [{"ride": class id, "start": epoch s}], newest first."""
    me = client.get("/api/me")
    user = me.get("id")
    if not user:
        raise GaveUp("Peloton didn't say who you are (no id in /api/me)")
    # Newest first: once a page reaches workouts already saved, the rest are saved too (a few requests
    # after a row instead of the whole history). full=True reads it all again.
    known: list[dict[str, Any]] = [] if full else _read_json(cache / "history.json", [])
    seen = {(k["ride"], k["start"]) for k in known}
    out: list[dict[str, Any]] = []
    page, overlap = 0, False
    while True:
        reply = client.get(
            f"/api/user/{user}/workouts", joins="ride", limit=100, page=page, sort_by="-created"
        )
        for w in reply.get("data") or []:
            ride = (w.get("ride") or {}).get("id") or w.get("ride_id")
            start = w.get("start_time") or w.get("created_at")
            if ride and start:
                if (ride, int(start)) in seen:
                    overlap = True
                else:
                    out.append({"ride": ride, "start": int(start)})
        page += 1
        if overlap or page >= (reply.get("page_count") or 0) or not reply.get("data"):
            break
    merged = sorted(out + (known if overlap else []), key=lambda k: -int(k["start"]))
    cache.mkdir(parents=True, exist_ok=True)
    _write(cache / "history.json", merged)
    return len(merged)


# ------------------------------------------------------------------ reading a class plan


def _target_lists(obj: Any) -> Iterator[list[dict[str, Any]]]:
    """Every list of {offsets: {start, end}, metrics: [...]} in a reply, wherever it sits."""
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _target_lists(v)
    elif isinstance(obj, list):
        if obj and all(
            isinstance(x, dict) and isinstance(x.get("offsets"), dict) and "metrics" in x for x in obj
        ):
            yield obj
        for v in obj:
            yield from _target_lists(v)


def _intensity_names(details: dict[str, Any]) -> dict[str, str]:
    """{value: name} if the reply names its intensities (any list of {value/slug, display_name/name})."""
    names: dict[str, str] = {}

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                if "intensit" in k.lower() and isinstance(v, list):
                    for x in v:
                        if isinstance(x, dict):
                            key = x.get("value", x.get("slug", x.get("id")))
                            name = x.get("display_name") or x.get("name")
                            if key is not None and name:
                                names[_key(key)] = str(name)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(details)
    return names


def plan(details: dict[str, Any], levels: dict[int, str] | None = None) -> list[tuple[int, int, str]]:
    """The class's intensity targets as continuous intervals: [(start s, length s, intensity)].
    Back-to-back segments at the same intensity are one interval (as the app's plan reads)."""
    lists = list(_target_lists(details))
    if not lists:
        return []
    found = _intensity_names(details)
    named = {_key(k): v for k, v in (levels or {}).items()}
    segs: list[list[Any]] = []
    for t in max(lists, key=len):
        metric = None
        for m in t.get("metrics") or []:
            n = str(m.get("name", "")).lower()
            if "intensity" in n and (metric is None or "pace" in n):
                metric = m
        if metric is None:
            continue
        lo, hi = metric.get("lower"), metric.get("upper")
        value = _key(lo) if lo == hi or hi is None else f"{_key(lo)} to {_key(hi)}"
        label = found.get(value) or named.get(value)
        start, end = int(t["offsets"].get("start", 0)), int(t["offsets"].get("end", 0))
        if end > start:
            segs.append([start, end, label or str(value)])
    segs.sort()
    merged: list[list[Any]] = []
    for s in segs:
        if merged and merged[-1][2] == s[2] and s[0] - merged[-1][1] <= 1:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return [(a, b - a, label) for a, b, label in merged]


def rate_targets(details: dict[str, Any]) -> list[tuple[int, int, int, int]]:
    """Peloton's stroke-rate target through the class: [(start s, end s, lower spm, upper spm)]."""
    lists = list(_target_lists(details))
    if not lists:
        return []
    out = []
    for t in max(lists, key=len):
        for m in t.get("metrics") or []:
            if "stroke_rate" in str(m.get("name", "")).lower() and m.get("lower") is not None:
                lo, hi = m.get("lower"), m.get("upper", m.get("lower"))
                start, end = int(t["offsets"].get("start", 0)), int(t["offsets"].get("end", 0))
                if end > start:
                    out.append((start, end, round(lo), round(hi if hi is not None else lo)))
    return sorted(out)


def block_rate(rates: list[tuple[int, int, int, int]], start: int, length: int) -> list[int] | None:
    """The stroke-rate range covering most of a block, [lower, upper]; None when the class has none."""
    spent: dict[tuple[int, int], int] = defaultdict(int)
    for a, b, lo, hi in rates:
        overlap = min(b, start + length) - max(a, start)
        if overlap > 0:
            spent[(lo, hi)] += overlap
    if not spent:
        return None
    (lo, hi), _ = max(spent.items(), key=lambda item: item[1])
    return [lo, hi]


# ------------------------------------------------------------------ drill and technique classes

DRILL_WORDS = re.compile(
    r"\b(drills?|technique|form|beginners?|learn(ing)?( to row)?|fundamentals|foundations?|basics|intro"
    r"|introduction|skills?|how to row|sequenc(e|ing)|stroke mechanics|pick drill)\b",
    re.I,
)


def drill_match(ride: dict[str, Any]) -> str:
    """ "title" when a drill word is in the class's title, "description" when only in its description."""
    if DRILL_WORDS.search(ride.get("title") or ""):
        return "title"
    if DRILL_WORDS.search(ride.get("description") or ""):
        return "description"
    return ""


def class_segments(details: dict[str, Any]) -> list[dict[str, Any]]:
    """The class's own outline: each part with its name and Peloton's drill flag, in class seconds."""
    ride = details.get("ride") or {}
    start = int(ride.get("pedaling_start_offset") or 0)
    out = []
    for seg in (details.get("segments") or {}).get("segment_list") or []:
        subs = seg.get("subsegments_v2") or [
            {
                "offset": seg.get("start_time_offset"),
                "length": seg.get("length"),
                "display_name": seg.get("name"),
            }
        ]
        for sub in subs:
            out.append(
                {
                    "segment": seg.get("name") or "",
                    "drill": bool(seg.get("is_drill")),
                    "start_s": start + int(sub.get("offset") or 0),
                    "length_s": int(sub.get("length") or 0),
                    "name": sub.get("display_name") or "",
                }
            )
    return out


def drill_blocks(details: dict[str, Any]) -> list[list[int]]:
    """[start s, length s] of each stretch the class outline flags as a drill (neighbouring parts joined)."""
    out: list[list[int]] = []
    for s in class_segments(details):
        if not s["drill"] or s["length_s"] <= 0:
            continue
        if out and s["start_s"] <= out[-1][0] + out[-1][1]:
            out[-1][1] = max(out[-1][1], s["start_s"] + s["length_s"] - out[-1][0])
        else:
            out.append([s["start_s"], s["length_s"]])
    return out


# ------------------------------------------------------------------ the index for the Classes view

# How hard a minute at each level is, for the ranking: about each band's middle as a share of the middle
# of Challenging (Recovery and stretches with no target count as easy-ish). Root-mean-square over the
# class, as cycling's intensity factor weights hard minutes more than easy ones.
LEVEL_WEIGHT = {-1: 0.45, 0: 0.55, 1: 0.78, 2: 1.0, 3: 1.3}
NO_TARGET_WEIGHT = 0.45
INDEX_MIN_MINUTES = 20
# Drill classes come first: "Form & Drills Row: The Drive" is a drill class whatever else its title says.
DRILL_GROUP = "Form & drills"
# Form Fixer is a full workout with two instructors correcting form as you row, not a drill class.
# Stroke Rate Rows hold one rate for the class ("15 min Stroke Rate Row: 24 SPM").
RATE_GROUP = "Stroke rate"
GROUPS = [
    ("Form fixer", ("form fixer",)),
    (RATE_GROUP, ("stroke rate",)),
    (DRILL_GROUP, ("form & drills", "form and drills", "intro to form", "drill", "technique")),
    ("Endurance", ("endurance",)),
    ("Intervals", ("interval",)),
    ("HIIT & Tabata", ("hiit", "tabata")),
    ("Beginner", ("beginner", "form", "learn")),
    ("Warm-up & cool-down", ("warm up", "warm-up", "cool down", "cool-down")),
]
STROKE_PARTS = ("Recovery", "Catch", "Drive", "Finish")
DRILL_MIN_MINUTES = 5  # drill and stroke-rate classes are kept from this length (most are 10-15 min)
SHORT_GROUPS = (DRILL_GROUP, RATE_GROUP)
SESSION_MATCH_S = 20 * 60  # a Peloton workout and an Oarlink session starting this close are the same row


def class_group(title: str) -> str:
    t = title.lower()
    return next((g for g, words in GROUPS if any(w in t for w in words)), "Music & themes")


def class_spm(title: str) -> int | None:
    """The rate a Stroke Rate Row holds, from its title ("...: 24 SPM")."""
    m = re.search(r"(\d{2})\s*spm\b", title, re.I)
    return int(m.group(1)) if m else None


def stroke_part(title: str) -> str:
    """ "Recovery", "Catch", "Drive" or "Finish" when a drill class's title names one, else "Whole stroke"."""
    tail = title.split(":", 1)[-1] if ":" in title else ""
    m = re.search(r"\b(" + "|".join(STROKE_PARTS) + r")\b", tail, re.I)
    return m.group(1).capitalize() if m else "Whole stroke"


def index_entry(class_id: str, details: dict[str, Any]) -> dict[str, Any] | None:
    """One class for the Classes view: its plan as [start s, length s, level code, spm range], time at
    each level, longest block, Max sprints, and the intensity and load computed from the plan."""
    ride = details.get("ride") or {}
    intervals = plan(details, PELOTON_LEVELS)
    if not intervals:
        return None
    length = int(ride.get("duration") or 0) or max(a + b for a, b, _ in intervals)
    rates = rate_targets(details)
    steps = [
        [a, b, LEVEL_CODES[lbl], block_rate(rates, a, b)] for a, b, lbl in intervals if lbl in LEVEL_CODES
    ]
    totals: dict[int, int] = defaultdict(int)
    longest: dict[int, int] = defaultdict(int)
    for _start, b, lbl in intervals:
        if lbl in LEVEL_CODES:
            code = LEVEL_CODES[lbl]
            totals[code] += b
            longest[code] = max(longest[code], b)
    none = max(0, length - sum(totals.values()))
    work = sum(LEVEL_WEIGHT[c] ** 2 * t for c, t in totals.items()) + NO_TARGET_WEIGHT**2 * none
    score = (work / length) ** 0.5 if length else 0.0
    title = str(ride.get("title", ""))
    group = class_group(title)
    rating = ride.get("difficulty_rating_avg")
    blocks = drill_blocks(details)
    # The rowing part of the class video (class seconds count from the video's start, intro included).
    a, b = int(ride.get("pedaling_start_offset") or 0), int(ride.get("pedaling_end_offset") or 0)
    entry: dict[str, Any] = {
        "id": class_id,
        "t": title,
        "i": (ride.get("instructor") or {}).get("name") or "",
        "d": int(ride.get("original_air_time") or 0),
        "m": class_minutes(ride),
        "len": length,
        "k": re.sub(r"^\d+ min ", "", title),
        "g": group,
    }
    if group == DRILL_GROUP:
        entry["fp"] = stroke_part(title)
    if blocks:
        entry["dr"] = blocks
    if group == RATE_GROUP and class_spm(title):
        entry["spm"] = class_spm(title)
    if 0 <= a < b:
        entry["w"] = [a, b]
    entry.update(
        {
            "r": round(rating, 1) if rating else None,
            "rn": ride.get("difficulty_rating_count") or 0,
            "p": steps,
            "s": {str(c): t for c, t in totals.items()},
            "none": none,
            "b": {str(c): t for c, t in longest.items()},
            "x": sum(1 for _, _, lbl in intervals if lbl == "Max"),
            "if": round(score, 3),
            "load": round(score**2 * length / 3600 * 100),
        }
    )
    return entry


def oarlink_sessions(directory: Path | None) -> list[tuple[int, str]]:
    """(start epoch, session id) of Oarlink's saved sessions."""
    from ..recording import list_ids

    if directory is None or not Path(directory).is_dir():
        return []
    out = []
    for sid in list_ids(Path(directory)):
        rec = _read_json(Path(directory) / f"{sid}.json", {})
        if rec.get("started_at"):
            out.append((int(rec["started_at"]), str(rec.get("id") or sid)))
    return out


def build_index(
    cache: Path, sessions_dir: Path | None = None, min_minutes: int = INDEX_MIN_MINUTES
) -> list[dict[str, Any]]:
    """Every class with a plan, plus what Peloton knows about you and it: bookmarked ("fav"), how often
    you've taken it ("n"), and when ("taken": [start, Oarlink session id or None], newest first)."""
    catalogue = {r.get("id"): r for r in _read_json(cache / "catalogue.json", [])}
    taken: dict[str, list[int]] = defaultdict(list)
    for w in _read_json(cache / "history.json", []):
        taken[w["ride"]].append(int(w["start"]))
    rows = oarlink_sessions(sessions_dir)
    out = []
    for f in sorted((cache / "classes").glob("*.json")):
        details = _read_json(f, {})
        ride = details.get("ride") or {}
        short = DRILL_MIN_MINUTES if class_group(ride.get("title", "")) in SHORT_GROUPS else min_minutes
        if class_minutes(ride) < min(min_minutes, short):
            continue
        entry = index_entry(f.stem, details)
        if not entry:
            continue
        listed = catalogue.get(f.stem) or {}
        when = sorted(taken.get(f.stem, []), reverse=True)
        entry["fav"] = bool(listed.get("is_favorite"))
        entry["n"] = max(len(when), int(listed.get("total_user_workouts") or 0))
        entry["taken"] = [
            [
                t,
                min(
                    ((abs(t - s), sid) for s, sid in rows if abs(t - s) <= SESSION_MATCH_S), default=(0, None)
                )[1],
            ]
            for t in when
        ]
        out.append(entry)
    return out


def write_index(entries: list[dict[str, Any]], path: Path) -> None:
    _write(path, {"generated": int(time.time()), "classes": entries}, compact=True)


# ------------------------------------------------------------------ keeping it current

SYNC = "sync.json"  # beside the index: when the classes and your history were last updated, or why not
AFTER_ROW_WAIT_S = 600  # a row counts as finished when its session file is this old (Peloton has it by then)


def _newest_session(sessions_dir: Path) -> float:
    from ..recording import list_ids

    times = [(sessions_dir / f"{sid}.json").stat().st_mtime for sid in list_ids(sessions_dir)]
    return max(times, default=0.0)


def history_due(cache: Path, sessions_dir: Path, now: float) -> bool:
    """A row has finished since your history was last downloaded."""
    if not sessions_dir.is_dir():
        return False
    newest = _newest_session(sessions_dir)
    if not newest or now - newest < AFTER_ROW_WAIT_S:
        return False
    hist = cache / "history.json"
    return not hist.exists() or hist.stat().st_mtime < newest


def read_sync(index_path: Path) -> dict[str, Any]:
    data = _read_json(index_path.with_name(SYNC), {})
    return data if isinstance(data, dict) else {}


def write_sync(index_path: Path, **fields: Any) -> dict[str, Any]:
    """Merge fields into sync.json beside the index (the Classes view shows it); returns the result."""
    data = read_sync(index_path)
    data.update(fields)
    try:
        _write(index_path.with_name(SYNC), data)
    except OSError as exc:
        log.warning("Couldn't write %s: %s", index_path.with_name(SYNC), exc)
    return data


def refresh(
    auth_path: Path,
    cache: Path,
    index_path: Path,
    sessions_dir: Path | None,
    weekly: bool,
    now: float | None = None,
    client: Client | None = None,
) -> str:
    """Unattended: weekly, new classes, your whole history and the index; after a row, your history and
    the index. Uses the saved sign-in only; when Peloton refuses it, says so on the Classes view and
    stops trying until the sign-in is set up again. Returns what it did."""
    now = time.time() if now is None else now
    if not auth_path.exists():
        return "no saved sign-in"
    state = read_sync(index_path)
    if state.get("ok") is False and state.get("auth_mtime") == auth_path.stat().st_mtime:
        return "waiting for a new sign-in"
    if not weekly and (sessions_dir is None or not history_due(cache, sessions_dir, now)):
        return "nothing new"
    try:
        client = client or signed_in(auth_path)
        if weekly:
            fetch(client, cache, minutes=[m for m in CLASS_LENGTHS if m >= INDEX_MIN_MINUTES], refresh=True)
        fetch_history(client, cache, full=weekly)  # weekly: all of it, in case a workout was removed
    except (auth.SignInNeeded, Refused) as exc:
        write_sync(index_path, ok=False, at=int(now), message=str(exc), auth_mtime=auth_path.stat().st_mtime)
        return f"sign-in refused: {exc}"
    except (GaveUp, urllib.error.URLError, OSError, ValueError) as exc:  # offline: try again next time
        write_sync(index_path, at=int(now), last_error=str(exc))
        return f"couldn't update: {exc}"
    write_index(build_index(cache, sessions_dir), index_path)
    fields: dict[str, Any] = {
        "ok": True,
        "at": int(now),
        "message": "",
        "last_error": "",
        "history_at": int(now),
    }
    if weekly:
        fields["classes_at"] = int(now)
    write_sync(index_path, **fields)
    return "updated"


# ------------------------------------------------------------------ files


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data: Any, compact: bool = False) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, separators=(",", ":")) if compact else json.dumps(data)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)

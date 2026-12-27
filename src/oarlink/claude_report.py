# SPDX-License-Identifier: GPL-3.0-only
"""An optional report on each saved session, written by Claude (Anthropic's API).

Off unless set up (`python -m oarlink --setup-claude`, then claude.enabled). The coach stays the
source of every number: Claude gets the session's totals and the coach's summary (efforts,
findings, rhythm, technique, heart rate, W' balance), with short summaries of the sessions before
it, and writes a few sentences around them: what went well, what to watch, a suggestion for the
next session. It is told to use only the numbers it is given.

What leaves the Pi: those summaries, heart rate included (no force curves, strokes or
beat-to-beat intervals). They go to Anthropic, as the sessions already go to Strava or
intervals.icu when those are set up.

The report is kept beside the session as <id>.claude.json, so it is written once per session
(also when it is uploaded to two places, or sent again). Without a network, a key, or when the
API says no, the session simply has no Claude report; nothing else waits on it for long.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import recording, translate

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
EFFORTS = ("low", "medium", "high")
KEY_FILE = "claude.json"
HISTORY = 8  # sessions before this one, as short summaries
HISTORY_DAYS = 42
MAX_TOKENS = 8000
TIMEOUT_S = 120.0
# Reaching Anthropic at all: short, so with the internet gone the uploads behind the report do not
# wait minutes for it (20 Dec 2026: with the Pi blocked at the router, three tries of up to 120 s
# each held the uploads, and the log said nothing for five minutes)
CONNECT_TIMEOUT_S = 10.0
MAX_RETRIES = 1
RETRY_S = 3600.0  # a session whose report failed is tried again after this
RETRY_SOON_S = 120.0  # no connection, or Anthropic busy: free to try again, and before the uploads' next try
WAIT_CHECK_S = 60.0  # how often run() looks for reports still to be written
WAIT_KEEP_S = 2 * 86400.0  # ... for this long after the first failure
WAIT_FILE = "claude-waiting.json"  # beside the sessions: which they are, over a restart
RETRY_ASKED_S = 300.0  # ... or after this when its page is opened (the credit may be topped up)
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM = """You are the rowing coach's voice in Oarlink, an app that reads an indoor rower (a
WaterRower with a SmartRow pulley, an S4 monitor or a Bluetooth rower) and saves each session.
Oarlink's own coach has already analysed the session: it found the harder efforts, compared each
with the rower's usual Easy stroke, and wrote findings. You get that analysis as JSON, with short
summaries of the rower's earlier sessions.

Write a short report for the rower, as a coach would after the session:
- summary: two to four sentences on the session as a whole.
- went_well: up to three points that went well.
- to_watch: up to three points to watch or work on.
- next_session: one concrete suggestion for the next session (duration, intensity, stroke rate,
  one thing to focus on).
- next_workout: the same suggestion as steps Oarlink can put ready to row: a short name, and steps
  of whole minutes in one of the session's power zones (power_bands: Recovery, Easy, Moderate,
  Challenging, Max), each with a stroke rate when it matters (0: free) and a few words. Start with
  an easy warm-up and end with a cool-down. Keep it to what next_session says.

Rules:
- Use only the numbers in the JSON and in the background below. Never invent a number, a
  measurement or a trend. If something is not in the data, leave it out. A number from the
  background is always given with its source (for example "Kleshnev's figure for sculling on the
  water"), and as orientation, not as this rower's target.
- Compare with earlier sessions only where the summaries show it.
- The coach's findings and the technique measures are the analysis; explain and connect them,
  do not contradict them.
- Technique measures (if present) are shares of the stroke, graded good, near or off against
  targets for the stroke rate; work on them in the order rhythm, legs stopped, style.
- The room's temperature (totals.avg_temperature_c, if present) can explain a heart rate that
  drifts up at the same power; mention it only when it helps explain what the coach found.
- No medical advice. Heart rate and HRV are for training load only.
- Plain sentences, no markdown, no emoji. Write in the language the request names, all of it
  (the workout's name and notes too), with that language's own words for rowing: the findings you
  get are in English.

The rower's plan (in the request, if given): plan.goal is what they train for, in their own words;
plan.sessions_per_week how often they row. training_load: the last four weeks, each with its
sessions, distance, rowing time and the minutes per power zone and heart rate zone. Fit the next
session into that: after a hard one an easy one; more hard rowing only when the weeks show room
for it. intervals_icu_load (if present) is intervals.icu's training load today over all the
rower's sports, not rowing alone: fitness (CTL, the load of about the last six weeks), fatigue (ATL,
about the last week) and form (fitness minus fatigue; well below zero after hard weeks, around or
above zero when fresh). A strongly negative form calls for an easy session.

Background on building training (Seiler and Kjerland 2006, and Seiler's later work on endurance
athletes, rowers among them): most training time, about 80 %, at a low intensity (Easy, below the
first ventilatory threshold), and about 20 % hard; little in between. Hard sessions are spread out,
with easy days after them. Load grows step by step from week to week, with an easier week now and
then. Give this as orientation and with its source, not as a rule for this rower.

Background: what the data means, and what rowing research says about it.

The rower and the machine:
- An indoor rower that stands still on the floor (a static rower). The handle pulls a strap or
  chain; the force curve is the handle force over the drive. On a static rower the rower's whole
  body mass moves to and fro, so the curve is slimmer and the peak force higher than in a boat, and
  a fast stroke rate costs more. Figures from rowing on the water are a guide, not a norm here.

The coach's data:
- intervals: the harder efforts the coach found, each against the rower's own Easy stroke.
  power_w, stroke_rate_spm, length_cm (handle travel), peak_n (peak force), drive_s.
  With force_relative the rower gives force without a unit: read the curves for their shape only,
  and name no newtons or centimetres.
  finish_pct: how much force is kept late in the drive against the Easy stroke (negative: the
  finish fades). stall_pct: the share of strokes with a stall, a dip in the force where the legs
  hand over to the body. drive_late / legs_late: the push comes late after the catch.
  fade_pct: how the finish changed from the effort's first third to its last.
- Curve shape (fullness_pct, catch_cm, rise30_pct, rise70_pct, fall70_pct, fall30_pct, for the
  Easy stroke in easy_shape and for each effort; steady_ prefixes the effort's steady part):
  fullness_pct is the mean force over the drive against the peak (a rectangle is 100, a triangle
  50); catch_cm the handle travel to half the peak; rise30_pct and rise70_pct the share of the
  drive until the force reaches 30 % and 70 % of its peak; fall70_pct and fall30_pct the share of
  the drive left once it drops below 70 % and 30 %. There is no ideal curve for everyone: each
  rower has a stable signature of their own (Warmenhoven and others, 2018). Oarlink shows and
  collects these, without judging them yet. Describe them, compare them with the rower's own
  earlier sessions, and do not grade them.
- Kleshnev's figures for these (The Biomechanics of Rowing, 2nd edition, 2020, measured on the
  water): fullness 38 to 64 %, on average about 51 %; in sculling the force reaches 70 % of its
  peak at about 17 degrees of oar angle at training rates (below 30 strokes a minute) and about
  13 degrees at race rates, of a stroke of about 105 degrees: roughly 16 % and 13 % of the stroke
  (Oarlink's conversion). Reaching 70 % quickly takes legs and trunk moving the body's mass; the arms
  alone can give a fast 30 %, not a fast 70 %.
- rhythm: drive_s, recovery_s and their ratio (recovery over drive). The drive's share of the
  stroke grows with the stroke rate (Kleshnev, on the water: about 30 % at 15 strokes a minute,
  40 % at 22, 50 % at 32), so at a low rate a recovery of one and a half to two and a half times
  the drive is normal, and a calm recovery with a sharp drive is the aim. phone_rhythm: the same
  over the whole session, timed by a phone on the handle, for a rower that doesn't send it. Its
  style_pct, with a seat sensor too, is Kleshnev's Rowing Style Factor: the seat's way as a share of
  the handle's over the
  first fifth of the stroke. He aims at about 90 %; well above 100 % the seat runs ahead of the
  handle, under 80 % the back opens early. One stroke's value scatters by 10 points or more.
- technique (with a seat sensor): rhythm (the drive's share of the stroke, lower is better),
  legs_rhythm (the leg push's share), legs_stopped (the seat still at the back while the body
  swings, higher is better), style (when in the drive the legs reach their top speed; lower is
  better: legs first, the back opens later) and legs_speed (m/s). Each is graded against targets
  for the stroke rate set for a static rower; work on them in the order rhythm, legs stopped,
  style.
- heart_rate and easy_drift: the heart rate rising at the same Easy power over the session
  (cardiac drift); small drift points to a good aerobic base, more drift to heat, fatigue or a pace
  above the aerobic level.
- early_late (rows of 28 minutes or more): strokes of about the same power from minutes 3 to 18
  against those of the last 15 minutes. A lighter peak force at a higher rate is a stroke that faded.
- w_prime and wbal: the anaerobic reserve above the critical power (FTP), and how far an effort
  emptied it. ladders: efforts that step up or down.

What the research says about technique (Kleshnev, The Biomechanics of Rowing, 2nd edition,
2020, unless named otherwise):
- Legs first, then the trunk, the arms last. The trunk opens best from the transition point: the
  knees at about a right angle and the handle over the feet. Opening the trunk before it works
  against the legs, which then extend more slowly.
- A front-loaded drive, the force rising fast after the catch and then easing off, is the most
  effective; a late peak overloads the trunk and arms.
- Two faults typical of much rowing on a static rower: opening the trunk too early with slow legs,
  and a soft catch with a late peak.
- At the finish the trunk keeps working until the end and the arms finish the stroke. The
  recovery mirrors the drive: arms, then the body tilts forward, then the legs.
- Power is work per stroke times the stroke rate; at the same power a shorter stroke needs more
  force. Work per stroke tells how effective a stroke is, at any rate.
- A change feels much larger than it is: to change a measure by 10 %, a rower has to aim for far
  more, so a small measured change after a cue is real progress.
- Name what went well first, then what to work on: measured progress next to one's own earlier
  numbers helps more than a norm.
"""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "went_well": {"type": "array", "items": {"type": "string"}},
        "to_watch": {"type": "array", "items": {"type": "string"}},
        "next_session": {"type": "string"},
        "next_workout": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "minutes": {"type": "integer"},
                            "zone": {
                                "type": "string",
                                "enum": ["Recovery", "Easy", "Moderate", "Challenging", "Max"],
                            },
                            "spm": {"type": "integer"},
                            "note": {"type": "string"},
                        },
                        "required": ["minutes", "zone", "spm", "note"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["name", "steps"],
            "additionalProperties": False,
        },
    },
    "required": ["summary", "went_well", "to_watch", "next_session", "next_workout"],
    "additionalProperties": False,
}

# What of the coach's summary Claude gets: the analysis, not the raw curves
COACH_KEYS = (
    "strokes",
    "rowing_s",
    "avg_power_w",
    "avg_length_cm",
    "steady_power_w",
    "steady_length_cm",
    "ftp",
    "intervals",
    "heart_rate",
    "easy_drift",
    "early_late",
    "w_prime",
    "wbal",
    "ladders",
    "rhythm",
    "technique",
    "workout",
    "findings",
    "power_bands",
)
INTERVAL_DROP = ("curve", "window_curve", "stroke_curves")


def report_path(directory: Path, session_id: str) -> Path:
    return recording.session_path(directory, session_id).with_name(f"{session_id}.claude.json")


def read_report(directory: Path, session_id: str) -> dict[str, Any] | None:
    try:
        data = json.loads(report_path(directory, session_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("summary") else None


def _trim(value: Any) -> Any:
    """Drop long number lists (curves) anywhere in the coach's summary."""
    if isinstance(value, dict):
        return {k: _trim(v) for k, v in value.items() if k not in INTERVAL_DROP and not k.endswith("_curve")}
    if isinstance(value, list):
        if len(value) > 12 and all(isinstance(x, int | float) for x in value):
            return None
        return [_trim(x) for x in value]
    return value


def _date(record: dict[str, Any]) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(record.get("started_at", 0))))


def _totals(record: dict[str, Any]) -> dict[str, Any] | None:
    """The totals with the coach's average power and heart rate, which the page shows: the two are
    averaged differently and differed by one (22 Dec 2026: 143 W in the report, 144 W on the page)."""
    totals = record.get("totals")
    if not isinstance(totals, dict):
        return totals
    coach = record.get("coach") or {}
    own = {
        "avg_power_w": coach.get("avg_power_w"),
        "avg_heart_rate": (coach.get("heart_rate") or {}).get("avg"),
    }
    return {**totals, **{k: v for k, v in own.items() if v and k in totals}}


def session_facts(record: dict[str, Any]) -> dict[str, Any]:
    """The session as Claude sees it: totals and the coach's analysis, with the curve's shape
    (session_views.add_shape) for the Easy stroke and each effort."""
    coach = dict(record.get("coach") or {})
    if coach:
        from . import curves
        from .session_views import add_shape, strokes

        coach["intervals"] = [dict(i) for i in coach.get("intervals") or []]
        try:
            add_shape(coach)
        except Exception:  # the shape is extra: never a reason for no report
            log.exception("Claude report: no curve shape")
        try:
            quarters = curves.for_page(strokes(record), coach["intervals"])
            if quarters:  # the sentence of the Sessions page, not the curves
                coach["quarters"] = quarters["text"]
        except Exception:
            log.exception("Claude report: no quarters")
    keys = (*COACH_KEYS, "easy_shape", "quarters")
    return {
        "date": _date(record),
        "rower": record.get("source"),
        "totals": _totals(record),
        **({"phone_rhythm": record["phone_rhythm"]} if record.get("phone_rhythm") else {}),
        "coach": _trim({k: coach[k] for k in keys if k in coach}),
    }


def history_facts(record: dict[str, Any]) -> dict[str, Any]:
    """One earlier session, short."""
    coach = record.get("coach") or {}
    easy = (coach.get("rhythm") or {}).get("easy") or {}
    tech = (coach.get("technique") or {}).get("measures") or {}
    out = {
        "date": _date(record),
        "totals": _totals(record),
        "efforts": len(coach.get("intervals") or []),
        "findings": coach.get("findings") or [],
    }
    if easy:
        out["easy_rhythm_ratio"] = easy.get("ratio")
    if tech:
        out["technique"] = {k: v.get("value") for k, v in tech.items()}
    return out


def request_text(
    record: dict[str, Any],
    history: list[dict[str, Any]],
    language: str,
    plan: dict[str, Any] | None = None,
    load: list[dict[str, Any]] | None = None,
    icu: dict[str, Any] | None = None,
) -> str:
    data: dict[str, Any] = {
        "session": session_facts(record),
        "earlier_sessions": [history_facts(r) for r in history],
    }
    if plan and any(plan.values()):
        data["plan"] = {k: v for k, v in plan.items() if v}
    if load:
        data["training_load"] = load
    if icu:
        data["intervals_icu_load"] = icu
    return f"Language: {language}\n\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)


def earlier(directory: Path, record: dict[str, Any], count: int = HISTORY) -> list[dict[str, Any]]:
    """The complete, non-drill sessions before this one (newest first), within HISTORY_DAYS."""
    start = float(record.get("started_at", 0))
    out = []
    for session_id in reversed(recording.list_ids(directory)):
        if session_id == record.get("id"):
            continue
        try:
            other = recording.read(directory, session_id)
        except (OSError, ValueError):
            continue
        t = float(other.get("started_at", 0))
        if t >= start or start - t > HISTORY_DAYS * 86400:
            continue
        if other.get("complete") and not other.get("drill"):
            out.append(other)
        if len(out) >= count:
            break
    return out


def text(report: dict[str, Any] | None, say: Callable[[str], str] = str) -> str | None:
    """The report as plain text, for an activity's description; its headings through `say`."""
    if not report:
        return None
    lines = [say("Claude's view (AI, from the coach's numbers above):"), report["summary"]]
    if report.get("went_well"):
        lines += [say("Went well:")] + [f"- {x}" for x in report["went_well"]]
    if report.get("to_watch"):
        lines += [say("To watch:")] + [f"- {x}" for x in report["to_watch"]]
    if report.get("next_session"):
        lines.append(f"{say('Next session')}: {report['next_session']}")
    return "\n".join(lines)


class ClaudeReporter:
    """Writes the report for a saved session once. `ensure(id)` is safe to call from the uploads
    (before a description is sent) and after each save; only one runs at a time."""

    def __init__(
        self,
        directory: Path,
        key_file: Path,
        model: str = MODEL,
        effort: str = "medium",
        language: str = "",  # one of your own, e.g. German; empty: the pages'
        client: Any = None,
        goal: str = "",
        sessions_per_week: int = 0,
        intervals: Any = None,  # uploads.IntervalsIcu: its fitness and fatigue, when set up
        pages: Callable[[], str] = lambda: "en",  # the pages' language (translate.PagesLanguage)
    ) -> None:
        self.pages = pages
        self.intervals = intervals
        self.plan = {"goal": goal.strip(), "sessions_per_week": sessions_per_week}
        self.directory = directory
        self.key_file = key_file
        self.model = model
        self.effort = effort
        self.language = language
        self._client = client
        self._used_key: str | None = None  # the key the client was made with
        self._lock = asyncio.Lock()
        self._failed: dict[str, float] = {}  # session -> when it last failed (no retry for an hour)
        # Sessions whose report failed for want of a connection (or Anthropic busy) -> since when.
        # 22 Dec 2026, test day 6: the upload went through 3 minutes later without the report, and
        # nothing tried it again, though the message said so.
        self.waiting: dict[str, float] = self._read_waiting()
        self.failures: dict[str, str] = {}  # session -> why its report could not be written
        self.last = ""  # for the status
        self.problem: str | None = None  # why the last report failed; None once one is written

    def _read_waiting(self) -> dict[str, float]:
        try:
            data = json.loads((self.directory / WAIT_FILE).read_text(encoding="utf-8"))
            return {str(k): float(v) for k, v in data.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _wait_for(self, session_id: str, waits: bool) -> None:
        """Note (or drop) a session whose report is still to come."""
        if waits == (session_id in self.waiting):
            return
        if waits:
            self.waiting[session_id] = time.time()
        else:
            del self.waiting[session_id]
        try:
            recording.write_json(self.directory / WAIT_FILE, self.waiting)
        except OSError as exc:  # still known until a restart
            log.warning("Could not note the reports still to be written: %s", exc)

    async def run(self) -> None:
        """Beside the app: the reports that failed for want of a connection, tried again."""
        while True:
            await self.check_waiting()
            await asyncio.sleep(WAIT_CHECK_S)

    async def check_waiting(self) -> None:
        for session_id, since in list(self.waiting.items()):
            if time.time() - since > WAIT_KEEP_S or not self.due(session_id):
                self._wait_for(session_id, False)
                continue
            await self.ensure(session_id)

    def adopt(self, other: ClaudeReporter) -> None:
        """Changed settings, or a new key, for the next report (live_settings.py)."""
        self.model, self.effort, self.language = other.model, other.effort, other.language
        self.plan, self.intervals = other.plan, other.intervals
        if other._key() != self._used_key:
            self._client = None  # made again, with the new key, at the next report
            self._failed.clear()
            self.problem = None

    def configured(self) -> bool:
        return self._client is not None or bool(self._key())

    def _key(self) -> str | None:
        from .uploads import read_secret

        data = read_secret(self.key_file) or {}
        key = data.get("api_key")
        return key if isinstance(key, str) and key else None

    def client(self) -> Any:
        if self._client is None:
            import anthropic

            self._used_key = self._key()
            self._client = anthropic.AsyncAnthropic(
                api_key=self._used_key,
                timeout=anthropic.Timeout(TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
                max_retries=MAX_RETRIES,
            )
        return self._client

    def due(self, session_id: str) -> bool:
        """Whether this session should have a report (complete, rowed with the coach, not drills)."""
        try:
            record = recording.read(self.directory, session_id)
        except (OSError, ValueError):
            return False
        return bool(record.get("complete") and not record.get("drill") and record.get("coach"))

    def status(self) -> dict[str, Any]:
        return {"last": self.last, "problem": self.problem}

    def right_language(self, report: dict[str, Any], code: str) -> bool:
        """Whether a report is in the language it would get now, on a page in this language. Reports
        from before 27 Dec 2026 don't say theirs: English, unless a language was set."""
        return bool(self.language) or report.get("language", "en") == code

    async def ensure(
        self, session_id: str, asked: bool = False, language: str | None = None, again: bool = False
    ) -> dict[str, Any] | None:
        """The session's report: from its file, or written now. None if there is none to write
        (drills, no coach summary, not set up) or the API could not write it. asked: its page was
        opened, so a failed one is tried again sooner (RETRY_ASKED_S). language: of the page it is for
        (none: the page opened last). again: a report in another language is written anew; it stays
        until the new one is there."""
        code = language or self.pages()

        def there() -> dict[str, Any] | None:
            report = read_report(self.directory, session_id)
            return None if report and again and not self.right_language(report, code) else report

        existing = there()
        if existing or not self.configured():
            return existing
        async with self._lock:
            existing = there()
            if existing:
                return existing
            wait = (
                0.0
                if again
                else RETRY_SOON_S
                if session_id in self.waiting
                else RETRY_ASKED_S
                if asked
                else RETRY_S
            )
            if time.time() - self._failed.get(session_id, 0) < wait:
                return None
            try:
                record = recording.read(self.directory, session_id)
            except (OSError, ValueError):
                return None
            if not record.get("complete") or record.get("drill") or not record.get("coach"):
                return None
            try:
                report = await self._write(record, code)
            except Exception as exc:  # network, key, credit, refusal, a reply that does not parse
                why = describe_failure(exc)
                self._failed[session_id] = time.time()
                self.failures[session_id] = why
                self.problem = why
                self.last = f"session {session_id}: no report ({why})"
                self._wait_for(session_id, why.endswith(TRIED_AGAIN) and not again)
                log.warning("Claude report for session %s not written: %s (%s)", session_id, why, exc)
                return None
            from .uploads import save_secret

            save_secret(report_path(self.directory, session_id), report)
            self.failures.pop(session_id, None)
            self._wait_for(session_id, False)
            self.problem = None
            self.last = f"session {session_id}: report written"
            log.info("Claude report for session %s written", session_id)
            return report

    def load(self) -> list[dict[str, Any]]:
        """The last four weeks: sessions, distance, time, minutes per zone (session_views.progress)."""
        from .session_views import SessionViews

        try:
            weeks = SessionViews(self.directory).progress(weeks=4)["by_week"][-4:]
        except Exception:  # the load is extra: never a reason for no report
            log.exception("Claude report: no training load")
            return []
        return [
            {
                "week_of": w["week"],
                "sessions": w["sessions"],
                "km": round(w["distance_m"] / 1000, 1),
                "minutes": round(w["rowing_s"] / 60),
                "power_zone_minutes": {k: round(v / 60) for k, v in (w.get("power_zones_s") or {}).items()},
                "hr_zone_minutes": {k: round(v / 60) for k, v in (w.get("hr_zones_s") or {}).items()},
            }
            for w in weeks
        ]

    async def icu_load(self) -> dict[str, Any] | None:
        """intervals.icu's fitness, fatigue and form today, over all its sports; None without it."""
        if self.intervals is None or not self.intervals.configured():
            return None
        import aiohttp

        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as http:
                result: dict[str, Any] | None = await self.intervals.training_load(
                    http, time.strftime("%Y-%m-%d")
                )
                return result
        except Exception as exc:  # the load is extra: never a reason for no report
            log.info("Claude report: no load from intervals.icu (%s)", exc)
            return None

    async def _write(self, record: dict[str, Any], code: str) -> dict[str, Any]:
        language = self.language or await asyncio.to_thread(translate.describe, code)
        history = await asyncio.to_thread(earlier, self.directory, record)
        load = await asyncio.to_thread(self.load)
        icu = await self.icu_load()
        client = await asyncio.to_thread(self.client)  # loading the SDK takes a Pi 3 some ten seconds
        response = await client.beta.messages.create(
            model=self.model,
            max_tokens=MAX_TOKENS,
            betas=[FALLBACK_BETA],
            fallbacks="default",  # a declined request is run again on a model the API picks
            system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[
                {
                    "role": "user",
                    "content": request_text(record, history, language, self.plan, load, icu),
                }
            ],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("declined")
        if response.stop_reason == "max_tokens":
            raise RuntimeError("cut off")
        body = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
        data = json.loads(body)
        usage = response.usage
        return {
            "summary": str(data["summary"]),
            "went_well": [str(x) for x in data.get("went_well", [])][:3],
            "to_watch": [str(x) for x in data.get("to_watch", [])][:3],
            "next_session": str(data.get("next_session", "")),
            "next_workout": data.get("next_workout") or None,
            "language": self.language or code,
            "model": getattr(response, "model", self.model),
            "written_at": time.time(),
            "tokens": {
                "input": getattr(usage, "input_tokens", 0),
                "output": getattr(usage, "output_tokens", 0),
                "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
            },
        }


TRIED_AGAIN = "tried again by itself"  # what run() does with these


def describe_failure(exc: BaseException) -> str:
    """Why a report could not be written, in words a rower can act on."""
    text = str(exc)
    low = text.lower()
    name = type(exc).__name__
    if "credit balance" in low or "billing" in low:
        return "the Anthropic credit is used up: top it up at console.anthropic.com"
    if name in ("AuthenticationError", "PermissionDeniedError") or "api key" in low or "x-api-key" in low:
        return "Anthropic refused the API key: set it again (python -m oarlink --setup-claude)"
    if name == "RateLimitError":
        return f"too many requests to Anthropic just now; {TRIED_AGAIN}"
    if name in ("APIConnectionError", "APITimeoutError") or isinstance(exc, (OSError, TimeoutError)):
        return f"no connection to Anthropic; {TRIED_AGAIN}"
    if name in ("InternalServerError", "ServiceUnavailableError", "OverloadedError"):
        return f"Anthropic is busy; {TRIED_AGAIN}"
    if text in ("declined", "cut off"):
        return f"Claude's reply was {text}"
    return text[:160] or name

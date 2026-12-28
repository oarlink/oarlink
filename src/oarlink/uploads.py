# SPDX-License-Identifier: GPL-3.0-only
"""Sends finished sessions to intervals.icu and Strava, in the background. Both optional.

After SmartRowBridge's uploads.py, intervals.py and strava.py (GPL-3.0), with the same
API calls, without the coach's texts:

- intervals.icu: the FIT file as an activity (POST /athlete/0/activities), then its name
  (PUT /activity/{id}). Set up with `python -m oarlink --setup-intervals` (your API key,
  from intervals.icu Settings, Developer settings).
- Strava: the FIT file through the upload API, marked as indoor, with Oarlink's session id
  as external id; Strava turns away an exact duplicate, which counts as done. Set up with
  `python -m oarlink --setup-strava` (your own Strava API application).

The keys are kept in /etc/oarlink (intervals.json, strava.json), readable by the oarlink
user only, and never shown on the web page.

Which sessions: complete ones, rowed after a destination was set up and in the last
SEND_WITHIN_DAYS days. What was sent is noted in <id>.uploads.json, a file only this module
writes (SmartRowBridge review finding S7). When a destination cannot be reached it is tried
again RETRY_AFTER_S later; a session a destination turns down is tried GIVE_UP_AFTER times.
`python -m oarlink --upload ID` sends one session on purpose, whatever its age.
"""

from __future__ import annotations

import asyncio
import base64
import bisect
import contextlib
import json
import logging
import time
import urllib.parse
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

import aiohttp

from . import coach_report, fit, power_on, recording, translate
from .waiting import within

log = logging.getLogger(__name__)

CHECK_EVERY_S = 60.0
RETRY_AFTER_S = 180.0  # a destination not reachable: tried again this much later (was 10 min)
SEND_WITHIN_DAYS = 7
GIVE_UP_AFTER = 5
TIMEOUT = aiohttp.ClientTimeout(total=60)

INTERVALS_API = "https://intervals.icu/api/v1"
STRAVA_API = "https://www.strava.com/api/v3"
STRAVA_AUTHORIZE_URL = "https://www.strava.com/oauth/authorize"
STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
STRAVA_REDIRECT_URI = "http://localhost/exchange_token"
# activity:write to upload; activity:read_all as well, or Strava answers 404 when the new
# activity is changed afterwards (SmartRowBridge).
STRAVA_SCOPE = "read,activity:read_all,activity:write"
STRAVA_REFRESH_MARGIN_S = 300
STRAVA_POLL_S = 2.0
STRAVA_POLL_TRIES = 20


class Unreachable(Exception):
    """The destination could not be reached or had trouble of its own: try again later."""


class AccountTrouble(Exception):
    """The key or sign-in is not (or no longer) valid: nothing will go until it is set up again."""


class Rejected(Exception):
    """The destination turned this session down."""


def activity_name(record: dict[str, Any]) -> str:
    totals = record["totals"]
    minutes = int(totals["elapsed_s"] // 60)
    name = f"Indoor rowing {round(totals['distance_m'])} m in {minutes} min"
    words = translate.words(record.get("language", "en"))
    return words(name) if words else name


def read_secret(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as f:
            data: dict[str, Any] = json.load(f)
        return data
    except (OSError, ValueError):
        return None


def save_secret(path: Path, data: dict[str, Any]) -> None:
    recording.write_json(path, data)


async def _check(response: aiohttp.ClientResponse) -> Any:
    """The JSON answer, or the right exception for the status."""
    if response.status in (401, 403):
        raise AccountTrouble(f"HTTP {response.status}")
    if response.status == 429 or response.status >= 500:
        raise Unreachable(f"HTTP {response.status}")
    if response.status >= 400:
        text = (await response.text())[:200]
        raise Rejected(f"HTTP {response.status}: {text}")
    if response.content_type == "application/json":
        return await response.json()
    return {}


class Destination(Protocol):
    key: str  # in <id>.uploads.json
    title: str

    def configured(self) -> bool: ...

    def since(self) -> float: ...

    async def send(
        self, http: aiohttp.ClientSession, record: dict[str, Any], data: bytes
    ) -> dict[str, Any]: ...


def _description(record: dict[str, Any]) -> dict[str, str]:
    """The coach's report, as the activity's description (none without the coach)."""
    return {"description": coach_report.report(record)} if record.get("coach") else {}


def _made_ready(record: dict[str, Any]) -> bytes:
    """The FIT file, for a thread of its own: with the texts it took a Pi 3 1.6 s, in which the radios
    stood still (27 Dec 2026). The texts are only looked up here; translate.py then has them at once."""
    with contextlib.suppress(Exception):  # send() says what is wrong with them
        activity_name(record)
        _description(record)
    return fit.build(record)


# ---------------------------------------------------------------------------- the efforts as intervals

WORK_INTENSITIES = ("Moderate", "Challenging", "Max")
STREAM_TRIES, STREAM_WAIT_S = 4, 5.0  # the time stream can take a moment after the upload


def work_intervals(record: dict[str, Any], times: list[float]) -> list[dict[str, Any]]:
    """The coach's efforts (Moderate and harder) as intervals.icu intervals, so intervals.icu shows
    the work only, not the Easy and Recovery rowing between (nor its own interval detection).

    `times` is the activity's time stream; its first point is the first stroke, whatever time base
    intervals.icu counts from. Ported from SmartRowBridge's intervals.py work_intervals (GPL-3.0);
    the efforts' start times count from the first stroke (outputs/coach.py summary)."""
    rows = fit.strokes(record) if record.get("rows") else []
    efforts = (record.get("coach") or {}).get("intervals") or []
    if not times or not rows or not efforts:
        return []
    offset = times[0]  # the first stroke, on the activity's clock
    out: list[dict[str, Any]] = []
    for i in efforts:
        if "started_at_s" not in i or i.get("intensity", "Moderate") not in WORK_INTENSITIES:
            continue
        start = bisect.bisect_left(times, i["started_at_s"] + offset)
        end = min(bisect.bisect_left(times, i["started_at_s"] + i["duration_s"] + offset), len(times) - 1)
        if out and start <= out[-1]["end_index"]:  # never overlapping (intervals.icu refuses that)
            out[-1]["end_index"] = start - 1
            if out[-1]["end_index"] <= out[-1]["start_index"]:
                out.pop()
        if end > start:
            out.append(
                {
                    "start_index": start,
                    "end_index": end,
                    "type": "WORK",
                    "label": i.get("intensity") or "Effort",
                }
            )
    return out


class IntervalsIcu:
    key = "intervals"
    title = "intervals.icu"

    def __init__(
        self,
        path: Path,
        api: str = INTERVALS_API,
        mode: str = "activity",
        stream_wait_s: float = STREAM_WAIT_S,
    ) -> None:
        self.path = path
        self.api = api
        self.mode = mode  # activity, or note: a calendar note in place of the activity
        self.stream_wait_s = stream_wait_s

    def configured(self) -> bool:
        return bool((read_secret(self.path) or {}).get("api_key"))

    def since(self) -> float:
        return float((read_secret(self.path) or {}).get("since", 0))

    def _auth(self) -> dict[str, str]:
        key = (read_secret(self.path) or {}).get("api_key", "")
        token = base64.b64encode(f"API_KEY:{key}".encode()).decode()
        return {"Authorization": f"Basic {token}"}

    async def athlete_name(self, http: aiohttp.ClientSession) -> str:
        async with http.get(f"{self.api}/athlete/0", headers=self._auth()) as r:
            me = await _check(r)
        return str(me.get("name") or me.get("id") or "?")

    async def rowing_settings(self, http: aiohttp.ClientSession) -> dict[str, Any]:
        """Your rowing sport settings: FTP and W' (the indoor ones when set), max heart rate and
        heart-rate zones (each zone's top, with its name). Missing ones are None. (SmartRowBridge's
        intervals.rowing_settings.)"""
        async with http.get(f"{self.api}/athlete/0", headers=self._auth()) as r:
            me = await _check(r)
        for sport in me.get("sportSettings") or []:
            if any(t in ("Rowing", "VirtualRow") for t in sport.get("types") or []):
                ftp = sport.get("indoor_ftp") or sport.get("ftp")
                zones = [int(z) for z in sport.get("hr_zones") or [] if z]
                names = list(sport.get("hr_zone_names") or [])
                w_prime = sport.get("indoor_w_prime") or sport.get("w_prime")
                return {
                    "ftp": float(ftp) if ftp else None,
                    "w_prime": float(w_prime) if w_prime else None,
                    "max_hr": int(sport["max_hr"]) if sport.get("max_hr") else None,
                    "hr_zones": {"tops": zones, "names": names[: len(zones)]} if zones else None,
                }
        return {"ftp": None, "w_prime": None, "max_hr": None, "hr_zones": None}

    async def training_load(self, http: aiohttp.ClientSession, day: str) -> dict[str, Any] | None:
        """intervals.icu's fitness (CTL), fatigue (ATL) and ramp rate on a day (YYYY-MM-DD), from its
        wellness record; form is fitness minus fatigue. None when it has none (open point 12)."""
        url = f"{self.api}/athlete/0/wellness?oldest={day}&newest={day}"
        async with http.get(url, headers=self._auth()) as r:
            days = await _check(r)
        rec = next((d for d in days or [] if isinstance(d, dict)), None)
        if not rec or rec.get("ctl") is None or rec.get("atl") is None:
            return None
        ctl, atl = float(rec["ctl"]), float(rec["atl"])
        out = {"fitness_ctl": round(ctl, 1), "fatigue_atl": round(atl, 1), "form": round(ctl - atl, 1)}
        if rec.get("rampRate") is not None:
            out["ramp_rate"] = round(float(rec["rampRate"]), 1)
        return out

    async def send(self, http: aiohttp.ClientSession, record: dict[str, Any], data: bytes) -> dict[str, Any]:
        if self.mode == "note":
            return await self.send_note(http, record)
        form = aiohttp.FormData()
        form.add_field(
            "file", data, filename=f"oarlink-{record['id']}.fit", content_type="application/octet-stream"
        )
        async with http.post(f"{self.api}/athlete/0/activities", data=form, headers=self._auth()) as r:
            answer = await _check(r)
        activity_id = answer.get("id") or (answer.get("activities") or [{}])[0].get("id")
        if activity_id:
            try:
                async with http.put(
                    f"{self.api}/activity/{activity_id}",
                    json={"name": activity_name(record), **_description(record)},
                    headers=self._auth(),
                ) as r:
                    await _check(r)
            except Exception as exc:  # the activity is there; only its name is missing
                log.warning("intervals.icu activity %s uploaded, its name not set: %s", activity_id, exc)
            if (record.get("coach") or {}).get("intervals"):
                try:
                    n = await self.mark_efforts(http, str(activity_id), record)
                    log.info("intervals.icu activity %s: %d effort(s) marked as intervals", activity_id, n)
                except Exception as exc:  # intervals.icu keeps the intervals it found itself
                    log.warning(
                        "intervals.icu activity %s uploaded, its intervals not set: %s", activity_id, exc
                    )
        return {"activity_id": str(activity_id) if activity_id else None}

    async def _time_stream(self, http: aiohttp.ClientSession, activity_id: str) -> list[float]:
        for attempt in range(STREAM_TRIES):
            async with http.get(
                f"{self.api}/activity/{activity_id}/streams.json",
                params={"types": "time"},
                headers=self._auth(),
            ) as r:
                answer = await _check(r)
            streams = answer if isinstance(answer, list) else (answer or {}).get("streams") or []
            for st in streams:
                if st.get("type") == "time" and st.get("data"):
                    return [float(t) for t in st["data"]]
            if attempt + 1 < STREAM_TRIES:
                await asyncio.sleep(self.stream_wait_s)
        return []

    async def mark_efforts(
        self, http: aiohttp.ClientSession, activity_id: str, record: dict[str, Any]
    ) -> int:
        """Replace intervals.icu's own intervals with the coach's efforts. Returns how many were set.
        (SmartRowBridge's mark_efforts.)"""
        marks = work_intervals(record, await self._time_stream(http, activity_id))
        if not marks:
            return 0
        async with http.put(
            f"{self.api}/activity/{activity_id}/intervals",
            params={"all": "true"},
            json=marks,
            headers=self._auth(),
        ) as r:
            await _check(r)
        return len(marks)

    async def send_note(self, http: aiohttp.ClientSession, record: dict[str, Any]) -> dict[str, Any]:
        """The session as a note on that day of the calendar (or the same note updated: its uid)."""
        async with http.post(
            f"{self.api}/athlete/0/events",
            params={"upsertOnUid": "true"},
            json=coach_report.note_for(record),
            headers=self._auth(),
        ) as r:
            event = await _check(r)
        return {"event_id": str(event.get("id")) if event.get("id") else None}


class Strava:
    key = "strava"
    title = "Strava"

    def __init__(
        self,
        path: Path,
        api: str = STRAVA_API,
        token_url: str = STRAVA_TOKEN_URL,
        poll_s: float = STRAVA_POLL_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = path
        self.api = api
        self.token_url = token_url
        self.poll_s = poll_s
        self.clock = clock

    def configured(self) -> bool:
        return bool((read_secret(self.path) or {}).get("refresh_token"))

    def since(self) -> float:
        return float((read_secret(self.path) or {}).get("since", 0))

    async def token(self, http: aiohttp.ClientSession) -> str:
        creds = read_secret(self.path)
        if not creds:
            raise AccountTrouble("Strava is not set up")
        if creds.get("access_token") and creds.get("expires_at", 0) - STRAVA_REFRESH_MARGIN_S > self.clock():
            return str(creds["access_token"])
        form = {
            "client_id": creds["client_id"],
            "client_secret": creds["client_secret"],
            "grant_type": "refresh_token",
            "refresh_token": creds["refresh_token"],
        }
        async with http.post(self.token_url, data=form) as r:
            if r.status in (400, 401, 403):
                raise AccountTrouble("Strava sign-in no longer valid: run --setup-strava again")
            answer = await _check(r)
        creds.update(
            access_token=answer["access_token"],
            expires_at=answer["expires_at"],
            refresh_token=answer.get("refresh_token", creds["refresh_token"]),
        )
        save_secret(self.path, creds)
        return str(answer["access_token"])

    async def athlete_name(self, http: aiohttp.ClientSession) -> str:
        headers = {"Authorization": f"Bearer {await self.token(http)}"}
        async with http.get(f"{self.api}/athlete", headers=headers) as r:
            me = await _check(r)
        return " ".join(x for x in (me.get("firstname"), me.get("lastname")) if x) or str(me.get("id", "?"))

    async def send(self, http: aiohttp.ClientSession, record: dict[str, Any], data: bytes) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {await self.token(http)}"}
        external_id = f"oarlink-{record['id']}"
        form = aiohttp.FormData()
        for name, value in (
            ("data_type", "fit"),
            ("external_id", external_id),
            ("name", activity_name(record)),
            ("trainer", "1"),
            *_description(record).items(),
        ):
            form.add_field(name, value)
        form.add_field("file", data, filename=f"{external_id}.fit", content_type="application/octet-stream")
        async with http.post(f"{self.api}/uploads", data=form, headers=headers) as r:
            status = await _check(r)
        for _ in range(STRAVA_POLL_TRIES):
            if status.get("activity_id"):
                # Kept as text: Strava ids grow past 2^53 in 2027 (SmartRowBridge).
                return {"activity_id": str(status.get("activity_id_str") or status["activity_id"])}
            error = status.get("error")
            if error:
                if "duplicate" in str(error).lower():
                    return {"duplicate": str(error)}
                raise Rejected(f"Strava could not process the file: {error}")
            await asyncio.sleep(self.poll_s)
            async with http.get(f"{self.api}/uploads/{status['id']}", headers=headers) as r:
                status = await _check(r)
        raise Unreachable("Strava is still processing the upload")


def strava_authorize_url(client_id: str, redirect_uri: str = STRAVA_REDIRECT_URI, state: str = "") -> str:
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "approval_prompt": "force",
        "scope": STRAVA_SCOPE,
    }
    if state:
        params["state"] = state
    query = urllib.parse.urlencode(params)
    return f"{STRAVA_AUTHORIZE_URL}?{query}"


def strava_code_from(pasted: str) -> tuple[str | None, str]:
    """(code, granted scope) from the address the browser ended up on (or the bare code)."""
    pasted = pasted.strip()
    if "?" not in pasted:
        return (pasted or None), ""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(pasted).query)
    codes = query.get("code") or []
    return (codes[0] if codes else None), (query.get("scope") or [""])[0]


async def strava_exchange(
    http: aiohttp.ClientSession, client_id: str, client_secret: str, code: str
) -> dict[str, Any]:
    form = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
    }
    async with http.post(STRAVA_TOKEN_URL, data=form) as r:
        answer: dict[str, Any] = await _check(r)
    return answer


def marks_path(directory: Path, session_id: str) -> Path:
    return recording.session_path(directory, session_id).with_name(f"{session_id}.uploads.json")


def read_marks(directory: Path, session_id: str) -> dict[str, Any]:
    return read_secret(marks_path(directory, session_id)) or {}


class Uploader:
    """Runs beside the app; `saved(id)` is the recorder's on_saved."""

    def __init__(
        self,
        directory: Path,
        destinations: list[Destination],
        clock: Callable[[], float] = time.time,
        check_every_s: float = CHECK_EVERY_S,
        retry_after_s: float = RETRY_AFTER_S,
        prepare: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
        language: Callable[[], str] = lambda: "en",  # the pages' language (translate.PagesLanguage)
    ) -> None:
        self.language = language
        self.directory = directory
        self.prepare = prepare  # Claude's report (claude_report.ClaudeReporter.ensure), before sending
        self.destinations = destinations
        self.clock = clock
        self.check_every_s = check_every_s
        self.retry_after_s = retry_after_s
        self._wake = asyncio.Event()
        self._held_until: dict[str, float] = {}  # destination -> not before (unreachable)
        self._asked: set[tuple[str, str]] = set()  # (destination, session): Send again on its page
        self.state: dict[str, str] = {}  # destination -> last outcome, for the status
        self.account_trouble: set[str] = set()  # destinations whose key or sign-in is refused

    def saved(self, _session_id: str) -> None:
        self._wake.set()

    def use(self, destinations: list[Destination]) -> None:
        """Changed settings, or a new link (live_settings.py): what waits is sent to them now."""
        self.destinations = destinations
        self._held_until.clear()
        self.account_trouble.clear()
        self._wake.set()

    def sends(self) -> bool:
        """Whether a saved session goes anywhere."""
        return any(d.configured() for d in self.destinations)

    def status(self) -> dict[str, Any]:
        return {
            d.title: {"set_up": d.configured(), "last": self.state.get(d.key, "")} for d in self.destinations
        }

    def again(self, session_id: str) -> list[str]:
        """Send again on the session's page: what turned it down gets it once more (GIVE_UP_AFTER
        tries, as at first), whatever its age. The names of those destinations."""
        marks = read_marks(self.directory, session_id)
        ready = {d.key: d.title for d in self.destinations if d.configured()}
        keys = [k for k, mark in marks.items() if k in ready and mark.get("tries")]
        if not keys:
            return []
        for key in keys:
            marks[key] = {}
            self._asked.add((key, session_id))
            self._held_until.pop(key, None)
        save_secret(marks_path(self.directory, session_id), marks)
        self._wake.set()
        return [ready[k] for k in keys]

    def problems(self) -> list[str]:
        """For the pages' alerts: what needs the user, not what comes right by itself."""
        return [
            f"{d.title} refuses Oarlink's key or sign-in, so sessions don't go there. "
            "Link it again in Settings, Sessions and services."
            for d in self.destinations
            if d.key in self.account_trouble and d.configured()
        ]

    def pending(self, destination: Destination) -> list[str]:
        """Sessions this destination should still get, oldest first."""
        if not destination.configured():
            return []
        oldest = max(destination.since(), self.clock() - SEND_WITHIN_DAYS * 86400)
        out = []
        first_day = time.strftime("%Y-%m-%d", time.localtime(oldest - 86400))
        for session_id in recording.list_ids(self.directory):
            asked = (destination.key, session_id) in self._asked
            if session_id[:10] < first_day and not asked and not self._written_since(session_id, oldest):
                continue  # the id starts with the day it was rowed: too old, no need to read it
            mark = read_marks(self.directory, session_id).get(destination.key, {})
            if (
                mark.get("activity_id")
                or mark.get("event_id")
                or mark.get("duplicate")
                or mark.get("tries", 0) >= GIVE_UP_AFTER
            ):
                continue
            try:
                record = recording.read(self.directory, session_id)
            except (OSError, ValueError):
                continue
            if str(record.get("source", "")).startswith("replay:"):
                continue  # a recording played back (--source replay), not rowed: 16 Dec 2026 it went out
            if record.get("complete") and (asked or float(record.get("ended_at", 0)) >= oldest):
                out.append(session_id)
        return out

    def _written_since(self, session_id: str, t: float) -> bool:
        """A session begun before the Pi's clock was set has an old day in its id, not in its file."""
        try:
            return recording.session_path(self.directory, session_id).stat().st_mtime >= t
        except OSError:
            return False

    async def send(self, http: aiohttp.ClientSession, destination: Destination, session_id: str) -> bool:
        """One session to one destination; the outcome is noted. False: stop for now."""
        record = recording.read(self.directory, session_id)
        record["language"] = self.language()
        if self.prepare is not None:
            try:
                report = await self.prepare(session_id)
            except Exception:  # the upload goes without it
                log.exception("Claude's report for session %s", session_id)
                report = None
            if report:
                record["claude"] = report
        marks = read_marks(self.directory, session_id)
        mark = marks.get(destination.key, {})
        try:
            result = await destination.send(http, record, await asyncio.to_thread(_made_ready, record))
        except (Unreachable, aiohttp.ClientError, TimeoutError) as exc:
            self._held_until[destination.key] = self.clock() + self.retry_after_s
            self.state[destination.key] = f"not reachable ({exc}); trying again later"
            log.warning(
                "%s not reachable (%s); trying again in %.0f min",
                destination.title,
                exc,
                self.retry_after_s / 60,
            )
            return False
        except AccountTrouble as exc:
            self._held_until[destination.key] = self.clock() + 6 * self.retry_after_s
            self.account_trouble.add(destination.key)
            self.state[destination.key] = f"key or sign-in not valid ({exc}); set it up again"
            log.warning("%s: key or sign-in not valid (%s); set it up again", destination.title, exc)
            return False
        except Exception as exc:  # turned down, or a file that could not be made
            mark = {"tries": mark.get("tries", 0) + 1, "error": str(exc)[:300], "at": self.clock()}
            self.state[destination.key] = f"session {session_id} failed: {exc}"
            log.warning("%s: session %s failed (%s)", destination.title, session_id, exc)
        else:
            mark = {**result, "at": self.clock()}
            self.account_trouble.discard(destination.key)
            self._asked.discard((destination.key, session_id))
            self.state[destination.key] = f"session {session_id} sent"
            log.info("Session %s sent to %s: %s", session_id, destination.title, result)
        marks = read_marks(self.directory, session_id)  # fresh: only this module writes it, one at a time
        marks[destination.key] = mark
        save_secret(marks_path(self.directory, session_id), marks)
        return True

    async def check(self, http: aiohttp.ClientSession) -> None:
        for destination in self.destinations:
            if self._held_until.get(destination.key, 0) > self.clock():
                continue
            for session_id in self.pending(destination):
                if not await self.send(http, destination, session_id):
                    break

    async def run(self) -> None:
        await power_on.network()  # or a session of yesterday is held for a quarter of an hour
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            while True:
                try:
                    await self.check(http)
                except Exception:
                    log.exception("Uploads check failed")
                with contextlib.suppress(TimeoutError):
                    await within(self._wake.wait(), self.check_every_s)
                self._wake.clear()

# SPDX-License-Identifier: GPL-3.0-only
"""Saves each rowing session, one JSON file per session, for FIT files and uploads.

After SmartRowBridge's sessions.py (GPL-3.0), simplified: no coach, so a session is the
rowing between two pauses of end_after_s, and its rows are what the session manager's
Metrics show at each stroke, whatever the source. What its review found is handled here:

- the session id has seconds, and a second session in the same second gets a suffix
  (finding S8: minutes, so two sessions could collide);
- this file is only ever written by the recorder; uploads note what they sent in a file
  of their own (<id>.uploads.json), so neither can undo the other's write (finding S7).

A session opens at the first stroke, is rewritten every REFRESH_S while rowing (a power cut
loses at most that much; each write is on the card before it replaces the last), and is
closed end_after_s after the last stroke (sessions.pause_min), at a reset (an app's, or a source
that starts from 0), or when Oarlink stops. One with fewer than MIN_STROKES strokes is a few pulls on the
handle, not a session: it is not kept.

When a write fails (the SD card full or read-only), the session is not dropped: a complete one
is held in memory and written again every RETRY_S until it works, its uploads after that; the
status says why it is not saved, so the page can show it. Only stopping Oarlink loses it then.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import errno
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import rhythm
from .metrics import Metrics, SessionState
from .settings import sync_dir

log = logging.getLogger(__name__)

# A session's files beside its .json: the seat, the handle phone, the pod (as used and raw), the
# pulley's messages and the WitMotion's (raw_capture.py). Trimmed and discarded with it.
RAW_SUFFIXES = (
    ".seat.csv",
    ".handle.csv",
    ".pod.csv",
    ".podseat.csv",
    ".smartrow.csv",
    ".podraw.csv",
    ".witmotion.csv",
    ".pulleywrites.csv",
)

DEFAULT_DIR = Path("/var/lib/oarlink/sessions")
DISCARDED = "discarded"  # discarded sessions' files, beside the sessions
TEMPERATURE_EVERY_S = 30.0  # the room's temperature kept this often (it changes slowly)
VERSION = 3  # 2: the length_cm column, and the coach's summary under "coach"; 3: stroke_times
MIN_STROKES = 30
END_AFTER_S = 120.0  # unless told otherwise: the settings say sessions.pause_min
REFRESH_S = 60.0  # 13 Dec 2026 review: was 300, so a power cut could lose 5 minutes
RETRY_S = 30.0  # a session that could not be written is tried again this often
COLUMNS = ["t", "distance_m", "strokes", "spm", "power_w", "pace_s", "heart_rate", "length_cm"]
ID_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{6}(-\d+)?$")

OnSaved = Callable[[str], None]  # called with the id of a session that is complete
# The coach's summary of the session whose first stroke was at this time (Metrics clock), with its
# interval times from that stroke; None without one (outputs/coach.py).
CoachSummary = Callable[[float], dict[str, Any] | None]
# The same for a save while rowing: called with that time it copies what the coach has so far (quick),
# and what it returns works the summary out of the copy, in a thread.
CoachSnapshot = Callable[[float], Callable[[], dict[str, Any] | None]]
CLOCK_SET_S = 5.0  # the Pi's clock moved by more than this during a session: it was set, not adjusted


# A drills session (SmartRowBridge's sessions.py as_drill): what was rowed, without the coach's analysis
# (no efforts, no findings, no fresh Easy stroke for the next session, nothing for the learned targets
# or the progress view). It is saved and uploaded as any other.
DRILL_TEXT = "Worked on drills today. No force-curve analysis performed."
DRILL_KEEPS = (
    "strokes",
    "rowing_s",
    "avg_power_w",
    "avg_length_cm",
    "heart_rate",
    "ftp",
    "power_bands",
    "hr_zones",
    "settings",
)


def as_drill(summary: dict[str, Any]) -> dict[str, Any]:
    """The coach's summary of a drills session: what was rowed, without its analysis."""
    out = {k: summary[k] for k in DRILL_KEEPS if k in summary}
    out.update(drill=True, intervals=[], findings=[DRILL_TEXT])
    return out


def write_json(path: Path, data: Any) -> None:
    """Atomically, readable by the owner only."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, separators=(",", ":")))  # json.dump is several times slower
        f.flush()
        os.fsync(f.fileno())  # on the card before it replaces the old file: a power cut leaves one of the two
    os.replace(tmp, path)
    sync_dir(path.parent)


def trim_cut_off(path: Path) -> bool:
    """A readings file (seat, handle) the power cut off: the card may hold NUL bytes where the last
    lines were still on their way (19 Dec 2026: 2794 of them). Keep the whole lines before them.
    Returns whether the file was changed."""
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if b"\0" not in data:
        return False
    kept = data.replace(b"\0", b"")
    kept = kept[: kept.rfind(b"\n") + 1]  # a line cut in half goes too
    tmp = path.with_name(path.name + ".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(kept)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("Could not tidy %s after the power cut: %s", path.name, exc)
        return False
    log.info("%s: dropped what the power cut left unwritten (%d bytes)", path.name, len(data) - len(kept))
    return True


def why_not_saved(exc: OSError) -> str:
    """A write's failure in words for the page."""
    if exc.errno == errno.ENOSPC:
        return "the SD card is full"
    if exc.errno == errno.EROFS:
        return "the SD card is read-only"
    if exc.errno in (errno.EACCES, errno.EPERM):
        return "no permission to write the sessions folder"
    return exc.strerror or str(exc)


def session_path(directory: Path, session_id: str) -> Path:
    # fullmatch: match's $ also lets a trailing newline through (CodeQL, 21 Dec 2026). A session id
    # from the web page only ever becomes a path in the sessions folder.
    if not ID_PATTERN.fullmatch(session_id):
        raise ValueError(f"not a session id: {session_id!r}")
    return directory / f"{session_id}.json"


def read(directory: Path, session_id: str) -> dict[str, Any]:
    with session_path(directory, session_id).open(encoding="utf-8") as f:
        data: dict[str, Any] = json.load(f)
    return data


def list_ids(directory: Path) -> list[str]:
    """Saved sessions, oldest first."""
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.json") if ID_PATTERN.match(p.stem))


def move_aside(directory: Path, session_id: str) -> list[tuple[str, OSError]]:
    """Move a session's files to the DISCARDED folder: it is then no session of the pages, the
    coach, the uploads or the index any more, and can be put back for a while (deleted.py, which goes by
    the time given to the files here). The session itself goes
    first: where that fails nothing is moved. Returns what could not be moved, and why."""
    bin_dir = directory / DISCARDED
    failed = []
    for suffix in (".json", ".uploads.json", ".claude.json", *RAW_SUFFIXES):
        src = directory / f"{session_id}{suffix}"
        if not src.exists():
            continue
        try:
            bin_dir.mkdir(exist_ok=True)
            src.replace(bin_dir / src.name)
            os.utime(bin_dir / src.name)
        except OSError as exc:
            failed.append((src.name, exc))
            if suffix == ".json":
                break
    return failed


# How many of the newest sessions are checked at the start for one that was never closed
INTERRUPTED_LOOK_BACK = 5


class Recorder:
    """An output: sees every Metrics and keeps the session's rows."""

    name = "sessions"

    def __init__(
        self,
        directory: Path = DEFAULT_DIR,
        source_name: Callable[[], str] = lambda: "",
        on_saved: OnSaved = lambda _id: None,
        wall_clock: Callable[[], float] = time.time,
        end_after_s: float = END_AFTER_S,
        refresh_s: float = REFRESH_S,
        min_strokes: int = MIN_STROKES,
        uploads_status: Callable[[], dict[str, Any]] | None = None,
        coach_summary: CoachSummary | None = None,
        coach_snapshot: CoachSnapshot | None = None,
        phone_rhythm: Callable[[float, float], dict[str, Any] | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        place: Callable[[], Path] | None = None,  # the folder for a session that begins (people.py)
        others: Callable[[], list[Path]] = list,  # the folders of everyone
    ) -> None:
        self.directory = directory
        self.place = place
        self.others = others
        self.source_name = source_name
        self.on_saved = on_saved
        self.wall_clock = wall_clock
        self.end_after_s = end_after_s
        self.refresh_s = refresh_s
        self.min_strokes = min_strokes
        self.uploads_status = uploads_status
        self.coach_summary = coach_summary
        self.coach_snapshot = coach_snapshot
        self.phone_rhythm = phone_rhythm  # handle.HandleSensor.summary: a phone on the handle
        self.clock = clock  # only for the time since the last update (so_far)
        self.id: str | None = None
        self.last_saved: str | None = None
        self._rows: list[list[Any]] = []
        self._forces: dict[int, list[int]] = {}
        self._force_cm: dict[int, float] = {}  # cm between the points, of a curve by distance
        self._rr: list[float] = []  # beat-to-beat intervals (s) from a Bluetooth strap, for HRV
        # Drive and recovery (s) per row, from the pulley's drive flag as the coach times it
        # (rhythm.drive_from_flag): for the FIT file's StrokeDriveTime and StrokeRecoveryTime
        # (after SmartRowBridge 727622d). Only sources with a drive flag (the SmartRow) have them.
        self._times: dict[int, list[float]] = {}
        self._flag_on = self._flag_off = self._prev_off = 0.0
        self._temperatures: list[list[float]] = []  # [t, degrees C] of the room, every TEMPERATURE_EVERY_S
        self._base: Metrics | None = None  # the totals just before the session's first stroke
        self._previous: Metrics | None = None
        self._started_wall = 0.0
        self._seen_at = 0.0  # self.clock at the last update
        self._paused_s = 0.0  # the session's pauses so far, for the page's TIME
        self._paused_since: float | None = None
        self._last_stroke_time = 0.0  # monotonic, Metrics.time
        self._first_stroke_time = 0.0
        self._last_write = 0.0
        self._written = False
        self.drill = False  # the session being recorded is drills
        self._drill_next = False  # marked before a session started: for the next one
        self.save_error: str | None = None  # why the last write failed; None once one works
        self._unsaved: dict[str, dict[str, Any]] = {}  # complete sessions whose write failed, by id
        self._last_retry = 0.0  # Metrics clock
        # Saves while rowing are made in a thread (_write_beside). The lock: one file write at a time.
        # The turn: raised when a session ends, so that a save still under way can't replace the
        # complete one (or bring a discarded one back).
        self._write_lock = threading.Lock()
        self._turn = 0
        self._writing: asyncio.Task[None] | None = None

    async def start(self) -> None:
        with contextlib.suppress(OSError):
            self.directory.mkdir(parents=True, exist_ok=True)
        self._finish_interrupted()
        mine = self.directory
        for folder in self.others():  # the power went while someone else rowed
            if folder != mine:
                self.directory = folder
                self._finish_interrupted()
        self.directory = mine

    def _finish_interrupted(self) -> None:
        """Sessions Oarlink never closed (the power went, 19 Dec 2026): kept as last saved, marked
        complete and interrupted, so they are uploaded like any other."""
        for session_id in list_ids(self.directory)[-INTERRUPTED_LOOK_BACK:]:
            try:
                record = read(self.directory, session_id)
            except (OSError, ValueError):
                continue
            if record.get("complete") or record.get("discarded") or not record.get("rows"):
                continue
            record["complete"] = True
            record["interrupted"] = True
            if not self._save(session_id, record):
                return
            for suffix in RAW_SUFFIXES:
                trim_cut_off(self.directory / f"{session_id}{suffix}")
            log.info(
                "Session %s was cut off (Oarlink stopped before it ended); kept as last saved: %s m",
                session_id,
                record.get("totals", {}).get("distance_m"),
            )
            self._saved(session_id)

    async def stop(self) -> None:
        self._close()
        self._retry()
        for session_id in self._unsaved:
            log.error("Session %s is lost: it could not be written (%s)", session_id, self.save_error)

    def unsaved(self) -> list[str]:
        """Complete sessions that could not be written yet (held in memory, tried again)."""
        return list(self._unsaved)

    # ------------------------------------------------------------------ data

    def update(self, m: Metrics) -> None:
        if m.drive_start:
            self._flag_on = m.time
        if m.recovery_start:
            self._prev_off, self._flag_off = self._flag_off, m.time
        if self._unsaved and m.time - self._last_retry >= RETRY_S:
            self._last_retry = m.time
            self._retry()
        prev = self._previous
        self._previous = m
        self._seen_at = self.clock()
        self._track_pause(m)
        if prev is not None and (m.strokes < prev.strokes or m.distance_m < prev.distance_m - 1):
            self._close()  # a reset: what follows is a new session
            prev = None
        if self.id is not None and m.time - self._last_stroke_time > self.end_after_s:
            self._close()
        if m.stroke_complete and self._rows:
            if m.force_curve_n:
                self._forces[len(self._rows) - 1] = list(m.force_curve_n)
                if m.force_curve_cm:
                    self._force_cm[len(self._rows) - 1] = m.force_curve_cm
            # Here, not when the count goes up: a pulley counts at the catch, with the new drive's flag on
            if (times := self._stroke_times(m)) is not None:
                self._times[len(self._rows) - 1] = times
        if self.id is not None and m.temperature_c is not None:
            t = round(max(0.0, m.time - self._first_stroke_time), 1)
            if not self._temperatures or t - self._temperatures[-1][0] >= TEMPERATURE_EVERY_S:
                self._temperatures.append([t, round(m.temperature_c, 1)])
        if prev is None or m.strokes <= prev.strokes:
            return
        if self.id is None:
            self._open(prev, m.time)
        self._last_stroke_time = m.time
        self._add_row(m)
        if m.time - self._last_write >= self.refresh_s:
            self._write_beside()

    def add_rr(self, rr_s: tuple[float, ...]) -> None:
        """Beat-to-beat intervals from a Bluetooth heart rate strap, kept in order while a session
        is being recorded (from its first stroke): the FIT file carries them for HRV."""
        if self.id is not None:
            self._rr.extend(round(x, 3) for x in rr_s if 0.2 <= x <= 3.0)

    # ------------------------------------------------------------------ from the web page

    def drill_on(self) -> bool:
        """Whether the session being rowed (or, with none, the next one) is marked as drills."""
        return self.drill if self.id is not None else self._drill_next

    def set_drill(self, on: bool) -> bool:
        """Mark the session being rowed as drills, or not; with none, the next one. It applies from
        the next save on, so before the session's uploads."""
        if self.id is not None:
            self.drill = on
            if self._written:
                self._write_beside()
        else:
            self._drill_next = on
        return on

    def finish(self) -> str | None:
        """You're done: save the session as complete now, so it is uploaded at once. Returns its id,
        or None when there is no session or it is too short to keep."""
        session_id = self.id
        if session_id is None:
            return None
        kept = len(self._rows) >= self.min_strokes
        self._close()
        return session_id if kept else None

    def discard(self) -> tuple[str | None, list[str]]:
        """You don't want this session: it is neither kept nor uploaded. Its files go to the
        DISCARDED folder beside the sessions (not deleted, so a mistake can be undone by moving
        them back). Rowing on starts a new one. Returns its id (None with no session) and where it
        had already been uploaded (those copies stay there)."""
        session_id = self.id
        if session_id is None:
            return None, []
        rows = self._rows
        record = self._record(complete=False) if rows and self._previous is not None else {}
        self._end_turn()
        self.id = None
        self._rows = []
        self._forces, self._force_cm = {}, {}
        self._times = {}
        self._rr = []
        self._written = False
        self.drill = False
        marks_file = self.directory / f"{session_id}.uploads.json"
        sent: list[str] = []
        try:
            marks = json.loads(marks_file.read_text(encoding="utf-8"))
            sent = [k for k, v in marks.items() if isinstance(v, dict) and v.get("activity_id")]
        except (OSError, ValueError):
            pass
        if len(rows) >= self.min_strokes:  # what was rowed since the last save goes along
            with contextlib.suppress(OSError):
                write_json(session_path(self.directory, session_id), {**record, "discarded": True})
        for name, exc in move_aside(self.directory, session_id):
            log.warning("Could not move %s to the %s folder: %s", name, DISCARDED, exc)
        where = f"; already uploaded to {', '.join(sent)}" if sent else ""
        log.info("Session %s discarded: moved to %s%s", session_id, self.directory / DISCARDED, where)
        return session_id, sent

    def _open(self, before: Metrics, first_stroke_time: float) -> None:
        if self.place is not None:
            self.directory = self.place()
        self._base = before
        self._rows = []
        self._forces, self._force_cm = {}, {}
        self._times = {}
        self._rr = []
        self._temperatures = []
        self._written = False
        self._first_stroke_time = first_stroke_time
        self._started_wall = self.wall_clock()
        self._paused_s, self._paused_since = 0.0, None
        self._last_write = before.time
        self.id = self._new_id(self._started_wall)
        self.drill, self._drill_next = self._drill_next, False
        log.info("Session %s started%s", self.id, " (drills)" if self.drill else "")

    def _new_id(self, wall: float) -> str:
        base = time.strftime("%Y-%m-%dT%H%M%S", time.localtime(wall))
        candidate, n = base, 1
        while (
            (self.directory / f"{candidate}.json").exists()
            or candidate == self.last_saved
            or candidate in self._unsaved
        ):
            n += 1
            candidate = f"{base}-{n}"
        return candidate

    def _add_row(self, m: Metrics) -> None:
        base = self._base
        assert base is not None
        # On the Metrics clock, which only ever runs on. The wall clock can jump: a Pi has no clock chip
        # and gets the time from the network, sometimes after rowing began (23 Dec 2026: 78 s after
        # Oarlink's start; a correction of two hours made a row of 24 s one of two hours).
        t = round(m.time - self._first_stroke_time, 1)
        self._rows.append(
            [
                t,
                round(m.distance_m - base.distance_m, 1),
                m.strokes - base.strokes,
                None if m.stroke_rate_spm is None else round(m.stroke_rate_spm, 1),
                None if m.power_w is None else round(m.power_w),
                None if not m.pace_s_per_500m else round(m.pace_s_per_500m, 1),
                m.heart_rate_bpm,
                None if not m.stroke_length_cm else round(m.stroke_length_cm, 1),
            ]
        )

    def _stroke_times(self, m: Metrics) -> list[float] | None:
        """[drive s, recovery s] of the stroke that just completed, from the drive flag (the flag's
        on time plus the catch lag, rhythm.drive_from_flag; the recovery from the previous finish to
        this catch), or None without a usable flag (another source, a pause, a missed edge)."""
        on, off, prev = self._flag_on, self._flag_off, self._prev_off
        if not (on and off > on and m.time - on < 10 and prev and 0 < on - prev < 10):
            return None
        flag, flag_recovery = off - on, on - prev
        period = flag + flag_recovery
        spm = m.stroke_rate_spm
        if spm and abs(period * spm / 60.0 - 1) > rhythm.PERIOD_TOL:
            return None
        drive = rhythm.drive_from_flag(flag, 60.0 / period)
        recovery = period - drive
        return [round(drive, 3), round(recovery, 3)] if recovery > 0 else None

    def _record(self, complete: bool) -> dict[str, Any]:
        base, last = self._base, self._previous
        assert base is not None and last is not None and self.id is not None
        self._follow_clock(last)
        rows = self._rows
        powers = [r[4] for r in rows if r[4] is not None]
        rates = [r[3] for r in rows if r[3] is not None]
        hrs = [r[6] for r in rows if r[6]]
        temps = [c for _, c in self._temperatures]
        ended = self._started_wall + (rows[-1][0] if rows else 0.0)
        return {
            "version": VERSION,
            "id": self.id,
            "source": self.source_name(),
            "started_at": self._started_wall,
            "ended_at": ended,
            "complete": complete,
            "totals": {
                "distance_m": rows[-1][1] if rows else 0.0,
                "strokes": rows[-1][2] if rows else 0,
                "elapsed_s": round(ended - self._started_wall, 1),
                "kcal": round(max(0.0, last.energy_kcal - base.energy_kcal)),
                "avg_power_w": round(sum(powers) / len(powers)) if powers else None,
                "avg_spm": round(sum(rates) / len(rates), 1) if rates else None,
                "avg_heart_rate": round(sum(hrs) / len(hrs)) if hrs else None,
                "max_heart_rate": max(hrs) if hrs else None,
                "avg_temperature_c": round(sum(temps) / len(temps), 1) if temps else None,
                "max_temperature_c": max(temps) if temps else None,
            },
            "columns": COLUMNS,
            "rows": rows,
            "force_curves": {str(k): v for k, v in self._forces.items()},
            **({"force_curve_cm": {str(k): v for k, v in self._force_cm.items()}} if self._force_cm else {}),
            **({"force_relative": True} if self._forces and last.capabilities.force_relative else {}),
            **({"stroke_times": {str(k): v for k, v in self._times.items()}} if self._times else {}),
            **({"rr_s": list(self._rr)} if self._rr else {}),
            **({"temperature_c": [list(x) for x in self._temperatures]} if self._temperatures else {}),
            **self._phone(rows[-1][0] if rows else 0.0),
            **self._coach(),
            **({"drill": True} if self.drill else {}),
        }

    def _follow_clock(self, last: Metrics) -> None:
        """The Pi's clock was set during the session: its start moves along, to the right date. (The id
        keeps the date it began with: files beside the session are already named by it.)"""
        started = self.wall_clock() - (last.time - self._first_stroke_time)
        if abs(started - self._started_wall) > CLOCK_SET_S:
            log.info("The clock was set by %+.0f s during session %s", started - self._started_wall, self.id)
            self._started_wall = started

    def _phone(self, length_s: float) -> dict[str, Any]:
        if self.phone_rhythm is None:
            return {}
        first = self._first_stroke_time
        found = self.phone_rhythm(first, first + length_s)
        return {"phone_rhythm": found} if found else {}

    def _coach(self) -> dict[str, Any]:
        if self.coach_summary is None:
            return {}
        try:
            summary = self.coach_summary(self._first_stroke_time)
        except Exception:  # the session is saved without it
            log.exception("The coach's summary of session %s failed", self.id)
            return {}
        if summary and self.drill:
            summary = as_drill(summary)
        return {"coach": summary} if summary else {}

    def _track_pause(self, m: Metrics) -> None:
        """TIME stands still while the rower pauses (David, 20 Dec 2026), as on a PM5."""
        if self.id is None:
            return
        if m.state is SessionState.PAUSED:
            if self._paused_since is None:  # the pause began at the last stroke, not when it was noticed
                self._paused_since = min(m.time, self._last_stroke_time)
        elif self._paused_since is not None:
            self._paused_s += m.time - self._paused_since
            self._paused_since = None

    def so_far(self) -> tuple[float, float] | None:
        """The session being recorded, up to now: (seconds rowed since its first stroke, pauses
        left out; metres)."""
        if self.id is None or self._base is None or self._previous is None:
            return None
        now = self._previous.time + max(0.0, self.clock() - self._seen_at)
        paused = self._paused_s + (now - self._paused_since if self._paused_since is not None else 0.0)
        return (
            round(max(0.0, now - self._first_stroke_time - paused), 1),
            round(self._previous.distance_m - self._base.distance_m, 1),
        )

    def current(self) -> tuple[str, float] | None:
        """The session being recorded: (id, its first stroke's time on the Metrics clock)."""
        return (self.id, self._first_stroke_time) if self.id is not None else None

    def _write_beside(self) -> None:
        """Save the session as it is now, without holding anything up. Working it out and writing it
        took 0.4 s at 800 strokes on a Pi 3B and 0.8 s at 1600, every minute, on the event loop that
        also carries Bluetooth (code review, 23 Dec 2026). Now the loop only copies the lists; a
        thread does the rest. Without a loop (tests, tools) it is all done here."""
        assert self.id is not None and self._previous is not None
        if len(self._rows) < self.min_strokes:
            return  # not a session yet: written as soon as it is one
        if self._writing is not None and not self._writing.done():
            return  # the one before is still being written (a slow card): this one a stroke later
        self._last_write = self._previous.time
        snap = self._snapshot()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._wrote(self.id, *self._work_out(snap, self._turn))
            return
        self._writing = loop.create_task(self._write_in_thread(self.id, snap, self._turn))

    def _snapshot(self) -> Recorder:
        """This recorder as it stands, for _record in a thread while rowing goes on: the lists are
        copied; what is in them never changes once added."""
        assert self._previous is not None
        self._follow_clock(self._previous)
        snap = copy.copy(self)
        snap._rows, snap._rr = list(self._rows), list(self._rr)
        snap._forces, snap._times = dict(self._forces), dict(self._times)
        snap._force_cm = dict(self._force_cm)
        snap._temperatures = list(self._temperatures)
        name, first = self.source_name(), self._first_stroke_time
        wall = self._started_wall + self._previous.time - first
        snap.source_name = lambda: name
        snap.wall_clock = lambda: wall
        if self.coach_snapshot is not None:
            snap.coach_summary = None
            try:
                summary = self.coach_snapshot(first)
                snap.coach_summary = lambda _first: summary()
            except Exception:  # saved without it this time
                log.exception("Copying the coach's session %s failed", self.id)
        return snap

    def _work_out(self, snap: Recorder, turn: int) -> tuple[bool, OSError | None]:
        """The record and its file, unless the session ended meanwhile: (written, why not)."""
        assert snap.id is not None
        record = snap._record(complete=False)
        with self._write_lock:
            if turn != self._turn:
                return False, None
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                write_json(session_path(self.directory, snap.id), record)
            except OSError as exc:
                return False, exc
        return True, None

    async def _write_in_thread(self, session_id: str, snap: Recorder, turn: int) -> None:
        try:
            written, error = await asyncio.to_thread(self._work_out, snap, turn)
        except Exception:
            log.exception("Saving session %s while rowing failed", session_id)
            return
        if turn == self._turn:
            self._wrote(session_id, written, error)

    def _wrote(self, session_id: str, written: bool, error: OSError | None) -> None:
        if error is not None:
            self._not_saved(session_id, error)
        elif written:
            self._written = True
            if not self._unsaved:
                self.save_error = None

    def _end_turn(self) -> None:
        """The session ends: a save still under way must not write any more. Waits for one that is
        writing right now (a moment), so that nothing comes after what follows."""
        self._turn += 1
        with self._write_lock:
            pass

    def _not_saved(self, session_id: str, exc: OSError) -> None:
        self.save_error = why_not_saved(exc)
        log.error("Could not save session %s: %s", session_id, exc)

    def _save(self, session_id: str, record: dict[str, Any]) -> bool:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with self._write_lock:
                write_json(session_path(self.directory, session_id), record)
        except OSError as exc:
            self._not_saved(session_id, exc)
            return False
        if not self._unsaved or set(self._unsaved) == {session_id}:
            self.save_error = None
        return True

    def _saved(self, session_id: str) -> None:
        """A complete session is on the card: its uploads (and the rest) can go."""
        self.last_saved = session_id
        try:
            self.on_saved(session_id)
        except Exception:
            log.exception("After saving session %s", session_id)

    def _retry(self) -> None:
        for session_id, record in list(self._unsaved.items()):
            if not self._save(session_id, record):
                return
            del self._unsaved[session_id]
            log.info("Session %s saved after all", session_id)
            self._saved(session_id)
        if not self._unsaved:
            self.save_error = None

    def _close(self) -> None:
        if self.id is None:
            return
        self._end_turn()
        session_id, strokes = self.id, len(self._rows)
        if strokes >= self.min_strokes:
            record = self._record(complete=True)
            if self._save(session_id, record):
                log.info("Session %s saved: %d strokes, %.0f m", session_id, strokes, self._rows[-1][1])
                self._saved(session_id)
            else:  # held, and tried again (update, stop)
                self._unsaved[session_id] = record
                self._last_retry = self._previous.time if self._previous else 0.0
        else:
            log.info("Session %s not kept: %d strokes", session_id, strokes)
        self.id = None
        self._rows = []
        self._forces, self._force_cm = {}, {}
        self._times = {}
        self._rr = []

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "current": self.id,
            "strokes": len(self._rows) if self.id else 0,
            "last_saved": self.last_saved,
            "drill": self.drill_on(),
            **({"save_error": self.save_error} if self.save_error else {}),
            **({"unsaved": self.unsaved()} if self._unsaved else {}),
        }
        if self.uploads_status is not None:
            out["uploads"] = self.uploads_status()
        return out

# SPDX-License-Identifier: GPL-3.0-only
"""The interval coach (coach.py) as an output: every completed stroke with a force curve goes to
the coach; its live state shows on the web page, and its summary of each session is saved with
the session (recording.Recorder's coach_summary).

Only a source with a force curve (a SmartRow, a Concept2 PM, a flywheel sensor) feeds it; with any
other the coach waits.

Around the coach, as SmartRowBridge's bridge.py had it:
- the Easy stroke and what was learned from earlier rows come from the saved sessions
  (coach_history.py), read whenever the coach starts a new session;
- FTP, W' and heart-rate zones come from intervals.icu at the start and once a day after that, when it
  is set up and the settings leave them at 0 (it tries again every few minutes while offline);
- a FIT workout file put in the workouts folder is followed (workout.py);
- with the seat sensor (seat.py) each stroke is timed part by part (phases.py), and the
  readings are saved beside the session as <id>.seat.csv.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import statistics
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import coach_history, power_on
from ..coach import CUES, CoachSettings, IntervalCoach, StrokeCurve, on_samples
from ..metrics import Metrics
from ..settings import zone_tops, zones_from_max

log = logging.getLogger(__name__)

SETTINGS_FIRST_RETRY_S = 10.0  # intervals.icu not reachable: try again after this, then twice as long ...
SETTINGS_RETRY_S = 300.0  # ... up to this
INTERVALS_AGAIN_S = 86400.0  # read once more after a day: your FTP moves while the Pi stays on
WORKOUT_CHECK_S = 3.0
SEAT_WRITE_S = 1.0
HISTORY_IDLE_S = 20.0  # no stroke for this long: the saved rows may be read again


class CoachOutput:
    name = "coach"

    def __init__(
        self,
        ftp_w: int = 0,
        sensitivity: str = "normal",
        w_prime_j: int = 0,
        max_hr: int = 0,
        weight_kg: float = 0.0,
        hr_zones: str = "",
        sessions_dir: Path | None = None,
        workouts_dir: str = "",
        seat_sensor: str = "auto",
        seat_pod: tuple[Any, ...] = (None, None, ""),  # radio, scan hub, address, own addresses: "pod"
        technique_level: str = "easy",
        pod_beside: bool = False,
        raw_data: bool = False,  # keep the seat readings beside each session (sessions.raw_data)
        intervals: Any = None,  # uploads.IntervalsIcu, for FTP, W' and zones; None: not used
        current_session: Callable[[], tuple[str, float] | None] | None = None,
        battery_notes: Callable[[], list[str]] | None = None,  # low batteries, for the findings
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # What the coach learns from the saved rows. Reading them takes about 0.5 s per pass on a Pi 3B
        # with 120 sessions, and a new coach session made three passes on the event loop, at its first
        # stroke (K4, code review 14 Dec 2026). Once running, it is read in a thread when a session is
        # added, and the coach takes the copy; before that (tests, tools) it is read when asked.
        self.sessions_dir = sessions_dir
        self._history: dict[str, Any] | None = None
        self._history_ready = False
        self._history_key: tuple[float, int] | None = None
        reference = None
        if sessions_dir is not None:

            def reference() -> dict[str, Any] | None:
                if self._history_ready or self.sessions_dir is None:
                    return self._history
                return coach_history.latest_fresh_easy(self.sessions_dir)

        self.coach = IntervalCoach(
            CoachSettings(sensitivity=sensitivity, technique_level=technique_level),
            ftp=ftp_w or None,
            reference=reference,
        )
        self.coach.w_prime = float(w_prime_j) if w_prime_j else None
        self.coach.weight_kg = float(weight_kg)
        self.fixed_ftp = bool(ftp_w)
        self.fixed_w_prime = bool(w_prime_j)
        self.ftp_from = "settings" if ftp_w else None
        self.w_prime_from = "settings" if w_prime_j else None
        self.max_hr = max_hr or None
        self.fixed_max_hr = bool(max_hr)
        self.zones_from: str | None = None
        tops = zone_tops(hr_zones) if hr_zones.strip() else None
        self.fixed_zones = tops is not None
        if tops is not None:
            self._use_zones(tops, None, "settings")
        elif max_hr:
            self._use_zones(zones_from_max(max_hr), None, "max heart rate")
        self.intervals = intervals
        self.current_session = current_session
        self.battery_notes = battery_notes
        self.clock = clock
        self.workouts = None
        if workouts_dir:
            from ..workout import Folder

            self.workouts = Folder(workouts_dir)
        self.seat: Any = None  # seat.SeatSensor or seat_pod.PodSeatSensor
        self.seat_writer = None
        self.pod: Any = None  # the seat pod: self.seat, or one recorded beside the lidar (pod_beside)
        self.pod_writers: list[Any] = []  # the pod's samples beside the session; beside a lidar its seat too
        if seat_sensor != "off" and sessions_dir is not None:
            from ..seat import SeatSensor, SeatWriter

            if seat_sensor == "pod":
                from ..seat_pod import PodSeatSensor

                self.seat = self.pod = PodSeatSensor(*seat_pod)
            else:
                self.seat = SeatSensor(seat_sensor)
                if pod_beside and raw_data:
                    from ..seat_pod import PodBesideWriter, PodSeatSensor

                    self.pod = PodSeatSensor(*seat_pod)
                    self.pod_writers.append(PodBesideWriter(str(sessions_dir), self.pod))
            if self.pod is not None and raw_data:
                from ..seat_pod import PodSamplesWriter

                self.pod_writers.append(PodSamplesWriter(str(sessions_dir), self.pod.samples))
            if raw_data:
                self.seat_writer = SeatWriter(str(sessions_dir), self.seat)
            self.coach.seat_window = self.seat_window
        self.strokes_seen = 0
        self._flag_on = 0.0  # drive flag edges (the source's DRIVE_START / RECOVERY_START)
        self._flag_off = 0.0
        self._prev_off = 0.0
        # a changed FTP and where it came from, while rowing: used from the next session
        self._pending_ftp: tuple[float | None, str | None] | None = None
        self._found: dict[str, Any] = {}  # what intervals.icu had, for when the settings leave it open again
        self._found_at = 0.0  # and when it was read
        self._workouts_dir = workouts_dir
        self._reading: asyncio.Task[None] | None = None
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        await self._refresh_history()
        if self.seat is not None:
            self.seat.start()
        if self.pod is not None and self.pod is not self.seat:
            self.pod.start()
        self._tasks.append(asyncio.create_task(self._housekeeping()))
        self._read_if_needed()

    def _read_if_needed(self) -> None:
        """Ask intervals.icu, and once more a day later, when the settings leave something open."""
        if self.intervals is None or (self.fixed_ftp and self.fixed_w_prime):
            return
        if self._found and self.clock() - self._found_at < INTERVALS_AGAIN_S:
            return
        if self._reading is None or self._reading.done():
            if self._reading in self._tasks:
                self._tasks.remove(self._reading)
            self._reading = asyncio.create_task(self._read_settings())
            self._tasks.append(self._reading)

    def _in_session(self) -> bool:
        """Rowing, or in a rest that is still part of the session."""
        c = self.coach
        if not c.strokes_total or c.last_time is None:
            return False
        return self.clock() - c.last_time <= c.new_session_s

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        if self.seat is not None:
            self.seat.stop()
        if self.pod is not None and self.pod is not self.seat:
            self.pod.stop()

    # ------------------------------------------------------------------ strokes

    def update(self, m: Metrics) -> None:
        if m.drive_start:
            self._flag_on = m.time
        if (m.drive_start or m.stroke_complete) and self.pod is not None:
            self.pod.wake()  # it connects only while rowing
        if m.recovery_start:
            self._prev_off, self._flag_off = self._flag_off, m.time
        if not (m.stroke_complete and m.force_curve_n):
            return
        c = self.coach
        c.set_force_relative(m.capabilities.force_relative)
        if self._pending_ftp is not None and (
            not c.strokes_total or c.last_time is None or m.time - c.last_time > c.new_session_s
        ):
            self._use_ftp(*self._pending_ftp)  # this stroke starts a new session: now it can change
        self.strokes_seen += 1
        force = on_samples(m.force_curve_n, m.stroke_length_cm, m.force_curve_cm)
        on, off = self._flag_on, self._flag_off
        timed = on and off > on and m.time - on < 10
        try:
            self.coach.add(
                StrokeCurve(
                    time=m.time,
                    force_n=force,
                    power_w=m.power_w or 0.0,
                    stroke_rate_spm=m.stroke_rate_spm or 0.0,
                    stroke_length_cm=m.stroke_length_cm or 0.0,
                    work_j=m.work_j or 0.0,
                    stroke_count=m.strokes,
                    heart_rate_bpm=m.heart_rate_bpm or 0,
                    distance_m=m.distance_m,
                    flag_drive_s=off - on if timed else 0.0,
                    flag_recovery_s=on - self._prev_off if timed and 0 < on - self._prev_off < 10 else 0.0,
                    flag_on_t=on if timed else 0.0,
                    # without the flag, the end of the drive alone: enough with the seat sensor
                    flag_off_t=off if timed else m.finish_t or 0.0,
                )
            )
        except Exception:  # the coach must never hold up the other outputs
            log.exception("The coach failed on a stroke")

    def new_session(self) -> None:
        """The session was finished or discarded on the web page: rowing on is a new one."""
        if self.coach.strokes_total:
            self.coach.reset()
        if self._pending_ftp is not None:
            self._use_ftp(*self._pending_ftp)

    # ------------------------------------------------------------------ the session's summary

    def summary(self, first_stroke_time: float) -> dict[str, Any] | None:
        """For recording.Recorder: the coach's summary, its interval times moved to count from the
        recorder's first stroke. None when the coach has no strokes of that session."""
        return self._summary(self.coach, first_stroke_time, self._low_batteries())

    def snapshot(self, first_stroke_time: float) -> Callable[[], dict[str, Any] | None]:
        """The same in two steps, for a save while rowing: the copy now, the work in a thread."""
        coach, notes = self.coach.snapshot(), self._low_batteries()
        return lambda: self._summary(coach, first_stroke_time, notes)

    def _low_batteries(self) -> list[str]:
        if self.battery_notes is None:
            return []
        try:
            return self.battery_notes()
        except Exception:
            log.exception("Listing the low batteries failed")
            return []

    @staticmethod
    def _summary(c: IntervalCoach, first_stroke_time: float, notes: list[str]) -> dict[str, Any] | None:
        if c.first_time is None or not c.strokes_total or (c.last_time or 0) < first_stroke_time:
            return None
        out = c.session_summary()
        shift = c.first_time - first_stroke_time
        if shift < -1.0:  # the coach's session began before the recording's: the two have come apart
            log.warning(
                "The coach's session started %.0f s before the recorded one; earlier efforts left out",
                -shift,
            )
        kept = []
        for i in out.get("intervals") or []:
            if "started_at_s" in i:
                i["started_at_s"] = round(i["started_at_s"] + shift, 1)
                if i["started_at_s"] < -1.0:
                    continue  # rowed before this recording started: it belongs to the one before
            kept.append(i)
        out["intervals"] = kept
        if notes:
            out["findings"] = [*(out.get("findings") or []), *notes]
        return out

    # ------------------------------------------------------------------ around the coach

    def seat_window(self, start: float, end: float) -> list[tuple[float, float]]:
        """The seat sensor's readings between two times: (time, cm; most at the front)."""
        from ..seat import good

        if self.seat is None:
            return []
        return [(r[1], float(r[2])) for r in self.seat.since(0, start) if r[1] <= end and good(r[2], r[3])]

    def easy_now(self) -> bool:
        """Whether the last strokes were Easy rowing, and no effort (the handle phone's thin line)."""
        from ..coach import stroke_power

        c = self.coach
        if not self.strokes_seen or not c.ready or c.effort is not None or not c.recent:
            return False
        return c.intensity(statistics.median(stroke_power(r) for r in c.recent)) == "Easy"

    def _sessions_key(self) -> tuple[float, int] | None:
        """Changes when a session file is added, moved or removed (the folder's mtime and size)."""
        try:
            st = self.sessions_dir.stat() if self.sessions_dir is not None else None
        except OSError:
            return None
        return (st.st_mtime, st.st_nlink) if st else None

    async def _refresh_history(self) -> None:
        if self.sessions_dir is None:
            return
        key = self._sessions_key()
        if self._history_ready and key == self._history_key:
            return
        directory = self.sessions_dir
        try:
            self._history = await asyncio.to_thread(coach_history.latest_fresh_easy, directory)
        except Exception:
            log.exception("Reading what the coach learned from the saved rows failed")
            return
        self._history_key, self._history_ready = key, True

    async def _housekeeping(self) -> None:
        while True:
            c = self.coach
            if c.last_time is None or self.clock() - c.last_time > HISTORY_IDLE_S:
                # Only between rows: while rowing the session file is rewritten every minute (so the
                # folder changes), and the coach needs the history only when a session starts.
                try:
                    await self._refresh_history()
                except Exception:
                    log.exception("Refreshing the coach's history failed")
            if self._found and not self._in_session():
                self._read_if_needed()
            try:  # each on its own: a workout file that trips must not stop the seat's rows being saved
                if self.workouts is not None:
                    self.workouts.tick(self.coach, self.clock())
            except Exception:
                log.exception("Checking the workouts folder failed")
            try:
                if self.seat_writer is not None:
                    current = self.current_session() if self.current_session else None
                    await asyncio.to_thread(self.seat_writer.update, current)
                    for w in self.pod_writers:
                        await asyncio.to_thread(w.update, current)
            except Exception:
                log.exception("Saving the seat sensor's rows failed")
            await asyncio.sleep(min(WORKOUT_CHECK_S, SEAT_WRITE_S) if self.seat_writer else WORKOUT_CHECK_S)

    async def _read_settings(self) -> None:
        """FTP, W' and heart-rate zones from intervals.icu (SmartRowBridge's _ftp_loop)."""
        if not self.intervals.configured():
            return
        import aiohttp

        await power_on.network()
        wait_s = min(SETTINGS_FIRST_RETRY_S, SETTINGS_RETRY_S)
        warned = False
        while True:
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
                    found = await self.intervals.rowing_settings(http)
                break
            except Exception as exc:  # offline: the coach carries on without them for now
                if not warned:
                    log.warning(
                        "Could not read the rowing settings from intervals.icu (trying again): %s",
                        exc,
                    )
                    warned = True
                await asyncio.sleep(wait_s)
                wait_s = min(wait_s * 2, SETTINGS_RETRY_S)
        while self._found and self._in_session():  # read again: the zones don't move under the rower
            await asyncio.sleep(WORKOUT_CHECK_S)
        self.apply_intervals(found)

    def apply_intervals(self, found: dict[str, Any]) -> None:
        """What intervals.icu has, where the settings leave it open: the settings come first."""
        self._found, self._found_at = dict(found), self.clock()
        if found.get("w_prime") and not self.fixed_w_prime:
            self.coach.w_prime = found["w_prime"]
            self.w_prime_from = "intervals.icu"
            log.info("Rowing W' from intervals.icu: %.1f kJ", found["w_prime"] / 1000)
        if found.get("max_hr") and not self.fixed_max_hr:
            self.max_hr = int(found["max_hr"])
        zones = found.get("hr_zones")
        if zones and not self.fixed_zones:
            self._use_zones(zones["tops"], zones.get("names"), "intervals.icu")
        elif self.zones_from in (None, "max heart rate") and self.max_hr:
            self._use_zones(zones_from_max(self.max_hr), None, "max heart rate")
        elif self.coach.hr_zones is not None:
            self.coach.hr_zones["max_hr"] = self.max_hr
        if found.get("ftp") and not self.fixed_ftp:
            self._want_ftp(found["ftp"], "intervals.icu")

    def _want_ftp(self, ftp: float | None, source: str | None) -> None:
        self._pending_ftp = None
        if ftp == self.coach.ftp:
            self.ftp_from = source
        elif self.coach.strokes_total:
            # Mid-row (intervals.icu reached late, or a setting changed): the zones and what counts as
            # an effort would move under the rower (code review, 14 Dec 2026). From the next session on.
            self._pending_ftp = (ftp, source)
            log.info("Rowing FTP from %s: %s W, used from the next session", source or "nowhere", ftp)
        else:
            self._use_ftp(ftp, source)

    def _use_ftp(self, ftp: float | None, source: str | None) -> None:
        self.coach.ftp = ftp
        self.ftp_from = source
        self._pending_ftp = None
        log.info("Rowing FTP from %s: %s W", source or "nowhere", ftp)

    def use_settings(
        self,
        ftp_w: int,
        sensitivity: str,
        w_prime_j: int,
        max_hr: int,
        weight_kg: float,
        hr_zones: str,
        technique_level: str,
        workouts_dir: str,
    ) -> None:
        """Changed settings while Oarlink runs (live_settings.py), with the same order as at the start:
        the settings first, then intervals.icu, then what follows from the maximum heart rate."""
        c = self.coach
        c.settings = dataclasses.replace(c.settings, sensitivity=sensitivity, technique_level=technique_level)
        c.weight_kg = float(weight_kg)
        self.fixed_ftp, self.fixed_w_prime = bool(ftp_w), bool(w_prime_j)
        c.w_prime = float(w_prime_j) if w_prime_j else None
        self.w_prime_from = "settings" if w_prime_j else None
        self.max_hr = max_hr or None
        self.fixed_max_hr = bool(max_hr)
        tops = zone_tops(hr_zones) if hr_zones.strip() else None
        self.fixed_zones = tops is not None
        c.hr_zones, self.zones_from = None, None
        if tops is not None:
            self._use_zones(tops, None, "settings")
        elif max_hr:
            self._use_zones(zones_from_max(max_hr), None, "max heart rate")
        if ftp_w:
            self._want_ftp(ftp_w, "settings")
        elif not self._found.get("ftp"):
            self._want_ftp(None, None)
        if self._found:
            self.apply_intervals(self._found)
        else:
            self._read_if_needed()
        if workouts_dir != self._workouts_dir:
            from ..workout import Folder

            self._workouts_dir = workouts_dir
            self.workouts = Folder(workouts_dir) if workouts_dir else None

    def use_person(self, sessions_dir: Path, intervals: Any) -> None:
        """Someone else rows (people.py): their saved strokes and their intervals.icu; their numbers
        come with use_settings. While a session is rowed, the strokes compared with stay till the next."""
        self.sessions_dir = sessions_dir
        self.intervals = intervals
        self._found = {}
        self._history_key, self._history = None, None
        self._history_ready = False
        if self._reading is not None:
            self._reading.cancel()
            self._reading = None
        if not self.coach.strokes_total:
            self.coach.reset()  # nothing rowed yet: it takes the other's Easy stroke at once

    def _use_zones(self, tops: list[int], names: list[str] | None, source: str) -> None:
        names = list(names or [])[: len(tops)]
        names += [f"Z{i + 1}" for i in range(len(names), len(tops))]
        self.coach.hr_zones = {"tops": list(tops), "names": names, "max_hr": self.max_hr}
        self.zones_from = source
        log.info("Heart-rate zones from %s: %s bpm", source, "/".join(map(str, tops)))

    # ------------------------------------------------------------------ status

    def page_state(self) -> dict[str, Any] | None:
        """The coach's whole state for the coach page (as SmartRowBridge's status file had it);
        None until a stroke with a force curve has come in."""
        if not self.strokes_seen:
            return None
        port = self.seat.port if self.seat is not None else None
        # seat_sensor: one is there, so the page waits for its rhythm bar instead of the pulley's
        return {**self.coach.state(self.clock()), "seat_sensor": bool(port) and port != "pod not found"}

    def status(self) -> dict[str, Any]:
        if not self.strokes_seen:
            return {
                "waiting": "for strokes with a force curve (SmartRow, Concept2, SkillRow, flywheel sensor)",
                **self.numbers(),
            }
        state = self.coach.state(self.clock())
        live = state.get("live") or {}
        cue = live.get("cue") if live else state.get("cue")
        last = state.get("last") or {}
        return {
            "mode": state["mode"],
            "ftp": state["ftp"],
            "steady_power_w": state["steady_power_w"],
            "intervals": state["intervals"],
            "intensity": live.get("intensity") or state.get("intensity"),
            "cue": CUES.get(cue) if cue else None,
            "drift": state.get("drift"),
            "waiting": None if live else state.get("waiting"),
            "easy_reference": state.get("easy_reference"),
            "rhythm": state.get("rhythm"),
            "workout": state.get("workout"),
            "live": {k: live[k] for k in ("index", "elapsed_s", "strokes", "power_w", "finish_pct")}
            if live
            else None,
            "last": {k: last.get(k) for k in ("index", "intensity", "duration_s", "power_w", "rating")}
            if last
            else None,
            "seat_sensor": (self.seat.port or "looking") if self.seat is not None else None,
            "pod_beside": (self.pod.port or "looking") if self.pod not in (None, self.seat) else None,
            **self.numbers(),
        }

    def numbers(self) -> dict[str, Any]:
        """FTP, W', max heart rate and zones in use, and where each came from (the settings page)."""
        zones = self.coach.hr_zones
        return {
            "ftp_w": round(self.coach.ftp) if self.coach.ftp else None,
            "ftp_from": self.ftp_from,
            "ftp_next_w": round(self._pending_ftp[0]) if self._pending_ftp and self._pending_ftp[0] else None,
            "w_prime_j": round(self.coach.w_prime) if self.coach.w_prime else None,
            "w_prime_from": self.w_prime_from,
            "max_hr": self.max_hr,
            "max_hr_from": None if not self.max_hr else "settings" if self.fixed_max_hr else "intervals.icu",
            "hr_zone_tops": zones["tops"] if zones else None,
            "hr_zones_from": self.zones_from,
        }

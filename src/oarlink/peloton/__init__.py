# SPDX-License-Identifier: GPL-3.0-only
"""Peloton's row classes for Oarlink: ported from SmartRowBridge (GPL-3.0), off by default.

The jobs SmartRowBridge ran on systemd timers run here inside the service (PelotonJobs): your workout
history some minutes after each row, new classes weekly (Sunday about 04:20), and the skylines on the
intervals.icu calendar daily (about 05:40). Nothing runs without a saved sign-in
(python -m oarlink --setup-peloton).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import plans

log = logging.getLogger(__name__)

CHECK_S = 15 * 60  # how often to look whether a job is due (and whether a row has finished)
WEEKLY_DAY, WEEKLY_AT = 6, (4, 20)  # Sunday 04:20
CALENDAR_AT = (5, 40)


@dataclass
class Paths:
    auth: Path  # /etc/oarlink/peloton-auth.json
    cache: Path  # /var/lib/oarlink/peloton-cache
    index: Path  # /var/lib/oarlink/peloton/classes.json
    sessions: Path | None  # Oarlink's saved sessions, to link the classes you rowed


def last_planned(now: datetime, weekday: int | None, at: tuple[int, int]) -> datetime:
    """The latest time at or before `now` that a job planned at `at` (on `weekday`, or daily) was due."""
    planned = now.replace(hour=at[0], minute=at[1], second=0, microsecond=0)
    if weekday is None:
        return planned - timedelta(days=1) if planned > now else planned
    planned -= timedelta(days=(planned.weekday() - weekday) % 7)
    return planned - timedelta(days=7) if planned > now else planned


def due(now: datetime, last: float, weekday: int | None, at: tuple[int, int]) -> bool:
    """Whether a job has come round since it last ran (at `last`, epoch seconds)."""
    return last < last_planned(now, weekday, at).timestamp()


@dataclass
class PelotonJobs:
    paths: Paths
    calendar: object | None = None  # an IntervalsIcu when the skylines go on its calendar
    check_s: float = CHECK_S
    last_weekly: float = 0.0
    last_calendar: float = 0.0
    said: list[str] = field(default_factory=list)

    async def run(self) -> None:
        state = plans.read_sync(self.paths.index)
        self.last_weekly = float(state.get("classes_at") or 0)
        self.last_calendar = float(state.get("calendar_at") or 0)
        while True:
            try:
                await self.tick()
            except Exception:  # one failed run must not end the jobs
                log.exception("Peloton: a job failed")
            await asyncio.sleep(self.check_s)

    async def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        wall = datetime.fromtimestamp(now)
        p = self.paths
        weekly = due(wall, self.last_weekly, WEEKLY_DAY, WEEKLY_AT)
        result = await asyncio.to_thread(plans.refresh, p.auth, p.cache, p.index, p.sessions, weekly, now)
        if weekly and result in ("updated", "no saved sign-in"):
            self.last_weekly = now
        if result not in ("nothing new", "no saved sign-in", "waiting for a new sign-in"):
            log.info("Peloton: %s", result)
        if self.calendar is not None and due(wall, self.last_calendar, None, CALENDAR_AT):
            await self._calendar(date.fromtimestamp(now))
            self.last_calendar = now
            plans.write_sync(p.index, calendar_at=int(now))

    async def _calendar(self, today: date) -> None:
        import aiohttp

        from ..uploads import IntervalsIcu
        from .calendar import add_skylines

        intervals = self.calendar
        if not isinstance(intervals, IntervalsIcu) or not intervals.configured():
            return
        async with aiohttp.ClientSession() as http:
            try:
                for line in await add_skylines(http, intervals, self.paths.cache, today):
                    log.info("Peloton calendar: %s", line)
            except Exception as exc:  # offline, or intervals.icu said no: next day again
                log.warning("Peloton calendar: %s", exc)

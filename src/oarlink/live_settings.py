# SPDX-License-Identifier: GPL-3.0-only
"""Settings used at once, without a restart (22 Dec 2026).

Until then Oarlink read every setting once, at the start, so filling in a body weight restarted
everything. Only what is built at the start needs that: the rower, the sensors, the radios and what
the apps connect to. The coach's numbers, the uploads, Claude's report and the AI assistants' access
are changed while Oarlink runs. The web page saves each change as it is made; what still waits for a
restart is in `needs_restart` (web/__init__.py), and the page offers one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from .settings import Settings

log = logging.getLogger(__name__)

LIVE = frozenset(
    {
        "coach.ftp_w",
        "coach.w_prime_j",
        "coach.max_hr",
        "coach.weight_kg",
        "coach.hr_zones",
        "coach.sensitivity",
        "coach.technique_level",
        "coach.workouts",
        "sessions.pause_min",
        "uploads.intervals",
        "uploads.intervals_mode",
        "uploads.strava",
        "claude.enabled",
        "claude.model",
        "claude.effort",
        "claude.language",
        "claude.goal",
        "claude.sessions_per_week",
        "mcp.enabled",  # read at each request
    }
)


def changed(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    """The settings ("section.key") that differ between two Settings as dicts."""
    return {
        f"{section}.{key}"
        for section, values in after.items()
        for key, value in values.items()
        if before.get(section, {}).get(key) != value
    }


class ReporterSlot:
    """Claude's reporter as the settings have it now, or None while the reports are off. One
    reporter for as long as Oarlink runs, given new values when they change: a second one beside it
    could write (and pay for) a session's report twice."""

    def __init__(self, make: Callable[[Settings], Any]) -> None:
        self._make = make
        self._kept: Any = None
        self.current: Any = None

    def use(self, s: Settings) -> None:
        made = self._make(s)
        if made is not None and self._kept is not None:
            self._kept.adopt(made)
            made = self._kept
        elif made is not None:
            self._kept = made
        self.current = made

    async def ensure(self, session_id: str) -> dict[str, Any] | None:
        return await self.current.ensure(session_id) if self.current is not None else None

    async def run(self) -> None:
        """Beside the app: the reports that failed for want of a connection, tried again."""
        from .claude_report import WAIT_CHECK_S

        while True:
            if self.current is not None:
                await self.current.check_waiting()
            await asyncio.sleep(WAIT_CHECK_S)


class LiveSettings:
    """Gives changed settings to the parts that run; called by the web page after each save."""

    def __init__(
        self,
        coach: Any = None,  # outputs.coach.CoachOutput
        uploader: Any = None,  # uploads.Uploader
        destinations: Callable[[Settings], list[Any]] | None = None,
        reporter: ReporterSlot | None = None,
        pause: Callable[[float], None] | None = None,  # told how long a pause may last (s)
    ) -> None:
        self.coach = coach
        self.uploader = uploader
        self.destinations = destinations
        self.reporter = reporter
        self.pause = pause

    def __call__(self, s: Settings) -> None:
        if self.pause is not None:
            self.pause(s.sessions.pause_min * 60.0)
        c = s.coach
        if self.coach is not None:
            self.coach.use_settings(
                ftp_w=c.ftp_w,
                sensitivity=c.sensitivity,
                w_prime_j=c.w_prime_j,
                max_hr=c.max_hr,
                weight_kg=c.weight_kg,
                hr_zones=c.hr_zones,
                technique_level=c.technique_level,
                workouts_dir=c.workouts,
            )
        if self.reporter is not None:
            self.reporter.use(s)
        if self.uploader is not None and self.destinations is not None:
            self.uploader.use(self.destinations(s))

# SPDX-License-Identifier: GPL-3.0-only
"""What happens now: the status for the pages (laid out as SmartRowBridge's), for scripts on the Pi, and the
report to send along with a question."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import web

from ..devices_view import plain_name, wake_hint
from ..metrics import SessionState
from .base import Base
from .security import (
    HEALTH,
)

log = logging.getLogger(__name__)


# The source's name as the coach page's header shows it.
SOURCE_LABELS = {"smartrow": "SmartRow", "s4": "WaterRower S4", "ftms": "FTMS rower"}


HEART_RATE_LABELS = {
    "ant_strap": "ANT+ strap",
    "ble_strap": "Bluetooth strap",
    "pm5_app": "via ErgData",
    "rower": "rower",
}


COACH_OFF = "coach off (Settings turns it on)"


COACH_WAITING = "the coach waits for a force curve (SmartRow, Concept2, SkillRow or a flywheel sensor)"


def page_status(
    status: dict[str, Any],
    coach: Callable[[], dict[str, Any] | None] | None,
    now: float | None = None,
    session: dict[str, Any] | None = None,
    kind: str = "auto",
) -> dict[str, Any]:
    """Oarlink's status (app.App.status_dict) laid out as SmartRowBridge's status file, which the
    coach page reads: stage, the rower's name, metrics under SmartRowBridge's names, the coach's
    state (coach.IntervalCoach.state) and the heart-rate strap; `session` is SessionControl.status()
    (the session being rowed, and whether it is drills), None without saved sessions; `kind` is
    the rower in the settings."""
    now = time.time() if now is None else now
    source = status.get("source") or {}
    m = status.get("metrics") or {}
    name = plain_name(str(source.get("name") or ""))
    hr = m.get("heart_rate_bpm") or 0
    coach_state = coach() if coach is not None else None

    def whole(value: Any) -> int:
        return round(value) if value else 0

    made = float(status.get("time", now))
    return {
        "version": 1,
        "time": made,
        "age_s": round(max(0.0, now - made), 1),
        "stage": "connected" if source.get("connected") else "searching",
        "pulley": SOURCE_LABELS.get(name.lower(), name) or None,
        "wake": wake_hint(kind),
        "rowing": m.get("state") == SessionState.ROWING.value,
        "metrics": {
            "elapsed_s": whole(m.get("elapsed_s")),
            "distance_m": whole(m.get("distance_m")),
            "stroke_count": m.get("strokes") or 0,
            "power_w": whole(m.get("power_w")),
            "stroke_rate_spm": m.get("stroke_rate_spm") or 0,
            "pace_s_per_500m": whole(m.get("pace_s_per_500m")),
            "heart_rate_bpm": hr,
            "temperature_c": None if m.get("temperature_c") is None else round(m["temperature_c"], 1),
        },
        "heart_rate": {
            "name": HEART_RATE_LABELS.get(m.get("heart_rate_source") or "", "strap"),
            "connected": True,
        }
        if hr
        else None,
        "coach": coach_state,
        "coach_note": None if coach_state is not None else COACH_OFF if coach is None else COACH_WAITING,
        # targets an FTMS app set (outputs/ftms_ble.py), shown under the live numbers
        "app_targets": [
            f"{d['label']}: {t}"
            for out in (status.get("outputs") or {}).values()
            if isinstance(out, dict)
            for d in out.get("devices") or []
            for t in d.get("targets") or []
        ],
        "uploads": None,
        "drill": bool(session and session.get("drill")),
        "session": session,
    }


class Live(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get = app.router.add_get
        get(HEALTH, self._health)
        get("/status.json", self._page_status)
        get("/api/status", self._get_status)
        get("/api/report", self._diagnosis)

    async def _page_status(self, _request: web.Request) -> web.Response:
        control = self.session_control.status() if self.session_control is not None else None
        status = self.status()
        out = page_status(status, self.coach, session=control, kind=self.settings.source.kind)
        problems = self._problems(status, control)
        if problems:
            out["problems"] = problems
        out["batteries"] = self._battery_list()
        if self.people is not None and self.people.several():
            out["people"] = self._people_state()
        if self.handle is not None:
            phone = self.handle.status()
            out["phone"] = {
                "connected": phone["connected"],
                "stopped": phone["stopped"],
                "rhythm": self.handle.rhythm(),
            }
        return self._json(out)

    async def _get_status(self, _request: web.Request) -> web.Response:
        data = dict(self.status())
        data["batteries"] = self._battery_list()
        return self._json(data)

    async def _health(self, _request: web.Request) -> web.Response:
        from .. import __version__

        state = (self.status().get("metrics") or {}).get("state")
        return self._json(
            {
                "ok": True,
                "version": __version__,
                "state": state,
                "session_running": self._session_running(),
            }
        )

    async def _diagnosis(self, _request: web.Request) -> web.Response:
        """One text file to send along with a question (diagnosis.py)."""
        from .. import diagnosis

        control = self.session_control.status() if self.session_control is not None else None
        status = self.status()
        problems = self._problems(status, control)
        state = Path(self.settings.sessions.directory).parent

        def work() -> str:
            return diagnosis.report(self.settings, status, problems, self.list_radios(), state)

        name = f"oarlink-report-{datetime.now():%Y-%m-%d}.txt"
        return web.Response(
            text=await asyncio.to_thread(work),
            content_type="text/plain",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

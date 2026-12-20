# SPDX-License-Identifier: GPL-3.0-only
"""What the web page can do with the session being rowed: mark it as drills, discard it, or
finish it (saved as complete at once, so it is uploaded straight away).

SmartRowBridge had these on its screen's buttons (bridge.py _handle_request: B held for drills,
X held to discard, Y for done); Oarlink has them on the coach page, behind the PIN.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from .recording import Recorder

log = logging.getLogger(__name__)

ACTIONS = ("drill", "discard", "finish")


class SessionControl:
    def __init__(
        self,
        recorder: Recorder,
        new_coach_session: Callable[[], None] | None = None,
    ) -> None:
        self.recorder = recorder
        self.new_coach_session = new_coach_session  # outputs/coach.py new_session

    def status(self) -> dict[str, Any]:
        r = self.recorder
        out: dict[str, Any] = {"session": r.id, "strokes": r.status()["strokes"], "drill": r.drill_on()}
        so_far = r.so_far()
        if so_far is not None:  # the page's TIME and metres: the session's, not the rower's totals
            out["elapsed_s"], out["distance_m"] = so_far
        if r.save_error:
            out["save_error"] = r.save_error
        return out

    def act(self, action: str, on: bool = True) -> dict[str, Any]:
        """One of ACTIONS; returns what happened, for the page to say."""
        if action == "drill":
            done = self.recorder.set_drill(on)
            log.info("Session marked as %s (web page)", "drills" if done else "not drills")
            return {"action": action, "drill": done, "session": self.recorder.id}
        if action == "discard":
            session, uploaded = self.recorder.discard()
            self._new_coach_session()
            return {"action": action, "session": session, "uploaded": uploaded}
        if action == "finish":
            session = self.recorder.finish()
            if session is not None:
                log.info("Session %s finished (web page)", session)
            self._new_coach_session()
            if session is not None and session in self.recorder.unsaved():
                # Not on the card (full, read-only): held and tried again; the page must not say "saved".
                return {
                    "action": action,
                    "session": session,
                    "saved": False,
                    "error": self.recorder.save_error,
                }
            return {"action": action, "session": session, "saved": session is not None}
        raise ValueError(f"unknown action {action!r}")

    def _new_coach_session(self) -> None:
        if self.new_coach_session is not None:
            try:
                self.new_coach_session()
            except Exception:
                log.exception("Starting a new coach session failed")

# SPDX-License-Identifier: GPL-3.0-only
"""Who rows (oarlink/people.py): choosing with a tile, and the list in Settings."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from aiohttp import web

from ..people import PeopleError
from .base import SESSION_RUNNING, Base

log = logging.getLogger(__name__)


class WhoRows(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        get("/api/people", self._people_list)
        post("/api/people/choose", self._choose_person)
        post("/api/people/add", self._add_person)
        post("/api/people/rename", self._rename_person)
        post("/api/people/remove", self._remove_person)

    async def _people_list(self, _request: web.Request) -> web.Response:
        if self.people is None:
            return self._json({"current": None, "ask": False, "list": []})
        return self._json(self._people_state())

    async def _choose_person(self, request: web.Request) -> web.Response:
        """Who rows: from now on their coach's numbers, sessions and links. With a session going on of
        someone else the page has asked what it is: theirs after all ("mine"), or "done"."""
        body = await self._body(request)
        person, row = str(body.get("person", "")), body.get("row")
        if self.people is None or not self.people.known(person):
            return self._json({"error": "That person isn't there any more."}, 404)
        async with self._saving:
            if person != self.people.current:
                if self._session_running() and row not in ("mine", "done"):
                    return self._json({"error": SESSION_RUNNING, "session_running": True}, 409)
                if self._session_running() and row == "done":
                    self.session_control.act("finish")
                try:
                    new = await asyncio.to_thread(self.people.switch, person, self.settings)
                    await self._use(new)
                except (PeopleError, OSError, ValueError) as exc:
                    return self._json({"error": f"could not save it on the Pi ({exc})"}, 500)
                self.people.current = person  # (the live settings did so already)
                self.strava.directory = self.links_dir
            self.people.chosen()
        return self._json({"ok": True, **self._people_state()})

    async def _with_people(
        self, request: web.Request, work: Callable[[Any, dict[str, Any]], Any]
    ) -> web.Response:
        body = await self._body(request)
        if self.people is None:
            return self._json({"error": "Sessions are not saved on this Pi: turn that on first."}, 409)
        try:
            await asyncio.to_thread(work, self.people, body)
        except PeopleError as exc:
            return self._json({"error": str(exc)}, 400)
        except OSError as exc:
            return self._json({"error": f"could not save it on the Pi ({exc})"}, 500)
        return self._json({"ok": True, **self._people_state()})

    async def _add_person(self, request: web.Request) -> web.Response:
        return await self._with_people(
            request, lambda p, b: p.add(str(b.get("name", "")), str(b.get("own", "")))
        )

    async def _rename_person(self, request: web.Request) -> web.Response:
        return await self._with_people(
            request, lambda p, b: p.rename(str(b.get("person", "")), str(b.get("name", "")))
        )

    async def _remove_person(self, request: web.Request) -> web.Response:
        return await self._with_people(request, lambda p, b: p.remove(str(b.get("person", ""))))

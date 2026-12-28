# SPDX-License-Identifier: GPL-3.0-only
"""Linking intervals.icu, Strava, Claude, Peloton and the MQTT broker (oarlink/connections.py)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from typing import Any

from aiohttp import web

from .. import settings as settings_mod
from .base import Base

log = logging.getLogger(__name__)


# Links of your own; the other services are the same for everyone who rows here
PERSONAL_LINKS = ("intervals", "strava")


class Links(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        get("/api/links", self._links)
        post("/api/link/intervals", self._link_intervals)
        post("/api/link/claude", self._link_claude)
        post("/api/link/strava", self._link_strava)
        post("/api/link/strava/pasted", self._link_strava_pasted)
        post("/api/link/forget", self._link_forget)
        post("/api/link/mqtt", self._link_mqtt)
        post("/api/link/peloton", self._link_peloton)
        get("/strava/callback", self._strava_callback)

    async def _links(self, _request: web.Request) -> web.Response:
        from ..connections import linked

        return self._json(linked(self.secrets_dir, self.links_dir))

    async def _turn_on(self, section: str, key: str) -> None:
        """A link just made: switch its use on in the settings, and use it."""
        async with self._saving:
            current = asdict(self.settings)
            current[section][key] = True
            await self._use(settings_mod.from_dict(current))

    async def _link(
        self,
        request: web.Request,
        make: Callable[[dict[str, Any]], Awaitable[str | None]],
        section: str,
        key: str,
    ) -> web.Response:
        from ..connections import LinkError

        body = await self._body(request)
        try:
            name = await make(body)
            await self._turn_on(section, key)
        except LinkError as exc:
            return self._json({"error": str(exc)}, 400)
        except (OSError, ValueError) as exc:
            return self._json({"error": f"could not save it on the Pi ({exc})"}, 500)
        return self._json({"ok": True, "name": name, "needs_restart": self.needs_restart()})

    async def _link_intervals(self, request: web.Request) -> web.Response:
        from ..connections import link_intervals

        return await self._link(
            request,
            lambda b: link_intervals(self.links_dir, str(b.get("api_key", ""))),
            "uploads",
            "intervals",
        )

    async def _link_claude(self, request: web.Request) -> web.Response:
        from ..connections import link_claude

        async def make(b: dict[str, Any]) -> None:
            await link_claude(self.secrets_dir, str(b.get("api_key", "")), self.settings.claude.model)

        return await self._link(request, make, "claude", "enabled")

    async def _link_strava(self, request: web.Request) -> web.Response:
        """Start Strava's authorisation: the address to open, coming back to /strava/callback here."""
        from ..connections import LinkError

        body = await self._body(request)
        redirect = f"{request.scheme}://{request.host}/strava/callback"
        try:
            url = self.strava.start(
                str(body.get("client_id", "")), str(body.get("client_secret", "")), redirect
            )
        except LinkError as exc:
            return self._json({"error": str(exc)}, 400)
        return self._json({"ok": True, "url": url})

    async def _link_strava_pasted(self, request: web.Request) -> web.Response:
        async def make(b: dict[str, Any]) -> str:
            return await self.strava.finish_pasted(
                str(b.get("client_id", "")), str(b.get("client_secret", "")), str(b.get("address", ""))
            )

        return await self._link(request, make, "uploads", "strava")

    async def _strava_callback(self, request: web.Request) -> web.StreamResponse:
        """Where Strava sends the browser back: finish, then the settings page with the outcome.
        The login cookie doesn't come along (SameSite=Strict, and this comes from strava.com): the
        one-time state, handed out to a logged-in page minutes ago, stands in for it."""
        from ..connections import LinkError

        q = request.query
        state = q.get("state", "")
        if q.get("error"):
            outcome = "refused"
        elif not self.strava.pending_for(state):
            outcome = "expired"
        else:
            try:
                await self.strava.finish(state, q.get("code", ""), q.get("scope", ""))
                await self._turn_on("uploads", "strava")
                outcome = "linked"
            except (LinkError, OSError, ValueError) as exc:
                log.warning("Strava link failed: %s", exc)
                outcome = "failed"
        raise web.HTTPFound(f"/settings?strava={outcome}#uploads")

    async def _link_peloton(self, request: web.Request) -> web.Response:
        from ..connections import link_peloton

        return await self._link(
            request, lambda b: link_peloton(self.secrets_dir, str(b.get("pasted", ""))), "peloton", "enabled"
        )

    async def _link_mqtt(self, request: web.Request) -> web.Response:
        """The broker's password: saved, then used after a restart, as the broker itself."""
        from ..connections import LinkError, save_mqtt_password

        try:
            await asyncio.to_thread(
                save_mqtt_password, self.secrets_dir, str((await self._body(request)).get("password", ""))
            )
        except LinkError as exc:
            return self._json({"error": str(exc)}, 400)
        if self.settings.mqtt.enabled:
            self._also_waiting.add("mqtt.password")
        return self._json({"ok": True, "needs_restart": self.needs_restart()})

    async def _link_forget(self, request: web.Request) -> web.Response:
        from ..connections import LinkError, forget

        service = str((await self._body(request)).get("service", ""))
        try:
            forget(self.links_dir if service in PERSONAL_LINKS else self.secrets_dir, service)
        except LinkError as exc:
            return self._json({"error": str(exc)}, 400)
        self._apply()  # no key: no report, no upload
        return self._json({"ok": True})

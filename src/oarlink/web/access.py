# SPDX-License-Identifier: GPL-3.0-only
"""Who gets in: the check every request goes through, logging in and out, and the PIN."""

from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import asdict
from typing import Any
from urllib.parse import quote

from aiohttp import web

from .. import settings as settings_mod
from .base import Base
from .pin_guard import MAX_FAILURES
from .security import (
    COOKIE,
    HEALTH,
    LOGIN_S,
    OPEN,
    RENEW_S,
    RESTORE,
    SECURITY_HEADERS,
    from_this_pi,
    hash_pin,
    host_allowed,
    token_hash,
    valid_pin,
    verify_pin,
)

log = logging.getLogger(__name__)


class Access(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        get("/api/login", self._login_state)
        post("/api/login", self._login)
        post("/api/logout", self._logout)
        post("/api/logout/others", self._logout_others)
        post("/api/pin", self._change_pin)
        post("/api/setup/pin", self._first_pin)

    @web.middleware
    async def _guard(self, request: web.Request, handler: Any) -> web.StreamResponse:
        try:
            response = await self._checked(request, handler)
        except web.HTTPException as exc:  # a 404, Strava's redirect
            exc.headers.update(SECURITY_HEADERS)
            raise
        for name, value in SECURITY_HEADERS.items():
            if name != "Cache-Control" or name not in response.headers:
                response.headers[name] = value
        return response

    async def _checked(self, request: web.Request, handler: Any) -> web.StreamResponse:
        if not host_allowed(request.host, self.names):
            log.warning("Refused a request for host %r (not this Pi)", request.host)
            return web.Response(status=421, text="Misdirected request: open Oarlink by the Pi's address")
        if request.method == "POST":
            origin = request.headers.get("Origin")
            # An AI assistant's MCP client is no browser and sends no Origin; one that does must be ours
            mcp_client = request.path == "/mcp" and origin is None
            if not mcp_client and origin != f"{request.scheme}://{request.host}":
                return self._json({"error": "cross-site request refused"}, 403)
            wanted = "application/zip" if request.path == RESTORE else "application/json"
            if request.content_type != wanted:  # neither can come from another site's plain form
                return self._json({"error": f"{wanted} only"}, 415)
        key = self._login_of(request)
        way = "GET" if request.method == "HEAD" else request.method
        if (
            key is None
            and (way, request.path) not in OPEN
            and not (request.path == HEALTH and from_this_pi(request.remote))
        ):
            return self._log_in_first(request)
        response: web.StreamResponse = await handler(request)
        if key is not None and self._logins.get(key, float("inf")) < self.wall_clock() + LOGIN_S - RENEW_S:
            self._logins[key] = self.wall_clock() + LOGIN_S
            await asyncio.to_thread(self._write_logins)
            self._set_cookie(response, request.cookies[COOKIE])
        return response

    def _log_in_first(self, request: web.Request) -> web.Response:
        """A page goes to the login (or, on a new Oarlink, the setup), which comes back to it; data is
        refused, and the page that asked goes there itself (to-login.js)."""
        new = not self.settings.web.pin_hash
        page = request.method == "GET" and (
            request.path in ("/", "/settings", "/devices", "/handle")
            or "text/html" in request.headers.get("Accept", "")
        )
        if not page:
            return self._json({"error": "log in first", **({"no_pin": True} if new else {})}, 401)
        to = "/setup" if new else f"/login?next={quote(request.path_qs, safe='')}"
        return web.Response(status=302, headers={"Location": to})

    def _write_logins(self) -> None:
        from ..recording import write_json

        try:
            with self._logins_lock:
                write_json(self._logins_path, dict(self._logins))
        except OSError as exc:  # the login still works until Oarlink restarts
            log.warning("Could not keep the logins in %s: %s", self._logins_path, exc)

    async def _log_in(self, response: web.Response) -> None:
        token = secrets.token_urlsafe(32)
        now = self.wall_clock()
        self._logins = {k: v for k, v in self._logins.items() if v > now}
        self._logins[token_hash(token)] = now + LOGIN_S
        await asyncio.to_thread(self._write_logins)
        self._set_cookie(response, token)

    @staticmethod
    def _set_cookie(response: web.StreamResponse, token: str) -> None:
        response.set_cookie(COOKIE, token, max_age=LOGIN_S, httponly=True, samesite="Strict", path="/")

    async def _login_state(self, request: web.Request) -> web.Response:
        """For the login and setup pages, which open without a login."""
        mine, now = self._login_of(request), self.wall_clock()
        others = sum(ends > now for key, ends in self._logins.items() if key != mine)
        return self._json(
            {
                "pin_set": bool(self.settings.web.pin_hash),
                "logged_in": mine is not None,
                **({"other_devices": others} if mine is not None else {}),
            }
        )

    async def _wrong_pin(self, request: web.Request, pin: str) -> web.Response | None:
        """Check the PIN; the answer for a wrong one, or for one that comes too soon."""
        who = request.remote or "?"
        if (wait := self.pins.wait_s(who)) > 0:
            return self._json({"error": "too many wrong PINs; try again in a minute", "wait_s": wait}, 429)
        left = self.pins.begin(who)
        async with self._checking:
            ok = await asyncio.to_thread(verify_pin, pin, self.settings.web.pin_hash)
        if ok:
            self.pins.right(who)
            return None
        self.pins.wrong(who)
        wait = self.pins.wait_s(who)
        if left == 0:
            log.warning("Web login locked for %d s for %s after %d wrong PINs", wait, who, MAX_FAILURES)
        return self._json(
            {"error": "wrong PIN", "tries_left": left, **({"wait_s": wait} if wait else {})}, 401
        )

    async def _login(self, request: web.Request) -> web.Response:
        pin = str((await self._body(request)).get("pin", ""))
        if not self.settings.web.pin_hash:
            return self._json({"error": "no PIN yet: choose one first", "no_pin": True}, 403)
        if (refused := await self._wrong_pin(request, pin)) is not None:
            return refused
        response = self._json({"ok": True})
        await self._log_in(response)
        return response

    async def _first_pin(self, request: web.Request) -> web.Response:
        """The first visit chooses the PIN (only while none is set), and is logged in at once."""
        if self.settings.web.pin_hash:
            return self._json({"error": "a PIN is set already; log in with it"}, 403)
        pin = str((await self._body(request)).get("pin", ""))
        if not valid_pin(pin):
            return self._json({"error": "a PIN is 6 to 12 digits"}, 400)
        pin_hash = await asyncio.to_thread(hash_pin, pin)
        async with self._saving:
            if self.settings.web.pin_hash:  # two visitors at once: the first one's PIN stands
                return self._json({"error": "a PIN is set already; log in with it"}, 403)
            new = settings_mod.from_dict(asdict(self.settings))
            new.web.pin_hash = pin_hash
            try:
                await self._use(new)
            except (OSError, ValueError) as exc:
                return self._json({"error": f"could not save the PIN ({exc})"}, 500)
        log.info("PIN chosen on the web page")
        response = self._json({"ok": True})
        await self._log_in(response)
        return response

    async def _change_pin(self, request: web.Request) -> web.Response:
        """Another PIN, by someone who knows the current one. Every other device logs in again."""
        body = await self._body(request)
        pin = str(body.get("new", ""))
        if not valid_pin(pin):
            return self._json({"error": "A PIN is 6 to 12 digits."}, 400)
        if (refused := await self._wrong_pin(request, str(body.get("pin", "")))) is not None:
            if refused.status == 401:  # that would send the page to the login
                refused.set_status(403)
            return refused
        pin_hash = await asyncio.to_thread(hash_pin, pin)
        async with self._saving:
            new = settings_mod.from_dict(asdict(self.settings))
            new.web.pin_hash = pin_hash
            try:
                await self._use(new)
            except (OSError, ValueError) as exc:
                return self._json({"error": f"could not save the PIN ({exc})"}, 500)
        log.info("PIN changed on the web page")
        return await self._logout_others(request)

    async def _logout_others(self, request: web.Request) -> web.Response:
        """Every device but this one needs the PIN again: a tablet that was lost or given away."""
        mine = self._login_of(request)
        before = len(self._logins)
        self._logins = {k: v for k, v in self._logins.items() if k == mine}
        gone = before - len(self._logins)
        await asyncio.to_thread(self._write_logins)
        log.info("%d other device(s) logged out (web page)", gone)
        return self._json({"ok": True, "logged_out": gone})

    async def _logout(self, request: web.Request) -> web.Response:
        token = request.cookies.get(COOKIE, "")
        if token and self._logins.pop(token_hash(token), None) is not None:
            await asyncio.to_thread(self._write_logins)
        response = self._json({"ok": True})
        response.del_cookie(COOKIE, path="/")
        return response

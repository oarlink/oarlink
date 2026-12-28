# SPDX-License-Identifier: GPL-3.0-only
"""AI assistants (oarlink/mcp_server.py): their door, and their keys in Settings."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from aiohttp import web

from .base import Base

log = logging.getLogger(__name__)


class Assistants(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        post("/mcp", self._mcp)
        get("/mcp", self._mcp_get)
        get("/api/mcp", self._mcp_status)
        post("/api/mcp/key", self._mcp_key)
        post("/api/mcp/remove", self._mcp_remove)

    async def _mcp(self, request: web.Request) -> web.Response:
        """The MCP server (mcp_server.py): on, from the home network, with the key."""
        from .. import mcp_server

        if not self.settings.mcp.enabled or self.sessions is None:
            return self._json({"error": "AI assistants are off in Oarlink's Settings"}, 404)
        if not mcp_server.from_home(request.remote):
            log.warning("Refused an MCP request from %s (not the home network)", request.remote)
            return self._json({"error": "only from the home network"}, 403)
        header = request.headers.get("Authorization", "")
        if (whose := await asyncio.to_thread(self._whose_key, header)) is None:
            return web.json_response({"error": "the key from Settings, AI assistants, please"}, status=401,
                                     headers={"WWW-Authenticate": 'Bearer realm="oarlink"'})  # fmt: skip
        links, folder = whose
        try:
            await asyncio.to_thread(mcp_server.note_use, links)
        except OSError as exc:  # the answer matters more than the date
            log.warning("Could not note the MCP key's use: %s", exc)
        try:
            message = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._json(mcp_server._error(None, -32700, "not JSON"), 400)
        if folder not in self._mcp_servers:
            self._mcp_servers[folder] = mcp_server.McpServer(folder, self._views_of(folder))
        answer = await self._mcp_servers[folder].handle(message)
        if answer is None:
            return web.Response(status=202)
        return self._json(answer)

    def _whose_key(self, header: str) -> tuple[Path, Path] | None:
        """Everyone has a key of their own, for their own sessions, whoever rows: the folders with the
        links and the sessions of whose key this is."""
        from .. import mcp_server

        p = self.people
        assert self._sessions_dir is not None
        everyone = (
            [(self.secrets_dir, self._sessions_dir)]
            if p is None
            else [(p.secrets(i), p.folder(i)) for i in p.ids()]
        )
        return next((x for x in everyone if mcp_server.key_ok(x[0], header)), None)

    async def _mcp_get(self, request: web.Request) -> web.Response:
        return web.Response(status=405, headers={"Allow": "POST"})  # no event stream: answers come as JSON

    async def _mcp_status(self, request: web.Request) -> web.Response:
        from .. import mcp_server

        return self._json({"enabled": self.settings.mcp.enabled, **mcp_server.key_info(self.links_dir)})

    async def _mcp_remove(self, request: web.Request) -> web.Response:
        """The key of who rows now removed: their assistants are refused until a new one is made."""
        from .. import mcp_server

        await self._body(request)
        await asyncio.to_thread(mcp_server.remove_key, self.links_dir)
        log.info("The key for AI assistants was removed")
        return self._json({"ok": True})

    async def _mcp_key(self, request: web.Request) -> web.Response:
        """A new key for who rows now, shown once; their old one stops working."""
        from .. import mcp_server

        await self._body(request)
        key = await asyncio.to_thread(mcp_server.new_key, self.links_dir)
        log.info("A new key for AI assistants was made; the old one no longer works")
        return self._json({"key": key})

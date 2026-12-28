# SPDX-License-Identifier: GPL-3.0-only
"""The Devices page: what Oarlink is connected to, and which device it keeps to."""

from __future__ import annotations

import asyncio
import logging

from aiohttp import web

from .. import settings as settings_mod
from .base import Base

log = logging.getLogger(__name__)


# My devices: the setting that holds on to one device of each role (section, field)
HELD = {
    "rower": ("source", "rower_address"),
    "strap": ("heart_rate", "strap_address"),
    "seat_pod": ("coach", "seat_pod_address"),
}


class Devices(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        get("/api/devices", self._devices)
        post("/api/devices/forget", self._forget_device)
        post("/api/devices/only", self._only_device)
        post("/api/forget-rower", self._forget_rower)

    async def _devices(self, _request: web.Request) -> web.Response:
        """What Oarlink is connected to, per role (devices_view.py): the Devices page and setup's check."""
        from .. import devices_view, radio_layout

        control = self.session_control.status() if self.session_control is not None else None
        status = self.status()
        try:
            adapters = await asyncio.to_thread(self.list_radios)
            rows = radio_layout.capacity(settings_mod.from_dict(self._in_use), adapters)
        except Exception as exc:  # a radio named in the settings that isn't there: the rest still shows
            log.warning("Radio places for the Devices page: %s", exc)
            rows = []
        try:
            signals = self.signals() if self.signals is not None else {}
        except Exception:
            log.exception("Reading the signals failed")
            signals = {}
        running = settings_mod.from_dict(self._in_use)  # not what still waits for a restart
        view = devices_view.build(
            status, running, self._battery_list(), rows, self._problems(status, control), signals
        )
        view["known"] = devices_view.known_list(self.known, self.settings) if self.known else []
        view["session_running"] = self._session_running()  # the page asks before a restart
        return self._json(view)

    async def _only_device(self, request: web.Request) -> web.Response:
        """Use only this device for its role (its address in Settings), or any one again (on false).
        Only for a device known by its address; Oarlink restarts to use it."""
        body = await self._body(request)
        role, key, on = body.get("role"), body.get("key"), bool(body.get("on"))
        if role not in HELD or not isinstance(key, str) or not key:
            return self._json({"error": "say which device"}, 400)
        if (rowing := self._rowing(body)) is not None:
            return rowing
        section, field_name = HELD[role]
        return await self._hold(section, field_name, key.upper() if on else "")

    async def _forget_device(self, request: web.Request) -> web.Response:
        """Forget a device in My devices. One the settings hold on to (its address in Settings) is
        let go there too, and Oarlink restarts to look afresh."""
        body = await self._body(request)
        role, key = body.get("role"), body.get("key")
        if self.known is None or role not in HELD or not isinstance(key, str) or not key:
            return self._json({"error": "say which device to forget"}, 400)
        section, field_name = HELD[role]
        held = getattr(getattr(self.settings, section), field_name).upper() == key.upper()
        if held and (rowing := self._rowing(body)) is not None:
            return rowing
        self.known.forget(role, key)
        if not held:
            return self._json({"ok": True, "restarting": False})
        return await self._hold(section, field_name, "")

    async def _forget_rower(self, request: web.Request) -> web.Response:
        """Let go of the rower that was chosen: look for one afresh."""
        if (rowing := self._rowing(await self._body(request))) is not None:
            return rowing
        return await self._hold("source", "rower_address", "")

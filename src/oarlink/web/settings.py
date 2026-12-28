# SPDX-License-Identifier: GPL-3.0-only
"""The settings page: the settings, the radios, restarting and shutting down, and updates."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from typing import Any

from aiohttp import web

from .base import Base

log = logging.getLogger(__name__)

SHUTDOWN_COMMAND = ("systemctl", "poweroff")


def radio_names(adapters: list[Any]) -> list[dict[str, Any]]:
    from ..radio_layout import label

    return [{"name": a.name, "mac": a.mac, "usb": a.usb, "label": label(a)} for a in adapters]


class SettingsPart(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        get("/api/settings", self._get_settings)
        post("/api/radio-plan", self._radio_plan)
        post("/api/settings", self._post_settings)
        post("/api/restart", self._restart)
        post("/api/shutdown", self._shutdown)
        get("/api/update", self._update_status)
        post("/api/system-updates", self._system_updates)
        post("/api/update/check", self._update_check)
        post("/api/update/install", self._update_install)

    async def _get_settings(self, _request: web.Request) -> web.Response:
        data = asdict(self.settings)
        data["web"].pop("pin_hash")
        from ..claude_report import KEY_FILE
        from ..connections import linked

        claude_key = (self.settings_path.parent / KEY_FILE).exists()
        return self._json(
            {
                "settings": data,
                "claude_key_set": claude_key,
                "links": linked(self.secrets_dir, self.links_dir),
                "session_running": self._session_running(),
                "needs_restart": self.needs_restart(),
                **({"settings_problem": self.settings_problem} if self.settings_problem else {}),
            }
        )

    async def _radio_plan(self, request: web.Request) -> web.Response:
        """What would go on which Bluetooth radio with the settings as on the form (not saved)."""
        new = self._merged(await self._body(request))
        if isinstance(new, web.Response):
            return new
        from .. import radio_layout

        adapters = await asyncio.to_thread(self.list_radios)
        try:
            rows = radio_layout.capacity(new, adapters)
        except RuntimeError as exc:
            return self._json({"error": str(exc), "radios": [], "adapters": radio_names(adapters)})
        return self._json({"radios": rows, "adapters": radio_names(adapters)})

    async def _post_settings(self, request: web.Request) -> web.Response:
        changes = await self._body(request)
        async with self._saving:  # one after the other: each change builds on the one before
            new = self._merged(changes)
            if isinstance(new, web.Response):
                return new
            try:
                await self._use(new)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            except OSError as exc:
                log.warning("Could not save the settings: %s", exc)
                return self._json(
                    {"error": f"could not save the settings on the Pi ({exc.strerror or exc})"}, 500
                )
        waiting = self.needs_restart()
        log.info(
            "Settings changed through the web page%s", f"; {len(waiting)} after a restart" if waiting else ""
        )
        saved = asdict(self.settings)
        saved["web"].pop("pin_hash")
        return self._json(
            {
                "ok": True,
                "settings": saved,
                "needs_restart": waiting,
                "session_running": self._session_running(),
            }
        )

    async def _restart(self, request: web.Request) -> web.Response:
        if (rowing := self._rowing(await self._body(request))) is not None:
            return rowing
        self._later(self.restart)
        return self._json({"ok": True, "restarting": True})

    async def _shutdown(self, request: web.Request) -> web.Response:
        if (rowing := self._rowing(await self._body(request))) is not None:
            return rowing
        log.info("Shutting the Pi down (web page)")
        code = await self.run_command(SHUTDOWN_COMMAND)
        if code != 0:
            return self._json({"error": f"shutting down failed ({code})"}, 500)
        return self._json({"ok": True})

    async def _update_status(self, request: web.Request) -> web.Response:
        if self.updater is None:
            return self._json({"error": "updates are not available here"}, 404)
        return self._json(self.updater.status())

    async def _update_check(self, request: web.Request) -> web.Response:
        if self.updater is None:
            return self._json({"error": "updates are not available here"}, 404)
        await self.updater.check()
        return self._json(self.updater.status())

    async def _update_install(self, request: web.Request) -> web.Response:
        """Install the version asked for (a newer one, or the one that ran before)."""
        if self.updater is None:
            return self._json({"error": "updates are not available here"}, 404)
        body = await self._body(request)
        version = str(body.get("version", ""))
        from ..selfupdate import parse_version

        if parse_version(version) is None:
            return self._json({"error": "a version number, please"}, 400)
        if (rowing := self._rowing(body)) is not None:
            return rowing
        log.info("Update to %s asked for (web page)", version)
        why_not = await self.updater.install(version)
        if why_not is not None:
            return self._json({"error": why_not}, 409)
        return self._json({"ok": True, "installing": version})

    async def _system_updates(self, request: web.Request) -> web.Response:
        """The Pi's own security updates, on or off; the helper does it, and the status says how it went."""
        if self.switch_system_updates is None:
            return self._json({"error": "updates are not available here"}, 404)
        on = (await self._body(request)).get("on")
        if not isinstance(on, bool):
            return self._json({"error": "on or off, please"}, 400)
        log.info("The Pi's security updates %s, asked on the web page", "on" if on else "off")
        why_not = await asyncio.to_thread(self.switch_system_updates, on)
        return self._json({"error": why_not}, 409) if why_not else self._json({"ok": True})

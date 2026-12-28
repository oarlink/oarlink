# SPDX-License-Identifier: GPL-3.0-only
"""The web pages: the coach page (live rowing, saved sessions, progress) and the settings page
(status, settings, restart and shut down).

The coach page (coach.html, coach.css, coach.js) is SmartRowBridge's web page, ported; it reads
/status.json four times a second (page_status: Oarlink's status laid out as SmartRowBridge's status
file) and the saved sessions through session_views.py. All of it is read-only.

Security (proposal chapter 11.3):
- everything needs the PIN (6 to 12 digits, chosen on the first visit or with --set-pin), stored
  only as an scrypt hash: a new route is closed unless it is in OPEN. Until 23 Dec 2026 anyone on
  the network could read the sessions, heart rate included. Open are the login and first-time
  setup, the icons, and what has a key of its own (MCP, Strava's way back). Rowing, the apps and
  saving go on without a login: they don't use these pages;
- a login gives an HttpOnly, SameSite=Strict cookie for this device that lasts LOGIN_S from its
  last use and survives restarts (only a hash of it is kept on the Pi, beside the settings);
- only requests addressed to the Pi itself are answered (an IP address, its host name, or
  host.local): a web page elsewhere can't reach it through DNS rebinding;
- every change is a JSON POST (putting sessions back: a zip) whose Origin must be this page (against
  cross-site requests);
- five wrong PINs from one device lock its login for a minute, and many from any devices slow every
  login down (pin_guard.py);
- the pages are static, and the Content-Security-Policy allows no script but this server's own
  files. The settings page puts data in with textContent only. The coach page builds some HTML
  from the Pi's own data, text in it escaped (esc() in coach.js), and sets colours and widths in
  style attributes, so the policy allows inline styles (never inline script); its pictures for
  Strava are blob: images and its keep-the-screen-on video a data: one;
- shutting down runs one fixed command, no shell.

In this folder: security.py and pin_guard.py (what is allowed), access.py (the check of every request, the
login), base.py (what all parts share), and a part per subject: pages, live, people, devices, sessions,
settings, links, assistants, handle. A part adds its own routes; WebServer is all of them together.
"""

from __future__ import annotations

import logging
from pathlib import Path

from aiohttp import web

from .access import Access
from .assistants import Assistants
from .base import page_language
from .devices import Devices
from .handle import Handle
from .links import Links
from .live import COACH_OFF, COACH_WAITING, Live, page_status
from .pages import COACH_JS, Pages
from .people import WhoRows
from .security import (
    COOKIE,
    HEALTH,
    LOGIN_S,
    LOGINS_FILE,
    OPEN,
    RESTORE,
    hash_pin,
    host_allowed,
    token_hash,
    valid_pin,
    verify_pin,
)
from .sessions import Sessions
from .settings import SettingsPart

__all__ = [
    "COACH_JS",
    "COACH_OFF",
    "COACH_WAITING",
    "COOKIE",
    "HEALTH",
    "LOGINS_FILE",
    "LOGIN_S",
    "OPEN",
    "RESTORE",
    "WebServer",
    "hash_pin",
    "host_allowed",
    "page_language",
    "page_status",
    "token_hash",
    "valid_pin",
    "verify_pin",
]

log = logging.getLogger(__name__)


class WebServer(Access, Pages, Live, WhoRows, Devices, Sessions, SettingsPart, Links, Assistants, Handle):
    """All parts together, on their port. What they share is in base.py."""

    async def start(
        self, port: int, host: str = "0.0.0.0", https_port: int = 0, tls_dir: Path | None = None
    ) -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, port).start()
        log.info("Web page on port %d", port)
        if self.handle is not None and https_port and tls_dir is not None:
            await self._start_https(host, https_port, tls_dir)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

# SPDX-License-Identifier: GPL-3.0-only
"""What every part of the web server uses: the state, the settings and how they are saved, the login of a
request, and how an answer is made. The parts are in the other files of this folder, one per subject."""

from __future__ import annotations

import asyncio
import copy
import gzip
import json
import logging
import os
import re
import threading
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from .. import live_settings
from .. import settings as settings_mod
from .pin_guard import PinGuard
from .security import (
    COOKIE,
    LOGINS_FILE,
    own_names,
    token_hash,
)

if TYPE_CHECKING:
    from ..session_views import SessionViews

log = logging.getLogger(__name__)


MAX_BODY = 4096
LANGUAGE_COOKIE = "oarlink-lang"  # written by lang.js: the language chosen on this device


def page_language(chosen: str, accept: str, known: Collection[str]) -> str:
    """The language for a page: this device's choice, else the first of the browser's that Oarlink has."""
    if chosen in known:
        return chosen
    wanted: list[tuple[float, int, str]] = []
    for part in accept.split(","):
        name, _, rest = part.strip().partition(";")
        m = re.fullmatch(r"q=([01](?:\.\d{1,3})?)", rest.strip())
        weight = float(m[1]) if m else 1.0
        wanted.append((-weight, len(wanted), name.split("-")[0].lower()))
    return next((code for weight, _, code in sorted(wanted) if weight and code in known), "en")


SESSION_RUNNING = (
    "A session is being rowed. It is saved as it is now, and rowing on after this starts a new one."
)


# Not changeable through the web page: the PIN (only --set-pin), and paths the service
# writes to (a changed directory could make it write elsewhere).
FIXED = {("web", "pin_hash"), ("sessions", "directory"), ("people", "current")}


# Paths that can be changed here, but only within Oarlink's own folder (28 Dec 2026: a login could make
# it write over its own settings); None: a folder, else the endings a file may have
WITHIN: dict[tuple[str, str], tuple[str, ...] | None] = {
    ("coach", "workouts"): None,
    ("flywheel", "capture"): (".csv", ".log", ".txt"),
}


PACK_FROM = 20_000  # characters: a session with its strokes, not the status that comes four times a second


async def _run(command: tuple[str, ...]) -> int:
    proc = await asyncio.create_subprocess_exec(*command)
    return await proc.wait()


def tidied(s: settings_mod.Settings) -> settings_mod.Settings:
    """As the settings are once saved: the defaults of a new Pi have choices that can't apply yet."""
    return settings_mod.tidy(copy.deepcopy(s))


class Base:
    def __init__(
        self,
        status: Callable[[], dict[str, Any]],
        settings: settings_mod.Settings,
        settings_path: Path,
        restart: Callable[[], None],
        run_command: Callable[[tuple[str, ...]], Awaitable[int]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        coach: Callable[[], dict[str, Any] | None] | None = None,
        sessions_dir: Path | None = None,
        session_control: Any = None,  # session_control.SessionControl; None without saved sessions
        handle: Any = None,  # handle.HandleSensor: a phone on the handle; None: off
        claude: Callable[[], Any] = lambda: None,  # claude_report.ClaudeReporter, while the reports are on
        apply_live: Callable[[settings_mod.Settings], None] | None = None,  # live_settings.LiveSettings
        wall_clock: Callable[[], float] = time.time,
        names: set[str] | None = None,
        settings_problem: str | None = None,
        problems: Callable[[], list[str]] | None = None,
        batteries: Callable[[], list[dict[str, Any]]] | None = None,
        updater: Any = None,  # selfupdate.Updater: Settings' Updates
        switch_system_updates: Callable[[bool], str | None] | None = None,  # system_updates.py
        peloton_index: Path | None = None,  # Peloton's classes.json (and sync.json beside it); None: off
        list_radios: Callable[[], list[Any]] | None = None,  # the Bluetooth radios (tests give their own)
        known: Any = None,  # known_devices.KnownDevices: My devices on the Devices page
        signals: Callable[[], dict[str, int | None]] | None = None,  # role -> dBm when last connected
        send_again: Callable[[str], list[str]] | None = None,  # uploads.Uploader.again
        language_seen: Callable[[str], None] = lambda code: None,  # translate.PagesLanguage.seen
        people: Any = None,  # people.People: more than one person on this rower
    ) -> None:
        from .. import radio

        self.known = known
        self.signals = signals
        self.send_again = send_again
        self.language_seen = language_seen
        self.list_radios = list_radios or radio.list_adapters
        self.peloton_index = peloton_index
        self.updater = updater
        self.switch_system_updates = switch_system_updates
        self.settings_problem = settings_problem  # the settings file was unusable at start
        self.problems = problems  # other problems to show until solved (a radio, the ANT+ stick)
        self.batteries = batteries  # the sensors' batteries (battery.Batteries.all)
        self._claude = claude
        self.apply_live = apply_live
        self._in_use = asdict(
            tidied(settings)
        )  # what this run works with; the saved settings can be ahead of it
        self._also_waiting: set[str] = set()  # other things a restart is needed for (MQTT's password)
        self._saving = asyncio.Lock()
        self.wall_clock = wall_clock
        self.names = own_names() if names is None else names
        self.secrets_dir = settings_path.parent
        self._claude_tasks: set[asyncio.Task[Any]] = set()
        self._languages: frozenset[str] = frozenset({"en"})  # those the pages have
        self.status = status
        self.handle = handle
        self.https_url: str | None = None  # the handle page's address, once https is up
        self._https: tuple[Any, int, Path] | None = None  # its certificates, port and their folder
        self.session_control = session_control
        self.coach = coach  # the coach's state for the page (outputs/coach.py page_state); None: coach off
        self.people = people
        self._sessions_dir = sessions_dir
        self._views: dict[Path, SessionViews] = {}  # per sessions folder (people.py)
        self._mcp_servers: dict[Path, Any] = {}  # per sessions folder, made when first asked (mcp_server)
        self.settings = settings
        self.settings_path = settings_path
        self.restart = restart
        self.run_command = run_command or _run
        self.clock = clock
        self._logins_path = settings_path.parent / LOGINS_FILE
        self._logins: dict[str, float] = self._read_logins()  # sha256 of a token -> when it ends (wall clock)
        self._logins_lock = threading.Lock()  # one write of that file at a time
        self._checking = asyncio.Lock()  # one PIN at a time: scrypt is heavy for a Pi, on purpose
        self.pins = PinGuard(clock)
        from ..connections import StravaLinker

        self.strava = StravaLinker(self.links_dir)  # of who rows; _choose_person keeps it so
        self._runner: web.AppRunner | None = None
        self.app = self._build()

    @property
    def sessions(self) -> SessionViews | None:
        """The saved sessions of who rows now; None: they are not saved."""
        if self._sessions_dir is None:
            return None
        return self._views_of(self.people.folder() if self.people is not None else self._sessions_dir)

    def _views_of(self, folder: Path) -> SessionViews:
        from ..session_views import SessionViews

        if folder not in self._views:
            self._views[folder] = SessionViews(folder)
        return self._views[folder]

    @property
    def links_dir(self) -> Path:
        """Where the links to intervals.icu and Strava are of who rows now."""
        return self.people.secrets() if self.people is not None else self.secrets_dir

    @property
    def claude(self) -> Any:
        return self._claude()

    def _login_of(self, request: web.Request) -> str | None:
        """The login this request comes with (its key in _logins); None: not logged in."""
        token = request.cookies.get(COOKIE, "")
        key = token_hash(token) if token else ""
        # one that ended stays in the file until the next login; it is not read back (_read_logins)
        return key if self.wall_clock() < self._logins.get(key, 0.0) else None

    def _authorised(self, request: web.Request) -> bool:
        return self._login_of(request) is not None

    def _read_logins(self) -> dict[str, float]:
        try:
            data = json.loads(self._logins_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        now = self.wall_clock()
        return {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float)) and v > now}

    def _language_of(self, request: web.Request) -> str:
        chosen = request.cookies.get(LANGUAGE_COOKIE, "")
        return page_language(chosen, request.headers.get("Accept-Language", ""), self._languages)

    @staticmethod
    def _json(data: Any, status: int = 200) -> web.Response:
        return web.json_response(data, status=status)

    async def _packed(self, request: web.Request, data: Any) -> web.Response:
        """A long answer, packed beside the loop."""
        text = await asyncio.to_thread(json.dumps, data)
        headers = {}
        body = text.encode()
        if len(text) > PACK_FROM and "gzip" in request.headers.get("Accept-Encoding", ""):
            body = await asyncio.to_thread(gzip.compress, body, 5)
            headers["Content-Encoding"] = "gzip"
        return web.Response(body=body, content_type="application/json", charset="utf-8", headers=headers)

    async def _body(self, request: web.Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, web.HTTPRequestEntityTooLarge):
            raise web.HTTPBadRequest(text="bad JSON") from None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text="a JSON object, please")
        return data

    def _session_running(self) -> bool:
        control = self.session_control.status() if self.session_control is not None else None
        return bool(control and control.get("session"))

    def _people_state(self) -> dict[str, Any]:
        p = self.people
        return {"current": p.current, "ask": p.ask(self._session_running()), "list": p.listed()}

    def _battery_list(self) -> list[dict[str, Any]]:
        if self.batteries is None:
            return []
        try:
            return self.batteries()
        except Exception:
            log.exception("Listing the batteries failed")
            return []

    def _problems(self, status: dict[str, Any], control: dict[str, Any] | None) -> list[str]:
        """What the pages show until it is solved (13 Dec 2026 review: unhappy flows)."""
        problems: list[str] = []
        if self.settings_problem:
            problems.append(
                f"The settings file was damaged ({self.settings_problem}); what could be read is used. "
                "Check Settings and save."
            )
        for name, info in (status.get("outputs") or {}).items():
            if isinstance(info, dict) and info.get("failed"):
                problems.append(f"{name} did not start ({info['failed']}); the rest runs without it.")
            for device in (info.get("devices") or []) if isinstance(info, dict) else []:
                # 20 Dec 2026: Oarlink HR had no place, and only the log said so
                if isinstance(device, dict) and device.get("state") == "no place":
                    who = device.get("name") or device.get("label")
                    problems.append(
                        f"No place left on the Bluetooth dongles for {who}. "
                        "Turn off what you don't use in Settings, or plug in another dongle."
                    )
        if self.problems is not None:
            try:
                problems += self.problems()
            except Exception:
                log.exception("Listing problems failed")
        problems += self.pins.problems()
        if control and control.get("save_error"):
            problems.append(f"Sessions are not being saved: {control['save_error']}. Oarlink keeps trying.")
        return problems

    def needs_restart(self) -> list[str]:
        """The saved settings ("section.key") that this run doesn't use yet."""
        waiting = live_settings.changed(self._in_use, asdict(tidied(self.settings))) | self._also_waiting
        return sorted(waiting - {"web.pin_hash"})  # the PIN is read at each login

    async def _use(self, new: settings_mod.Settings) -> None:
        """Save the settings, and use at once what can be (live_settings.LIVE); the rest waits for a
        restart, which the page offers. OSError or ValueError: not saved, nothing changed."""
        await asyncio.to_thread(settings_mod.save, new, self.settings_path)
        self.settings = new
        self.settings_problem = None  # a damaged file is whole again
        if not self._apply():
            return
        now = asdict(new)
        for name in live_settings.LIVE:
            section, key = name.split(".")
            self._in_use[section][key] = now[section][key]

    def _apply(self) -> bool:
        if self.apply_live is not None:
            try:
                self.apply_live(self.settings)
            except Exception:  # then a restart it is
                log.exception("Using the changed settings at once failed; they work after a restart")
                return False
        return True

    def _merged(self, changes: dict[str, Any]) -> settings_mod.Settings | web.Response:
        """The settings with these changes, or the answer that says why they can't be."""
        current = asdict(self.settings)
        for section, values in changes.items():
            if section not in current or not isinstance(values, dict):
                return self._json({"error": f"unknown section {section!r}"}, 400)
            for key, value in values.items():
                if (section, key) in FIXED or key not in current[section]:
                    return self._json({"error": f"{section}.{key} cannot be changed here"}, 400)
                if value and value != current[section][key] and not self._path_ok(section, key, value):
                    return self._json({"error": f"{section}.{key}: not a place Oarlink may write to"}, 400)
                current[section][key] = value
        try:
            return settings_mod.from_dict(current)
        except ValueError as exc:
            log.info("Settings from the web page refused: %s", exc)
            return self._json({"error": str(exc)}, 400)

    def _path_ok(self, section: str, key: str, value: Any) -> bool:
        if (section, key) not in WITHIN:
            return True
        home = os.path.realpath(Path(self.settings.sessions.directory).parent)
        path = os.path.realpath(str(value))
        endings = WITHIN[section, key]
        return path.startswith(home + os.sep) and (endings is None or path.endswith(endings))

    async def _hold(self, section: str, field_name: str, value: str) -> web.Response:
        """Set the address a setting holds on to, save, and restart."""
        async with self._saving:
            new = self._merged({section: {field_name: value}})
            if isinstance(new, web.Response):
                return new
            try:
                await self._use(new)
            except (OSError, ValueError) as exc:
                return self._json({"error": f"could not save the settings on the Pi ({exc})"}, 500)
        self._later(self.restart)
        return self._json({"ok": True, "restarting": True})

    def _rowing(self, body: dict[str, Any]) -> web.Response | None:
        """For what restarts or stops Oarlink: the refusal while a session is being rowed, unless the
        page has asked and says so. Here and not only in the pages: a session can have begun since
        the page last looked, or on another tablet."""
        if body.get("during_session") is True or not self._session_running():
            return None
        return self._json({"error": SESSION_RUNNING, "session_running": True}, 409)

    @staticmethod
    def _later(action: Callable[[], None]) -> None:
        """After the answer has gone out."""
        asyncio.get_running_loop().call_later(0.5, action)

    def _build(self) -> web.Application:
        app = web.Application(client_max_size=MAX_BODY, middlewares=[self._guard])
        self._routes(app)
        return app

    @web.middleware
    async def _guard(self, request: web.Request, handler: Any) -> web.StreamResponse:
        raise NotImplementedError  # access.py; without it nothing is served

    def _routes(self, app: web.Application) -> None:
        """Each part adds its own. All of them need a login, but for security.OPEN."""

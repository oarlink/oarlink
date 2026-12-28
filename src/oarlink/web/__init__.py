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
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import gzip
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import asdict
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, cast
from urllib.parse import quote

from aiohttp import web

from .. import live_settings
from .. import settings as settings_mod
from ..devices_view import plain_name, wake_hint
from ..metrics import SessionState
from ..people import PeopleError
from ..waiting import within
from .pin_guard import MAX_FAILURES, PinGuard

if TYPE_CHECKING:
    from ..session_views import SessionViews

log = logging.getLogger(__name__)

LOGIN_S = 180 * 86400  # a login lasts this long on the device it was made on (a tablet on the rower)
LOGINS_FILE = "web-logins.json"  # hashes of the logins' tokens and when they end, beside the settings
RENEW_S = 86400  # a login in use is made to last LOGIN_S again, at most this often (a file write)
MAX_BODY = 4096
COOKIE = "oarlink_session"
SHUTDOWN_COMMAND = ("systemctl", "poweroff")

# ---------------------------------------------------------------------------- PIN

_N, _R, _P = 2**14, 8, 1


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        actual = hashlib.scrypt(
            pin.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
        return hmac.compare_digest(actual, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def valid_pin(pin: str) -> bool:
    """A new PIN: 6 to 12 digits (PINs set before 13 Dec 2026 with 4 or 5 digits still work)."""
    return pin.isdigit() and 6 <= len(pin) <= 12


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def host_allowed(host: str, names: set[str]) -> bool:
    """Whether a request's Host is the Pi itself: an IP address, localhost, or one of its names.
    Any other name is a web page elsewhere that made its name point here (DNS rebinding)."""
    name = host.strip().lower()
    if name.startswith("["):  # [IPv6]:port
        name = name[1:].split("]", 1)[0]
    elif name.count(":") == 1:
        name = name.split(":", 1)[0]
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return name.rstrip(".") in names


def own_names() -> set[str]:
    host = socket.gethostname().lower()
    short = host.split(".", 1)[0]
    return {"localhost", host, short, f"{short}.local", f"{host}.local"}


# ---------------------------------------------------------------------------- server

# Framed by its own pages only: in full screen, Live opens Settings and Devices over itself (nav.js)
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
        "media-src 'self' blob: data:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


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


# What answers without a login. Everything else, also a route added later, needs one.
OPEN = {
    ("GET", path)
    for path in (
        "/login", "/login.js", "/setup", "/setup.js", "/to-login.js", "/pinpad.js", "/theme.js", "/lang.js",
        "/settings.css", "/sw.js", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png",
        "/favicon.svg", "/favicon.ico", "/favicon-32.png", "/logo.svg", "/logo-mark.svg",
        "/api/login",  # whether a PIN is set, and whether this device is logged in
        "/mcp",  # its own key
        "/strava/callback",  # its own one-time state; the cookie doesn't come along from strava.com
    )
} | {
    ("POST", "/api/login"),
    ("POST", "/api/logout"),
    ("POST", "/api/setup/pin"),  # only while there is no PIN
    ("POST", "/mcp"),
}  # fmt: skip
# Answers the Pi itself only (deploy scripts): the version and whether somebody rows, nothing more.
HEALTH = "/api/health"
RESTORE = (
    "/api/sessions/restore"  # takes a zip (session_backup.py), read in pieces: no limit but the card's room
)
SESSION_RUNNING = (
    "A session is being rowed. It is saved as it is now, and rowing on after this starts a new one."
)
# Not changeable through the web page: the PIN (only --set-pin), and paths the service
# writes to (a changed directory could make it write elsewhere).
FIXED = {("web", "pin_hash"), ("sessions", "directory"), ("people", "current")}
# Links of your own; the other services are the same for everyone who rows here
PERSONAL_LINKS = ("intervals", "strava")
# Paths that can be changed here, but only within Oarlink's own folder (28 Dec 2026: a login could make
# it write over its own settings); None: a folder, else the endings a file may have
WITHIN: dict[tuple[str, str], tuple[str, ...] | None] = {
    ("coach", "workouts"): None,
    ("flywheel", "capture"): (".csv", ".log", ".txt"),
}

# The coach page's script, in the order coach.html loads it
COACH_JS = (
    "coach.js",
    "coach-sessions.js",
    "coach-list.js",
    "coach-people.js",
    "coach-progress.js",
    "coach-pictures.js",
    "coach-screen.js",
    "coach-controls.js",
    "coach-classes.js",
    "coach-start.js",
)
# The coach page as an installable app (it needs https or Chrome's flag for that; see coach.js).
# Full screen from its icon, without the status bar; where there is no such thing (an iPad, a
# computer) the browser takes "standalone" by itself.
MANIFEST = {
    "name": "Oarlink",
    "short_name": "Oarlink",
    "display": "fullscreen",
    "background_color": "#000000",
    "theme_color": "#000000",
    "start_url": "/",
    "scope": "/",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    ],
}

# The source's name as the coach page's header shows it.
SOURCE_LABELS = {"smartrow": "SmartRow", "s4": "WaterRower S4", "ftms": "FTMS rower"}
HEART_RATE_LABELS = {
    "ant_strap": "ANT+ strap",
    "ble_strap": "Bluetooth strap",
    "pm5_app": "via ErgData",
    "rower": "rower",
}
COACH_OFF = "coach off (Settings turns it on)"
# My devices: the setting that holds on to one device of each role (section, field)
HELD = {
    "rower": ("source", "rower_address"),
    "strap": ("heart_rate", "strap_address"),
    "seat_pod": ("coach", "seat_pod_address"),
}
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


class _Kept:
    """One of the pages' own files: sent packed, and kept by the browser, which asks each time whether it is
    still the same (28 Dec 2026: every page fetched 458 kB anew over the Pi's Wi-Fi)."""

    def __init__(self, body: bytes, content_type: str) -> None:
        self.body = body
        self.packed = b"" if content_type == "image/png" else gzip.compress(body, mtime=0)
        self.content_type = content_type
        self.charset = None if content_type.startswith("image/") else "utf-8"
        self.tag = hashlib.sha256(body).hexdigest()[:20]

    def answer(self, request: web.Request) -> web.Response:
        # The same words for each device, so nothing in it is anybody's; "no-cache" asks before each use
        headers = {"Cache-Control": "no-cache", "ETag": f'"{self.tag}"', "Vary": "Accept-Encoding, Cookie"}
        if any(t.value in (self.tag, "*") for t in request.if_none_match or ()):
            return web.Response(status=304, headers=headers)
        body = self.body
        if self.packed and "gzip" in request.headers.get("Accept-Encoding", ""):
            body = self.packed
            headers["Content-Encoding"] = "gzip"
        return web.Response(body=body, content_type=self.content_type, charset=self.charset, headers=headers)


PACK_FROM = 20_000  # characters: a session with its strokes, not the status that comes four times a second


class _Outgoing(io.RawIOBase):
    """A file that a thread writes and the browser gets: each piece waits until the last one is gone. A
    browser that takes nothing for PATIENCE_S is gone too (a tablet out of reach): don't wait on."""

    PIECE = 1 << 16
    PATIENCE_S = 120.0

    def __init__(self, response: web.StreamResponse, loop: asyncio.AbstractEventLoop) -> None:
        self._response, self._loop = response, loop
        self._waiting = bytearray()
        self._stopped = False

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        self._waiting += data
        if len(self._waiting) >= self.PIECE:
            self.finish()
        return len(data)

    def finish(self) -> None:
        piece, self._waiting = bytes(self._waiting), bytearray()
        if self._stopped:  # the zip still wants to write its end
            raise ConnectionError("the download was stopped")
        try:
            asyncio.run_coroutine_threadsafe(self._send(piece), self._loop).result()
        except ConnectionError:
            self._stopped = True
            raise

    async def _send(self, piece: bytes) -> None:
        try:
            await within(self._response.write(piece), self.PATIENCE_S)
        except TimeoutError:
            raise ConnectionError(f"nothing was taken for {self.PATIENCE_S:.0f} s") from None


class WebServer:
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
            _tidied(settings)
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

    def _build(self) -> web.Application:
        app = web.Application(client_max_size=MAX_BODY, middlewares=[self._guard])
        app.router.add_get("/", self._file("coach.html", "text/html"))
        app.router.add_get("/login", self._file("login.html", "text/html"))
        app.router.add_get("/login.js", self._file("login.js", "text/javascript"))
        app.router.add_get("/to-login.js", self._file("to-login.js", "text/javascript"))
        app.router.add_get("/api/login", self._login_state)
        app.router.add_get(HEALTH, self._health)
        for part in COACH_JS:
            app.router.add_get(f"/{part}", self._file(part, "text/javascript"))
        app.router.add_get("/coach.css", self._file("coach.css", "text/css"))
        app.router.add_get("/nav.css", self._file("nav.css", "text/css"))
        app.router.add_get("/draw.js", self._file("draw.js", "text/javascript"))
        app.router.add_get("/nav.js", self._file("nav.js", "text/javascript"))
        app.router.add_get("/theme.js", self._file("theme.js", "text/javascript"))
        app.router.add_get("/lang.js", self._language_file())
        app.router.add_post("/mcp", self._mcp)
        app.router.add_get("/mcp", self._mcp_get)
        app.router.add_get("/api/mcp", self._mcp_status)
        app.router.add_post("/api/mcp/key", self._mcp_key)
        app.router.add_post("/api/mcp/remove", self._mcp_remove)
        app.router.add_get("/sw.js", self._file("sw.js", "text/javascript"))
        app.router.add_get("/icon-192.png", self._file("icon-192.png", "image/png"))
        # the tab's icon: a plainer logo that still reads at 16 to 32 px
        app.router.add_get("/favicon.svg", self._file("favicon.svg", "image/svg+xml"))
        app.router.add_get("/logo.svg", self._file("logo.svg", "image/svg+xml"))
        app.router.add_get("/logo-mark.svg", self._file("logo-mark.svg", "image/svg+xml"))
        app.router.add_get("/favicon-32.png", self._file("favicon-32.png", "image/png"))
        app.router.add_get("/favicon.ico", self._file("favicon-32.png", "image/png"))
        app.router.add_get("/icon-512.png", self._file("icon-512.png", "image/png"))
        app.router.add_get("/manifest.webmanifest", self._manifest)
        app.router.add_get("/status.json", self._page_status)
        app.router.add_get("/sessions.json", self._sessions_list)
        app.router.add_get("/session/{id}.json", self._session)
        app.router.add_get("/strokes/{id}.json", self._strokes)
        app.router.add_get("/curves/{id}.json", self._curves)
        app.router.add_get("/progress.json", self._progress)
        app.router.add_get("/peloton/classes.json", self._peloton_file("classes.json"))
        app.router.add_get("/peloton/sync.json", self._peloton_file("sync.json"))
        app.router.add_get("/settings", self._file("settings.html", "text/html"))
        app.router.add_get("/devices", self._file("devices.html", "text/html"))
        app.router.add_get("/devices.js", self._file("devices.js", "text/javascript"))
        app.router.add_get("/api/devices", self._devices)
        app.router.add_post("/api/devices/forget", self._forget_device)
        app.router.add_post("/api/devices/only", self._only_device)
        app.router.add_get("/settings.js", self._file("settings.js", "text/javascript"))
        app.router.add_get("/settings-nav.js", self._file("settings-nav.js", "text/javascript"))
        app.router.add_get("/pinpad.js", self._file("pinpad.js", "text/javascript"))
        app.router.add_get("/settings-rules.js", self._file("settings-rules.js", "text/javascript"))
        app.router.add_get("/settings-save.js", self._file("settings-save.js", "text/javascript"))
        app.router.add_get("/settings-fields.js", self._file("settings-fields.js", "text/javascript"))
        app.router.add_get("/settings-people.js", self._file("settings-people.js", "text/javascript"))
        app.router.add_get("/settings-access.js", self._file("settings-access.js", "text/javascript"))
        app.router.add_get("/settings.css", self._file("settings.css", "text/css"))
        app.router.add_get("/api/status", self._get_status)
        app.router.add_get("/api/settings", self._get_settings)
        app.router.add_post("/api/radio-plan", self._radio_plan)
        app.router.add_post("/api/login", self._login)
        app.router.add_post("/api/logout", self._logout)
        app.router.add_post("/api/logout/others", self._logout_others)
        app.router.add_post("/api/pin", self._change_pin)
        app.router.add_post("/api/settings", self._post_settings)
        app.router.add_post("/api/forget-rower", self._forget_rower)
        app.router.add_post("/api/restart", self._restart)
        app.router.add_post("/api/shutdown", self._shutdown)
        app.router.add_get("/api/update", self._update_status)
        app.router.add_post("/api/system-updates", self._system_updates)
        app.router.add_post("/api/update/check", self._update_check)
        app.router.add_post("/api/update/install", self._update_install)
        app.router.add_post("/api/session", self._session_action)
        app.router.add_post("/api/session/delete", self._delete_session)
        app.router.add_get("/api/report", self._diagnosis)
        app.router.add_get("/api/people", self._people_list)
        app.router.add_post("/api/people/choose", self._choose_person)
        app.router.add_post("/api/people/add", self._add_person)
        app.router.add_post("/api/people/rename", self._rename_person)
        app.router.add_post("/api/people/remove", self._remove_person)
        app.router.add_get("/api/sessions/deleted", self._deleted_sessions)
        app.router.add_post("/api/session/put-back", self._put_back)
        app.router.add_post("/api/session/erase", self._erase)
        app.router.add_post("/api/session/report", self._report_again)
        app.router.add_get("/api/sessions/contents", self._backup_contents)
        app.router.add_get("/api/sessions/backup", self._backup)
        app.router.add_post(RESTORE, self._restore)
        app.router.add_post("/api/uploads/again", self._upload_again)
        app.router.add_post("/api/workout/ready", self._workout_ready)
        app.router.add_get("/setup", self._file("setup.html", "text/html"))
        app.router.add_get("/setup.js", self._file("setup.js", "text/javascript"))
        app.router.add_post("/api/setup/pin", self._first_pin)
        app.router.add_get("/api/links", self._links)
        app.router.add_post("/api/link/intervals", self._link_intervals)
        app.router.add_post("/api/link/claude", self._link_claude)
        app.router.add_post("/api/link/strava", self._link_strava)
        app.router.add_post("/api/link/strava/pasted", self._link_strava_pasted)
        app.router.add_post("/api/link/forget", self._link_forget)
        app.router.add_post("/api/link/mqtt", self._link_mqtt)
        app.router.add_post("/api/link/peloton", self._link_peloton)
        app.router.add_get("/strava/callback", self._strava_callback)
        app.router.add_get("/handle", self._file("handle.html", "text/html"))
        app.router.add_get("/handle.js", self._file("handle.js", "text/javascript"))
        app.router.add_get("/api/handle", self._handle_status)
        app.router.add_post("/api/handle/samples", self._handle_samples)
        return app

    async def start(
        self, port: int, host: str = "0.0.0.0", https_port: int = 0, tls_dir: Path | None = None
    ) -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, port).start()
        log.info("Web page on port %d", port)
        if self.handle is not None and https_port and tls_dir is not None:
            await self._start_https(host, https_port, tls_dir)

    async def _start_https(self, host: str, port: int, tls_dir: Path) -> None:
        """The same pages over https, for the handle page: browsers give the motion sensors only
        to https pages. The certificate is Oarlink's own (the phone asks to accept it once)."""
        import ssl

        from ..handle import certificate, own_ip

        assert self._runner is not None
        ip = await asyncio.to_thread(own_ip)
        made = await asyncio.to_thread(certificate, tls_dir, ip)
        if made is None:
            return
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(str(made[0]), str(made[1]))
        try:
            await web.TCPSite(self._runner, host, port, ssl_context=context).start()
        except OSError as exc:
            log.warning("No https for the handle page on port %d: %s", port, exc)
            return
        self._https = context, port, tls_dir
        self.https_url = f"https://{ip}:{port}/handle" if ip else None
        log.info("Handle page: %s", self.https_url)

    async def _follow_address(self) -> None:
        """The Wi-Fi may come up after Oarlink, and the router may give the Pi another address."""
        from ..handle import certificate, own_ip

        if self._https is None:
            return
        context, port, tls_dir = self._https
        ip = own_ip()  # asks the Pi itself: nothing is sent
        url = f"https://{ip}:{port}/handle"
        if ip is None or url == self.https_url:
            return
        self.https_url = url
        log.info("Handle page: %s", url)
        made = await asyncio.to_thread(certificate, tls_dir, ip)
        if made is not None:
            context.load_cert_chain(str(made[0]), str(made[1]))

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    # ------------------------------------------------------------------ guard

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
            and not (request.path == HEALTH and _from_this_pi(request.remote))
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

    def _login_of(self, request: web.Request) -> str | None:
        """The login this request comes with (its key in _logins); None: not logged in."""
        token = request.cookies.get(COOKIE, "")
        key = _token_hash(token) if token else ""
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
        self._logins[_token_hash(token)] = now + LOGIN_S
        await asyncio.to_thread(self._write_logins)
        self._set_cookie(response, token)

    @staticmethod
    def _set_cookie(response: web.StreamResponse, token: str) -> None:
        response.set_cookie(COOKIE, token, max_age=LOGIN_S, httponly=True, samesite="Strict", path="/")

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

    # ------------------------------------------------------------------ pages

    def _file(self, name: str, content_type: str) -> Callable[[web.Request], Awaitable[web.Response]]:
        page = _Kept(resources.files(__package__).joinpath(name).read_bytes(), content_type)

        async def handler(request: web.Request) -> web.Response:
            return page.answer(request)

        return handler

    def _language_of(self, request: web.Request) -> str:
        chosen = request.cookies.get(LANGUAGE_COOKIE, "")
        return page_language(chosen, request.headers.get("Accept-Language", ""), self._languages)

    def _language_file(self) -> Callable[[web.Request], Awaitable[web.Response]]:
        """lang.js with the catalog of the device's language in front (web/lang/nl.json; none: English)."""
        web_files = resources.files(__package__)
        engine = web_files.joinpath("lang.js").read_text(encoding="utf-8")
        catalogs = {
            p.name.removesuffix(".json"): json.loads(p.read_text(encoding="utf-8"))
            for p in web_files.joinpath("lang").iterdir()
            if p.name.endswith(".json")
        }
        names = json.dumps({code: c["name"] for code, c in sorted(catalogs.items())}, ensure_ascii=False)
        bodies = {}
        for code, catalog in [("en", None), *catalogs.items()]:
            words = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
            script = f"window.oarlinkLanguages={names};window.oarlinkCatalog={words};\n{engine}"
            bodies[code] = _Kept(script.encode(), "text/javascript")

        self._languages = frozenset(bodies)

        async def handler(request: web.Request) -> web.Response:
            code = self._language_of(request)
            if self._authorised(request):  # what is written without a page follows it (translate.py)
                self.language_seen(code)
            return bodies[code].answer(request)

        return handler

    async def _manifest(self, _request: web.Request) -> web.Response:
        return web.Response(text=json.dumps(MANIFEST), content_type="application/manifest+json")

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

    # ------------------------------------------------------------------ who rows (people.py)

    def _people_state(self) -> dict[str, Any]:
        p = self.people
        return {"current": p.current, "ask": p.ask(self._session_running()), "list": p.listed()}

    async def _people_list(self, _request: web.Request) -> web.Response:
        if self.people is None:
            return self._json({"current": None, "ask": False, "list": []})
        return self._json(self._people_state())

    async def _choose_person(self, request: web.Request) -> web.Response:
        """Who rows: from now on their coach's numbers, sessions and links. With a session going on of
        someone else the page has asked what it is: theirs after all ("mine"), or "done"."""
        if (refused := self._need_login(request)) is not None:
            return refused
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
        if (refused := self._need_login(request)) is not None:
            return refused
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

    # ------------------------------------------------------------------ status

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
        if (refused := self._need_login(request)) is not None:
            return refused
        body = await self._body(request)
        role, key, on = body.get("role"), body.get("key"), bool(body.get("on"))
        if role not in HELD or not isinstance(key, str) or not key:
            return self._json({"error": "say which device"}, 400)
        if (rowing := self._rowing(body)) is not None:
            return rowing
        section, field_name = HELD[role]
        return await self._hold(section, field_name, key.upper() if on else "")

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

    async def _forget_device(self, request: web.Request) -> web.Response:
        """Forget a device in My devices. One the settings hold on to (its address in Settings) is
        let go there too, and Oarlink restarts to look afresh."""
        if (refused := self._need_login(request)) is not None:
            return refused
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

    async def _sessions_list(self, _request: web.Request) -> web.Response:
        if self.sessions is None:
            return self._json([])
        return await self._packed(_request, await asyncio.to_thread(self.sessions.list_sessions))

    async def _session(self, request: web.Request) -> web.Response:
        found = None
        session_id = request.match_info["id"]
        if self.sessions is not None:
            found = await asyncio.to_thread(self.sessions.session, session_id)
        if found is None:
            return self._json({"error": "not found"}, 404)
        if (
            self.claude is not None
            and not found.get("claude")
            and await asyncio.to_thread(self.claude.due, session_id)
        ):
            # No report yet: say so, and why the last try failed; try again now
            found = {**found, "claude_pending": True, "claude_problem": self.claude.failures.get(session_id)}
            self._write_report(session_id, asked=True, language=self._language_of(request))
        elif self.claude is not None and found.get("claude"):
            right = self.claude.right_language(found["claude"], self._language_of(request))
            found = {**found, "claude_other_language": not right}
        return self._json(found)

    def _write_report(self, session_id: str, **how: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(self.claude.ensure(session_id, **how))
        self._claude_tasks.add(task)
        task.add_done_callback(self._claude_tasks.discard)
        return task

    async def _report_again(self, request: web.Request) -> web.Response:
        """Claude's report of a session once more, in the language of the page that asks."""
        if (refused := self._need_login(request)) is not None:
            return refused
        from .. import recording

        session_id = str((await self._body(request)).get("session", ""))
        if self.claude is None or not recording.ID_PATTERN.fullmatch(session_id):
            return self._json({"error": "Claude's report is off (Settings, Coach)."}, 409)
        if not await asyncio.to_thread(self.claude.due, session_id):
            return self._json({"error": "This session isn't there any more."}, 404)
        # Shielded: a page that is closed meanwhile finds the report when it comes back
        task = self._write_report(session_id, language=self._language_of(request), again=True)
        if await asyncio.shield(task):
            return self._json({"ok": True})
        why = self.claude.failures.get(session_id, "Claude did not answer")
        return self._json({"error": why}, 502)

    async def _strokes(self, request: web.Request) -> web.Response:
        found = None
        if self.sessions is not None:
            found = await asyncio.to_thread(self.sessions.strokes, request.match_info["id"])
        if found is None:
            return self._json({"error": "not found"}, 404)
        return await self._packed(request, found)

    async def _curves(self, request: web.Request) -> web.Response:
        """How the force curve changed over a session (curves.py); null when there is too little of it."""
        if self.sessions is None:
            return self._json({"error": "not found"}, 404)
        from .. import curves

        views, session_id = self.sessions, request.match_info["id"]

        def work() -> tuple[bool, dict[str, Any] | None]:
            view = views.session(session_id)
            if view is None:
                return False, None
            if view.get("drill"):
                return True, None  # drills change the stroke on purpose
            data = curves.for_page(views.strokes(session_id) or [], view.get("intervals") or [])
            if data is not None and view.get("force_relative"):
                data["force_relative"] = True
            return True, data

        found, data = await asyncio.to_thread(work)
        return self._json(data) if found else self._json({"error": "not found"}, 404)

    async def _progress(self, request: web.Request) -> web.Response:
        weeks_text = request.query.get("weeks", "")
        weeks = int(weeks_text) if weeks_text.isdigit() and 0 < int(weeks_text) <= 520 else None
        if self.sessions is None:
            return self._json({"weeks": weeks, "sessions": [], "by_week": [], "findings": []})
        return await self._packed(request, await asyncio.to_thread(self.sessions.progress, weeks))

    def _peloton_file(self, name: str) -> Callable[[web.Request], Awaitable[web.Response]]:
        """The Classes view's index and its update state (peloton.plans writes them); 404 while off."""

        async def handler(_request: web.Request) -> web.Response:
            if self.peloton_index is None:
                raise web.HTTPNotFound()
            try:
                body = await asyncio.to_thread(self.peloton_index.with_name(name).read_bytes)
            except OSError:
                raise web.HTTPNotFound() from None
            return web.Response(
                body=body, content_type="application/json", headers={"Cache-Control": "no-store"}
            )

        return handler

    async def _handle_status(self, _request: web.Request) -> web.Response:
        """The phone on the handle: whether it sends, and the page's address with its QR code."""
        if self.handle is None:
            return self._json({"enabled": False})
        await self._follow_address()
        out = {"enabled": True, "url": self.https_url, "qr": None, **self.handle.status()}
        if self.https_url:
            with contextlib.suppress(ImportError):
                import segno

                out["qr"] = segno.make(self.https_url, error="m").svg_data_uri(scale=6, border=2)
        return self._json(out)

    async def _handle_samples(self, request: web.Request) -> web.Response:
        """A batch of the handle's samples from the phone's page."""
        if self.handle is None:
            return self._json({"error": "the handle sensor is off"}, 404)
        data = await self._body(request)
        now, samples = data.get("now"), data.get("s")
        if not isinstance(now, (int, float)) or not math.isfinite(now) or not isinstance(samples, list):
            return self._json({"error": "now and s, please"}, 400)
        taken = self.handle.add_browser(float(now), samples)
        strokes = self.handle.timed
        answer = {"taken": taken, "strokes": strokes}
        if data.get("drawn") != strokes:  # a stroke the phone's screen doesn't show yet
            answer["drawing"] = self.handle.drawing()
        return self._json(answer)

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

    async def _get_status(self, _request: web.Request) -> web.Response:
        data = dict(self.status())
        data["batteries"] = self._battery_list()
        return self._json(data)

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

    def _battery_list(self) -> list[dict[str, Any]]:
        if self.batteries is None:
            return []
        try:
            return self.batteries()
        except Exception:
            log.exception("Listing the batteries failed")
            return []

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

    @property
    def claude(self) -> Any:
        return self._claude()

    def needs_restart(self) -> list[str]:
        """The saved settings ("section.key") that this run doesn't use yet."""
        waiting = live_settings.changed(self._in_use, asdict(_tidied(self.settings))) | self._also_waiting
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

    def _session_running(self) -> bool:
        control = self.session_control.status() if self.session_control is not None else None
        return bool(control and control.get("session"))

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
        if (refused := self._need_login(request)) is not None:
            return refused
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
        if (refused := self._need_login(request)) is not None:
            return refused
        mine = self._login_of(request)
        before = len(self._logins)
        self._logins = {k: v for k, v in self._logins.items() if k == mine}
        gone = before - len(self._logins)
        await asyncio.to_thread(self._write_logins)
        log.info("%d other device(s) logged out (web page)", gone)
        return self._json({"ok": True, "logged_out": gone})

    async def _logout(self, request: web.Request) -> web.Response:
        token = request.cookies.get(COOKIE, "")
        if token and self._logins.pop(_token_hash(token), None) is not None:
            await asyncio.to_thread(self._write_logins)
        response = self._json({"ok": True})
        response.del_cookie(COOKIE, path="/")
        return response

    # ------------------------------------------------------------------ AI assistants (MCP)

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

        refused = self._need_login(request)
        if refused:
            return refused
        return self._json({"enabled": self.settings.mcp.enabled, **mcp_server.key_info(self.links_dir)})

    async def _mcp_remove(self, request: web.Request) -> web.Response:
        """The key of who rows now removed: their assistants are refused until a new one is made."""
        from .. import mcp_server

        refused = self._need_login(request)
        if refused:
            return refused
        await self._body(request)
        await asyncio.to_thread(mcp_server.remove_key, self.links_dir)
        log.info("The key for AI assistants was removed")
        return self._json({"ok": True})

    async def _mcp_key(self, request: web.Request) -> web.Response:
        """A new key for who rows now, shown once; their old one stops working."""
        from .. import mcp_server

        refused = self._need_login(request)
        if refused:
            return refused
        await self._body(request)
        key = await asyncio.to_thread(mcp_server.new_key, self.links_dir)
        log.info("A new key for AI assistants was made; the old one no longer works")
        return self._json({"key": key})

    def _need_login(self, request: web.Request) -> web.Response | None:
        return None if self._authorised(request) else self._json({"error": "log in first"}, 401)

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
            return self._json({"error": str(exc), "radios": [], "adapters": _radio_names(adapters)})
        return self._json({"radios": rows, "adapters": _radio_names(adapters)})

    async def _post_settings(self, request: web.Request) -> web.Response:
        if (refused := self._need_login(request)) is not None:
            return refused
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

    async def _forget_rower(self, request: web.Request) -> web.Response:
        """Let go of the rower that was chosen: look for one afresh."""
        if (refused := self._need_login(request)) is not None:
            return refused
        if (rowing := self._rowing(await self._body(request))) is not None:
            return rowing
        return await self._hold("source", "rower_address", "")

    async def _restart(self, request: web.Request) -> web.Response:
        if (refused := self._need_login(request)) is not None:
            return refused
        if (rowing := self._rowing(await self._body(request))) is not None:
            return rowing
        self._later(self.restart)
        return self._json({"ok": True, "restarting": True})

    async def _shutdown(self, request: web.Request) -> web.Response:
        if (refused := self._need_login(request)) is not None:
            return refused
        if (rowing := self._rowing(await self._body(request))) is not None:
            return rowing
        log.info("Shutting the Pi down (web page)")
        code = await self.run_command(SHUTDOWN_COMMAND)
        if code != 0:
            return self._json({"error": f"shutting down failed ({code})"}, 500)
        return self._json({"ok": True})

    # ------------------------------------------------------------------ updates (selfupdate.py)

    async def _update_status(self, request: web.Request) -> web.Response:
        if (refused := self._need_login(request)) is not None:
            return refused
        if self.updater is None:
            return self._json({"error": "updates are not available here"}, 404)
        return self._json(self.updater.status())

    async def _update_check(self, request: web.Request) -> web.Response:
        if (refused := self._need_login(request)) is not None:
            return refused
        if self.updater is None:
            return self._json({"error": "updates are not available here"}, 404)
        await self.updater.check()
        return self._json(self.updater.status())

    async def _update_install(self, request: web.Request) -> web.Response:
        """Install the version asked for (a newer one, or the one that ran before)."""
        if (refused := self._need_login(request)) is not None:
            return refused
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
        if (refused := self._need_login(request)) is not None:
            return refused
        if self.switch_system_updates is None:
            return self._json({"error": "updates are not available here"}, 404)
        on = (await self._body(request)).get("on")
        if not isinstance(on, bool):
            return self._json({"error": "on or off, please"}, 400)
        log.info("The Pi's security updates %s, asked on the web page", "on" if on else "off")
        why_not = await asyncio.to_thread(self.switch_system_updates, on)
        return self._json({"error": why_not}, 409) if why_not else self._json({"ok": True})

    async def _workout_ready(self, request: web.Request) -> web.Response:
        """Put the next workout from a session's Claude report in the workouts folder (open point 12):
        it starts with the next stroke, as any workout file put there (workout.py)."""
        if (refused := self._need_login(request)) is not None:
            return refused
        body = await self._body(request)
        session_id = str(body.get("session", ""))
        folder = self.settings.coach.workouts
        directory = self.sessions.directory if self.sessions is not None else None
        if not folder or directory is None:
            return self._json({"error": "no workouts folder (Settings, Coach)"}, 400)
        from .. import recording
        from ..claude_report import read_report
        from ..workout_file import workout_file

        if not recording.ID_PATTERN.fullmatch(session_id):
            return self._json({"error": "no such session"}, 404)
        report = read_report(directory, session_id) or {}
        plan = report.get("next_workout")
        if not plan or not plan.get("steps"):
            return self._json({"error": "this report has no workout to put ready"}, 404)
        try:
            record = recording.read(directory, session_id)
            bands = (record.get("coach") or record).get("power_bands") or []
            data = workout_file(str(plan.get("name") or "Next session"), plan["steps"], bands)
            path = Path(folder) / f"next-{session_id}.fit"
            await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(path.write_bytes, data)
        except (OSError, ValueError) as exc:
            return self._json({"error": f"could not put it ready ({exc})"}, 500)
        return self._json({"ok": True, "name": plan.get("name"), "file": path.name})

    async def _session_action(self, request: web.Request) -> web.Response:
        """The coach page's Drills, Discard and Done (session_control.py)."""
        if (refused := self._need_login(request)) is not None:
            return refused
        if self.session_control is None:
            return self._json({"error": "sessions are not saved (Settings)"}, 400)
        body = await self._body(request)
        action = body.get("action")
        from ..session_control import ACTIONS

        if action not in ACTIONS:
            return self._json({"error": f"action must be one of {', '.join(ACTIONS)}"}, 400)
        # On the event loop, as the recorder's own updates (a few small file operations).
        result = self.session_control.act(action, bool(body.get("on", True)))
        if self.people is not None and action != "drill":
            self.people.session_over()
        return self._json({"ok": True, **result})

    async def _delete_session(self, request: web.Request) -> web.Response:
        """Delete on a saved session's page: its files go to the discarded folder (23 Dec 2026)."""
        if (refused := self._need_login(request)) is not None:
            return refused
        from .. import recording

        asked = (await self._body(request)).get("session")
        directory = self.sessions.directory if self.sessions is not None else None
        # The name from the folder itself, so nothing from the request ends up in a path
        saved = recording.list_ids(directory) if directory is not None else []
        session_id = next((i for i in saved if i == asked), None)
        if directory is None or session_id is None:
            return self._json({"error": "This session isn't there any more."}, 404)
        if self.session_control is not None and self.session_control.status()["session"] == session_id:
            return self._json({"error": "This session is still being rowed: use Discard on Live."}, 409)
        # On the event loop, as Discard: a few renames
        failed = recording.move_aside(directory, session_id)
        for name, exc in failed:
            log.warning("Could not move %s to the discarded folder: %s", name, exc)
        if recording.session_path(directory, session_id).exists():
            why = failed[0][1].strerror if failed else "it is still there"
            return self._json({"error": f"The Pi could not move it ({why})."}, 500)
        log.info("Session %s deleted (web page): moved to %s", session_id, directory / recording.DISCARDED)
        return self._json({"ok": True})

    async def _deleted_sessions(self, _request: web.Request) -> web.Response:
        """What was discarded or deleted and can still be put back (deleted.py)."""
        from .. import deleted

        if self.sessions is None:
            return self._json([])
        return self._json(await asyncio.to_thread(deleted.listed, self.sessions.directory))

    async def _with_deleted(self, request: web.Request, work: Callable[[Path, str], bool]) -> web.Response:
        if (refused := self._need_login(request)) is not None:
            return refused
        session_id = str((await self._body(request)).get("session", ""))
        if self.sessions is None:
            return self._json({"error": "This session isn't there any more."}, 404)
        try:
            done = await asyncio.to_thread(work, self.sessions.directory, session_id)
        except (OSError, ValueError) as exc:
            return self._json({"error": f"The Pi could not do it ({exc})."}, 500)
        if not done:
            return self._json({"error": "This session isn't there any more."}, 404)
        return self._json({"ok": True})

    async def _put_back(self, request: web.Request) -> web.Response:
        from .. import deleted

        return await self._with_deleted(request, deleted.put_back)

    async def _erase(self, request: web.Request) -> web.Response:
        from .. import deleted

        return await self._with_deleted(request, deleted.erase)

    async def _backup_contents(self, _request: web.Request) -> web.Response:
        """What a download of all sessions holds (session_backup.py)."""
        from .. import session_backup

        if self.sessions is None:
            return self._json({"sessions": 0, "bytes": 0, "raw_bytes": 0})
        return self._json(await asyncio.to_thread(session_backup.contents, self.sessions.directory))

    async def _backup(self, request: web.Request) -> web.StreamResponse:
        """All sessions as one zip, made while it is sent: nothing is written to the card."""
        from .. import session_backup

        if self.sessions is None:
            return self._json({"error": "not found"}, 404)
        name = f"oarlink-sessions-{datetime.now():%Y-%m-%d}.zip"
        response = web.StreamResponse(
            headers={
                **SECURITY_HEADERS,
                "Content-Type": "application/zip",
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
            }
        )
        await response.prepare(request)
        out = _Outgoing(response, asyncio.get_running_loop())
        file = cast(IO[bytes], out)
        raw = request.query.get("raw") == "1"
        try:
            await asyncio.to_thread(session_backup.write_zip, self.sessions.directory, file, raw)
            await asyncio.to_thread(out.finish)
            await response.write_eof()
        except ConnectionError as exc:
            log.info("The download of the sessions was stopped (%s)", exc)
            if request.transport is not None:
                request.transport.abort()  # or half a zip would end as if it were whole
        return response

    async def _restore(self, request: web.Request) -> web.Response:
        """Put the sessions of such a zip back. The zip waits on the card, not in memory (/tmp is memory)."""
        if (refused := self._need_login(request)) is not None:
            return refused
        from .. import session_backup

        if self.sessions is None:
            return self._json({"error": "Sessions are not saved on this Pi: turn that on first."}, 409)
        if self._session_running():
            return self._json(
                {"error": "A session is being rowed. Put the others back when it is done."}, 409
            )
        directory = self.sessions.directory
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=directory) as f:
                async for chunk in request.content.iter_chunked(1 << 20):
                    if shutil.disk_usage(directory).free < session_backup.KEEP_FREE:
                        return self._json({"error": "There is not enough room on the Pi's SD card."}, 507)
                    await asyncio.to_thread(f.write, chunk)
                counts = await asyncio.to_thread(session_backup.restore, directory, f)
        except session_backup.BackupError as exc:
            return self._json({"error": str(exc)}, 400)
        except OSError as exc:
            from ..recording import why_not_saved

            return self._json({"error": f"The Pi could not save them ({why_not_saved(exc)})."}, 500)
        log.info("Sessions put back (web page): %s", counts)
        return self._json({"ok": True, **counts})

    async def _upload_again(self, request: web.Request) -> web.Response:
        """Send again on a session's page: to where it was turned down (uploads.Uploader.again)."""
        if (refused := self._need_login(request)) is not None:
            return refused
        from .. import recording

        session_id = str((await self._body(request)).get("session", ""))
        if not recording.ID_PATTERN.fullmatch(session_id):
            return self._json({"error": "no such session"}, 404)
        try:
            names = self.send_again(session_id) if self.send_again is not None else []
        except OSError as exc:
            return self._json({"error": f"could not note it on the Pi ({exc.strerror or exc})"}, 500)
        if not names:
            return self._json(
                {"error": "It is switched off or not linked: see Settings, Sessions and services."}, 409
            )
        return self._json({"ok": True, "to": names})

    # ------------------------------------------------------------------ links (connections.py)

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
        if (refused := self._need_login(request)) is not None:
            return refused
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
        if (refused := self._need_login(request)) is not None:
            return refused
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
        if (refused := self._need_login(request)) is not None:
            return refused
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
        if (refused := self._need_login(request)) is not None:
            return refused
        from ..connections import LinkError, forget

        service = str((await self._body(request)).get("service", ""))
        try:
            forget(self.links_dir if service in PERSONAL_LINKS else self.secrets_dir, service)
        except LinkError as exc:
            return self._json({"error": str(exc)}, 400)
        self._apply()  # no key: no report, no upload
        return self._json({"ok": True})

    @staticmethod
    def _later(action: Callable[[], None]) -> None:
        """After the answer has gone out."""
        asyncio.get_running_loop().call_later(0.5, action)


def _from_this_pi(remote: str | None) -> bool:
    try:
        return ipaddress.ip_address(remote or "").is_loopback
    except ValueError:
        return False


async def _run(command: tuple[str, ...]) -> int:
    proc = await asyncio.create_subprocess_exec(*command)
    return await proc.wait()


def _tidied(s: settings_mod.Settings) -> settings_mod.Settings:
    """As the settings are once saved: the defaults of a new Pi have choices that can't apply yet."""
    return settings_mod.tidy(copy.deepcopy(s))


def _radio_names(adapters: list[Any]) -> list[dict[str, Any]]:
    from ..radio_layout import label

    return [{"name": a.name, "mac": a.mac, "usb": a.usb, "label": label(a)} for a in adapters]

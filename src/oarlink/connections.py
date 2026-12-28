# SPDX-License-Identifier: GPL-3.0-only
"""Linking Oarlink to intervals.icu, Strava and Claude from the web page (as the --setup-* tools do
in a terminal): each key is checked with its service before it is saved, beside the settings,
readable by the service only.

Strava needs the rower's own API application (strava.com/settings/api). Its "Authorization Callback
Domain" is set to the address the page was opened on (shown on the page), so Strava can send the
browser back to the Pi (/strava/callback). Where that is not possible, the address Strava ends on
can be pasted instead, as in the terminal (callback domain: localhost).
"""

from __future__ import annotations

import logging
import secrets
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

INTERVALS_FILE = "intervals.json"
STRAVA_FILE = "strava.json"
MQTT_FILE = "mqtt.json"  # the broker's password (also: python -m oarlink --setup-mqtt)
PELOTON_FILE = "peloton-auth.json"  # peloton.auth.AUTH_NAME (also: python -m oarlink --setup-peloton)
PENDING_S = 900.0  # a Strava authorisation must come back within this


class LinkError(Exception):
    """What went wrong, in words for the page."""


def linked(directory: Path, own: Path | None = None) -> dict[str, Any]:
    """Which services are linked (keys present), for the settings page. No secrets. `own`: the folder with
    the links of who rows now (people.py)."""
    own = own or directory
    from .claude_report import KEY_FILE
    from .uploads import read_secret

    intervals = read_secret(own / INTERVALS_FILE) or {}
    strava = read_secret(own / STRAVA_FILE) or {}
    claude = read_secret(directory / KEY_FILE) or {}
    mqtt = read_secret(directory / MQTT_FILE) or {}
    peloton = read_secret(directory / PELOTON_FILE) or {}
    return {
        "mqtt": {"linked": bool(mqtt.get("password"))},
        "peloton": {"linked": bool(peloton.get("refresh_token")), "name": peloton.get("name")},
        "intervals": {"linked": bool(intervals.get("api_key")), "name": intervals.get("name")},
        "strava": {"linked": bool(strava.get("refresh_token")), "name": strava.get("name")},
        "claude": {"linked": bool(claude.get("api_key"))},
    }


def forget(directory: Path, service: str) -> None:
    from .claude_report import KEY_FILE

    name = {"intervals": INTERVALS_FILE, "strava": STRAVA_FILE, "claude": KEY_FILE, "mqtt": MQTT_FILE,
            "peloton": PELOTON_FILE}.get(service)  # fmt: skip
    if name is None:
        raise LinkError(f"unknown service {service!r}")
    (directory / name).unlink(missing_ok=True)
    log.info("Link to %s removed (web page)", service)


async def link_intervals(directory: Path, api_key: str) -> str:
    """Check the key with intervals.icu and save it; returns the athlete's name."""
    import aiohttp

    from .uploads import IntervalsIcu, save_secret

    api_key = api_key.strip()
    if not api_key:
        raise LinkError("an API key, please (intervals.icu: Settings, Developer settings)")
    path = directory / INTERVALS_FILE
    trial = path.with_name(path.name + ".check")
    save_secret(trial, {"api_key": api_key})
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as http:
            name = await IntervalsIcu(trial).athlete_name(http)
    except Exception as exc:
        raise LinkError(f"intervals.icu did not accept the key ({_short(exc)})") from None
    finally:
        trial.unlink(missing_ok=True)
    save_secret(path, {"api_key": api_key, "since": time.time(), "name": name})
    log.info("Linked to intervals.icu as %s (web page)", name)
    return name


def save_mqtt_password(directory: Path, password: str) -> None:
    """The MQTT broker's password, beside the settings (the broker itself is checked at the restart)."""
    from .uploads import save_secret

    if not password:
        raise LinkError("a password, please; a broker without one needs nothing here")
    save_secret(directory / MQTT_FILE, {"password": password})
    log.info("MQTT password saved (web page)")


async def link_peloton(directory: Path, pasted: str) -> str:
    """Check the pasted Peloton sign-in with Peloton and save it; returns the user name."""
    import asyncio

    from .peloton import auth

    if not pasted.strip():
        raise LinkError("the two values from Peloton's website, please (the steps are above)")

    def check() -> str:
        path = directory / PELOTON_FILE
        name = auth.username(auth.set_up(path, pasted))
        data = auth.load(path) or {}
        auth.save(path, {**data, "name": name})
        return name

    try:
        name = await asyncio.to_thread(check)
    except ValueError as exc:
        raise LinkError(str(exc)) from None
    except Exception as exc:
        raise LinkError(f"could not check it with Peloton ({_short(exc)})") from None
    log.info("Signed in to Peloton as %s (web page)", name)
    return name


async def link_claude(directory: Path, api_key: str, model: str) -> None:
    """Check the key with Anthropic and save it."""
    import asyncio
    import importlib

    from .claude_report import KEY_FILE
    from .uploads import save_secret

    api_key = api_key.strip()
    if not api_key:
        raise LinkError("an API key, please (console.anthropic.com, API keys)")
    try:  # beside the rest: loading it takes a Pi 3 some ten seconds
        anthropic = await asyncio.to_thread(importlib.import_module, "anthropic")
    except ImportError:
        raise LinkError(
            "the Anthropic SDK is not installed on the Pi (pip install 'oarlink[claude]')"
        ) from None

    def check() -> None:
        anthropic.Anthropic(api_key=api_key, timeout=20.0).models.retrieve(model)

    try:
        await asyncio.to_thread(check)
    except anthropic.AuthenticationError:
        raise LinkError("Anthropic did not accept the key") from None
    except Exception as exc:
        raise LinkError(f"could not check the key ({_short(exc)})") from None
    save_secret(directory / KEY_FILE, {"api_key": api_key})
    log.info("Claude's key saved (web page)")


class StravaLinker:
    """The two halves of Strava's authorisation: the page starts it, Strava's redirect ends it."""

    def __init__(self, directory: Path, clock: Any = time.monotonic) -> None:
        self.directory = directory
        self.clock = clock
        self._pending: dict[str, tuple[str, str, Path, float]] = {}  # state -> (id, secret, whose, t)

    def start(self, client_id: str, client_secret: str, redirect_uri: str) -> str:
        """The address to send the browser to."""
        from .uploads import strava_authorize_url

        client_id, client_secret = client_id.strip(), client_secret.strip()
        if not client_id.isdigit() or not client_secret:
            raise LinkError("the Client ID (a number) and the Client Secret of your Strava API application")
        now = self.clock()
        self._pending = {k: v for k, v in self._pending.items() if now - v[3] < PENDING_S}
        state = secrets.token_urlsafe(16)
        self._pending[state] = (client_id, client_secret, self.directory, now)
        return strava_authorize_url(client_id, redirect_uri=redirect_uri, state=state)

    def pending_for(self, state: str) -> bool:
        """Not too old, and still for who rows now: another person may have been chosen meanwhile."""
        entry = self._pending.get(state)
        return entry is not None and entry[2] == self.directory and self.clock() - entry[3] < PENDING_S

    async def finish(self, state: str, code: str, scope: str) -> str:
        """Exchange Strava's code for tokens and save them; returns the athlete's name."""
        if not self.pending_for(state):
            raise LinkError("this Strava authorisation is unknown or too old; start again")
        client_id, client_secret, _whose, _t = self._pending.pop(state)
        return await self._exchange(client_id, client_secret, code, scope)

    async def finish_pasted(self, client_id: str, client_secret: str, address: str) -> str:
        """The terminal's way: the address Strava ended on (callback domain localhost), pasted."""
        from .uploads import strava_code_from

        code, scope = strava_code_from(address)
        if not code:
            raise LinkError("no code in that address")
        return await self._exchange(client_id.strip(), client_secret.strip(), code, scope)

    async def _exchange(self, client_id: str, client_secret: str, code: str, scope: str) -> str:
        import aiohttp

        from . import uploads

        if scope and "activity:write" not in scope:
            raise LinkError('Strava gave no permission to upload: tick "Upload your activities"')
        path = self.directory / STRAVA_FILE
        trial = path.with_name(path.name + ".check")  # a link that works stays until the new one does too
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as http:
                answer = await uploads.strava_exchange(http, client_id, client_secret, code)
                creds = {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "access_token": answer["access_token"],
                    "refresh_token": answer["refresh_token"],
                    "expires_at": answer["expires_at"],
                    "since": time.time(),
                }
                uploads.save_secret(trial, creds)
                name = await uploads.Strava(trial).athlete_name(http)
        except Exception as exc:
            raise LinkError(f"Strava did not accept it ({_short(exc)})") from None
        finally:
            trial.unlink(missing_ok=True)
        uploads.save_secret(path, {**creds, "name": name})
        log.info("Linked to Strava as %s (web page)", name)
        return name


def _short(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    return text if len(text) <= 120 else text[:117] + "..."

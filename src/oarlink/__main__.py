# SPDX-License-Identifier: GPL-3.0-only
"""Start Oarlink.

    python -m oarlink                          # everything from /etc/oarlink/settings.toml
    python -m oarlink --set-pin                # choose the web page PIN
    python -m oarlink --setup-intervals        # uploads to intervals.icu (asks for the API key)
    python -m oarlink --setup-mqtt             # the MQTT broker's password (asks for it)
    python -m oarlink --setup-claude           # a report on each session by Claude (asks for an API key)
    python -m oarlink --setup-strava           # uploads to Strava (asks for your API app's details)
    python -m oarlink --upload ID              # send one saved session now
    python -m oarlink --fit ID OUT.fit         # write a saved session's FIT file
    python -m oarlink --tcx ID OUT.tcx         # ... or its TCX file
    python -m oarlink --source ftms            # override the rower for this run
    python -m oarlink --source replay --replay tests/data/smartrow_sniff2.log --loop

The rower is chosen automatically unless the settings or --source name one. Outputs:
BLE FTMS on the dongle (or on the only radio), ANT+ FE-C and heart rate with a stick.
Heart rate from an ANT+ strap and a BLE strap. The web page shows the status and changes
the settings. Taking a radio from BlueZ needs CAP_NET_ADMIN (root, or the systemd service).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import faulthandler
import functools
import getpass
import importlib.util
import logging
import math
import os
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__, diagnosis, radio, raw_capture, status
from . import settings as settings_mod
from .app import App
from .live_settings import LiveSettings, ReporterSlot
from .outputs import Output, pod_copy, pulley_copy
from .outputs.bike_ble import BikePersona
from .outputs.ble import BleOutput, Persona
from .outputs.cycling_ble import CPS_ADDRESS, CSC_ADDRESS, CyclingPersona
from .outputs.ftms_ble import BIKE_ADDRESS, DEFAULT_ADDRESS, AppOrder, FtmsBikePersona, FtmsPersona
from .outputs.hr_ble import DEFAULT_ADDRESS as HR_ADDRESS
from .outputs.hr_ble import HeartRatePersona
from .outputs.pm5_ble import DEFAULT_ADDRESS as PM5_ADDRESS
from .outputs.pm5_ble import Pm5Persona
from .outputs.pulley_copy import DEFAULT_ADDRESS as COPY_ADDRESS
from .protocols.antplus import FeState
from .protocols.ftms import Command
from .pulley import PulleyBridge
from .session import SessionManager
from .sources import Source, UnavailableSource
from .threads import post
from .translate import LANGUAGE_FILE, PagesLanguage

# outputs.one_radio_profile -> the persona a radio without sets offers ("cps", "csc" and "bike"
# are all the bike, which carries whichever of them are on)
PROFILE_KINDS: dict[str, type] = {
    "ftms": FtmsPersona,
    "pm5": Pm5Persona,
    "cps": BikePersona,
    "csc": BikePersona,
    "bike": BikePersona,
}

log = logging.getLogger("oarlink")

ANT_CHECK_S = 1.0  # how often a lost ANT+ stick is looked for
IDLE_RESTART_S = 300.0  # a restart Oarlink decides on itself waits until nobody rowed for this long
ANT_BACK_CHECKS = 5  # seen this many times in a row before it counts as back

SOURCES = (
    "auto", "smartrow", "ftms", "commodule", "pm5", "pm_usb", "s4", "flywheel", "waterrower_a1", "fdf",
    *settings_mod.BRAND_KINDS, "kettler", "nordictrack", "replay",
)  # fmt: skip
RESTART_EXIT_CODE = 75  # systemd (Restart=always) starts Oarlink again


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="oarlink", description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--config", type=Path, default=settings_mod.DEFAULT_PATH)
    p.add_argument("--set-pin", action="store_true", help="choose the web page PIN and exit")
    p.add_argument("--setup-intervals", action="store_true", help="set up uploads to intervals.icu and exit")
    p.add_argument("--setup-mqtt", action="store_true", help="save the MQTT broker's password and exit")
    p.add_argument(
        "--setup-claude", action="store_true", help="save an Anthropic API key for Claude's reports and exit"
    )
    p.add_argument("--setup-strava", action="store_true", help="set up uploads to Strava and exit")
    p.add_argument("--setup-peloton", action="store_true", help="save your Peloton sign-in and exit")
    p.add_argument(
        "--peloton",
        choices=("test", "forget", "update", "history", "index", "calendar"),
        help="Peloton by hand: check or forget the sign-in, fetch new classes, your history, rebuild the "
        "index, or show the calendar skylines it would add",
    )
    p.add_argument("--upload", metavar="ID", help="send a saved session to every set-up destination and exit")
    p.add_argument("--fit", nargs=2, metavar=("ID", "OUT"), help="write a saved session's FIT file and exit")
    p.add_argument("--tcx", nargs=2, metavar=("ID", "OUT"), help="write a saved session's TCX file and exit")
    p.add_argument("--source", choices=SOURCES, help="override the rower for this run")
    p.add_argument("--replay", type=Path, help="capture to play back with --source replay")
    p.add_argument(
        "--replay-kind",
        choices=("smartrow", "ftms", "s4", "flywheel", "waterrower_a1", "fdf"),
        help="capture format (flywheel: an Open Rowing Monitor recording, with [flywheel] profile; "
        "waterrower_a1: the paddle's pulses, from [flywheel] capture; fdf: a file of fdf-console-recorder)",
    )
    p.add_argument("--speed", type=float, default=1.0, help="replay speed")
    p.add_argument("--loop", action="store_true", help="replay over and over")
    p.add_argument("--s4-capture", type=Path, help="with the S4: also write every S4 line to this file")
    p.add_argument("--no-web", action="store_true", help="no web page")
    p.add_argument("--status-file", type=Path, default=status.DEFAULT_PATH)
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"oarlink {__version__}")
    args = p.parse_args(argv)
    if args.source == "replay" and args.replay is None:
        p.error("--source replay needs --replay FILE")
    return args


PIN_TRIES = 5


def set_pin(path: Path) -> int:
    from .web import LOGINS_FILE, hash_pin, valid_pin

    s = settings_mod.load(path)
    for _ in range(PIN_TRIES):
        pin = getpass.getpass("New PIN (6-12 digits, not shown as you type): ")
        if not valid_pin(pin):
            print("A PIN is 6 to 12 digits. Try again.", file=sys.stderr)
        elif getpass.getpass("Again: ") != pin:
            print("The two PINs differ. Try again.", file=sys.stderr)
        else:
            break
    else:
        print("No PIN set.", file=sys.stderr)
        return 1
    s.web.pin_hash = hash_pin(pin)
    settings_mod.save(s, path)
    # A new PIN also puts out whoever knew the old one
    (path.parent / LOGINS_FILE).unlink(missing_ok=True)
    print(f"PIN saved in {path}. Every device logs in again after Oarlink restarts.")
    return 0


def _secrets_dir(args: argparse.Namespace) -> Path:
    return Path(args.config).parent


def setup_mqtt(args: argparse.Namespace) -> int:
    from .uploads import save_secret

    password = getpass.getpass("MQTT password (empty: none): ")
    path = _secrets_dir(args) / "mqtt.json"
    save_secret(path, {"password": password})
    print(f"Saved in {path} (readable by the service only)")
    return 0


def peloton_paths(args: argparse.Namespace, s: settings_mod.Settings) -> Any:
    from .peloton import Paths

    state = Path(s.sessions.directory).parent  # /var/lib/oarlink
    return Paths(
        auth=_secrets_dir(args) / "peloton-auth.json",
        cache=state / "peloton-cache",
        index=state / "peloton" / "classes.json",
        sessions=Path(s.sessions.directory),
    )


def peloton_tool(args: argparse.Namespace) -> int:
    """Peloton by hand, as the service user: the sign-in, and the jobs the service runs on its own."""
    from .peloton import auth, plans

    s = settings_mod.load(args.config)
    p = peloton_paths(args, s)
    if args.setup_peloton:
        print((auth.__doc__ or "").split("\n\n", 3)[3])  # how to get the sign-in to paste
        try:
            token = auth.set_up(p.auth, getpass.getpass("Paste the two values (hidden): "))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"Saved in {p.auth}. Signed in to Peloton as {auth.username(token)}.")
        print("Close the private browser window now (without signing out).")
        if not s.peloton.enabled:
            print("Turn it on with [peloton] enabled = true in the settings.")
        return 0
    command = args.peloton
    if command == "forget":
        p.auth.unlink(missing_ok=True)
        print("Saved Peloton sign-in deleted.")
        return 0
    try:
        if command == "test":
            print(f"Peloton sign-in works: {auth.username(auth.access_token(p.auth))}.")
            return 0
        if command in ("update", "history"):
            client = plans.signed_in(p.auth)
            if command == "update":
                print("Fetching new classes, one request a second: the first time takes a while ...")
                n = plans.fetch(client, p.cache, minutes=list(plans.CLASS_LENGTHS), refresh=True)
                print(f"{n} classes downloaded.")
            print(f"Your workout history: {plans.fetch_history(client, p.cache)} workouts.")
        if command == "calendar":
            return asyncio.run(_peloton_calendar(args, p))
    except auth.SignInNeeded as exc:
        print(exc, file=sys.stderr)
        return 1
    except (plans.Refused, plans.GaveUp) as exc:
        print(f"Peloton: {exc}", file=sys.stderr)
        return 1
    entries = plans.build_index(p.cache, p.sessions)
    plans.write_index(entries, p.index)
    print(f"Indexed {len(entries)} classes into {p.index}.")
    return 0


async def _peloton_calendar(args: argparse.Namespace, p: Any) -> int:
    from datetime import date

    import aiohttp

    from .peloton.calendar import add_skylines
    from .uploads import IntervalsIcu

    intervals = IntervalsIcu(_secrets_dir(args) / "intervals.json")
    if not intervals.configured():
        print("intervals.icu is not set up (--setup-intervals).", file=sys.stderr)
        return 1
    async with aiohttp.ClientSession() as http:
        for line in await add_skylines(http, intervals, p.cache, date.today(), dry_run=True):
            print(line)
    return 0


def setup_claude(args: argparse.Namespace) -> int:
    """An Anthropic API key (console.anthropic.com) for Claude's session reports, checked, then saved
    beside the settings like the other keys. claude.enabled turns the reports on."""
    from .claude_report import KEY_FILE
    from .uploads import save_secret

    try:
        import anthropic
    except ImportError:
        print("The Anthropic SDK is not installed: pip install 'oarlink[claude]'", file=sys.stderr)
        return 1
    key = getpass.getpass("Anthropic API key: ").strip()
    if not key:
        print("No key; nothing saved.", file=sys.stderr)
        return 1
    s = settings_mod.load(args.config)
    try:
        anthropic.Anthropic(api_key=key).models.retrieve(s.claude.model)
    except anthropic.AuthenticationError:
        print("Anthropic did not accept the key; nothing saved.", file=sys.stderr)
        return 1
    except anthropic.APIError as exc:
        print(f"Could not check the key ({exc}); nothing saved.", file=sys.stderr)
        return 1
    path = _secrets_dir(args) / KEY_FILE
    save_secret(path, {"api_key": key})
    print(f"Saved in {path} (readable by the service only).")
    if not s.claude.enabled:
        print("Turn the reports on with enabled = true under [claude] in the settings.")
    return 0


def claude_reporter(
    args: argparse.Namespace, s: settings_mod.Settings, pages: Callable[[], str] = lambda: "en"
) -> Any:
    """Claude's session reports, when turned on, set up and the SDK is there; else None."""
    if not (s.claude.enabled and s.sessions.save):
        return None
    # Not loaded here: that takes a Pi 3 some ten seconds, in which nothing else runs (25 Dec 2026)
    if importlib.util.find_spec("anthropic") is None:
        log.warning(
            "Claude reports are on but the Anthropic SDK is not installed (pip install 'oarlink[claude]')"
        )
        return None
    from .claude_report import KEY_FILE, ClaudeReporter
    from .uploads import IntervalsIcu

    reporter = ClaudeReporter(
        Path(s.sessions.directory),
        _secrets_dir(args) / KEY_FILE,
        model=s.claude.model,
        effort=s.claude.effort,
        language=s.claude.language,
        goal=s.claude.goal,
        sessions_per_week=s.claude.sessions_per_week,
        intervals=IntervalsIcu(_secrets_dir(args) / "intervals.json"),
        pages=pages,
    )
    if not reporter.configured():
        log.warning("Claude reports are on but there is no key (python -m oarlink --setup-claude)")
        return None
    log.info("Claude reports on (%s, effort %s)", s.claude.model, s.claude.effort)
    return reporter


def mqtt_output(args: argparse.Namespace, s: settings_mod.Settings) -> Any:
    from .outputs.mqtt import MqttOutput
    from .uploads import read_secret

    secret = read_secret(_secrets_dir(args) / "mqtt.json") or {}
    m = s.mqtt
    return MqttOutput(m.broker.strip(), m.port, m.topic, m.username, str(secret.get("password", "")), m.tls)


def destinations(args: argparse.Namespace, s: settings_mod.Settings) -> list[Any]:
    from .uploads import IntervalsIcu, Strava

    out: list[Any] = []
    if s.uploads.intervals:
        out.append(IntervalsIcu(_secrets_dir(args) / "intervals.json", mode=s.uploads.intervals_mode))
    if s.uploads.strava:
        out.append(Strava(_secrets_dir(args) / "strava.json"))
    return out


async def _setup_intervals(args: argparse.Namespace) -> int:
    import time

    import aiohttp

    from .uploads import IntervalsIcu, save_secret

    print("intervals.icu: Settings, Developer settings, API key.")
    key = getpass.getpass("API key: ").strip()
    if not key:
        return 1
    path = _secrets_dir(args) / "intervals.json"
    save_secret(path, {"api_key": key, "since": time.time()})
    async with aiohttp.ClientSession() as http:
        try:
            name = await IntervalsIcu(path).athlete_name(http)
        except Exception as exc:
            path.unlink()
            print(f"intervals.icu did not accept the key ({exc}); nothing saved.", file=sys.stderr)
            return 1
    print(f"Saved in {path}. Sessions rowed from now on go to intervals.icu as {name}.")
    return 0


async def _setup_strava(args: argparse.Namespace) -> int:
    import time

    import aiohttp

    from . import uploads

    print("Strava: you need your own API application, from https://www.strava.com/settings/api")
    print("(Authorization Callback Domain: localhost). Its Client ID and Client Secret, please.")
    client_id = input("Client ID: ").strip()
    client_secret = getpass.getpass("Client Secret: ").strip()
    print("\nOpen this address, press Authorize, and allow uploading your activities:\n")
    print("  " + uploads.strava_authorize_url(client_id) + "\n")
    print('The browser then fails to open a "localhost" page. Copy that page\'s address and paste it here.')
    code, scope = uploads.strava_code_from(input("Address: "))
    if not code:
        print("No code in that address.", file=sys.stderr)
        return 1
    if scope and "activity:write" not in scope:
        print('Strava gave no permission to upload: tick "Upload your activities".', file=sys.stderr)
        return 1
    async with aiohttp.ClientSession() as http:
        try:
            answer = await uploads.strava_exchange(http, client_id, client_secret, code)
        except Exception as exc:
            print(f"Strava did not accept the code ({exc}).", file=sys.stderr)
            return 1
        path = _secrets_dir(args) / "strava.json"
        uploads.save_secret(
            path,
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "access_token": answer["access_token"],
                "refresh_token": answer["refresh_token"],
                "expires_at": answer["expires_at"],
                "since": time.time(),
            },
        )
        name = await uploads.Strava(path).athlete_name(http)
    print(f"Saved in {path}. Sessions rowed from now on go to Strava as {name}.")
    print(
        "Switch off other uploads of the same sessions (the SmartRow app's own Strava link),"
        " or they arrive twice."
    )
    return 0


def pages_language_of(s: settings_mod.Settings) -> PagesLanguage:
    return PagesLanguage(Path(s.sessions.directory).parent / LANGUAGE_FILE if s.sessions.save else None)


async def _upload(args: argparse.Namespace, s: settings_mod.Settings) -> int:
    import aiohttp

    from .uploads import Uploader

    code = pages_language_of(s).code
    uploader = Uploader(Path(s.sessions.directory), destinations(args, s), language=lambda: code)
    ready = [d for d in uploader.destinations if d.configured()]
    if not ready:
        print("No destination is set up (--setup-intervals, --setup-strava).", file=sys.stderr)
        return 1
    async with aiohttp.ClientSession() as http:
        for d in ready:
            await uploader.send(http, d, args.upload)
    for title, state in uploader.status().items():
        print(f"{title}: {state['last'] or 'not set up'}")
    return 0


def tools(args: argparse.Namespace) -> int | None:
    """The one-off commands; None when this is a normal run."""
    if args.set_pin:
        return set_pin(args.config)
    if args.setup_intervals:
        return asyncio.run(_setup_intervals(args))
    if args.setup_strava:
        return asyncio.run(_setup_strava(args))
    if args.setup_mqtt:
        return setup_mqtt(args)
    if args.setup_claude:
        return setup_claude(args)
    if args.setup_peloton or args.peloton:
        return peloton_tool(args)
    if not (args.upload or args.fit or args.tcx):
        return None
    s = settings_mod.load(args.config)
    if args.fit or args.tcx:
        from . import fit, recording, tcxfile

        session_id, out = args.fit or args.tcx
        record = recording.read(Path(s.sessions.directory), session_id)
        Path(out).write_bytes(fit.build(record) if args.fit else tcxfile.build(record))
        print(f"Wrote {out}")
        return 0
    return asyncio.run(_upload(args, s))


def _rssi(owner: Any) -> int | None:
    """The signal (dBm) a Bluetooth device had when Oarlink last connected to it or heard it."""
    link = _ble_link(owner)
    inner = getattr(owner, "inner", None) or owner
    for value in (
        getattr(link, "rssi", None),
        getattr(inner, "rssi", None),
        getattr(inner, "seen_rssi", None),
    ):
        if isinstance(value, int):
            return value
    return None


def _ble_link(owner: Any) -> Any:
    """The BleLink a Bluetooth source or the seat pod connects through, if it has one."""
    inner = getattr(owner, "inner", None) or owner
    link = getattr(inner, "link", None) or getattr(inner, "_link", None)
    return link if hasattr(link, "address_type") else None


# A dongle plugged in while something for the apps had no place restarts Oarlink after this long
# without a stroke, so nobody loses their apps mid-row.
QUIET_FOR_NEW_DONGLE_S = 60.0


class Runtime:
    """Builds and runs one configuration; `restart()` ends it so the service starts afresh."""

    def __init__(
        self, args: argparse.Namespace, s: settings_mod.Settings, settings_problem: str | None = None
    ) -> None:
        self.args = args
        self.settings = s
        self.settings_problem = settings_problem  # the settings file was unusable (settings.load_or_recover)
        self.problems: list[str] = []  # what went wrong while building this run; the pages show it
        from .battery import Batteries

        # the sensors' batteries: the page, the findings, MQTT; kept next to the sessions over restarts
        self.batteries = Batteries(
            path=Path(s.sessions.directory).parent / "batteries.json" if s.sessions.save else None
        )
        self.restart_requested = False
        self.task: asyncio.Task[Any] | None = None
        self.app: App | None = None
        self.bridge: PulleyBridge | None = None  # SmartRow pulley <-> its copy for the SmartRow app
        self._lost_tasks: set[asyncio.Task[None]] = set()  # restarts after an apps radio went away

    def restart(self) -> None:
        self.restart_requested = True
        if self.task is not None:
            self.task.cancel()

    def take_radios(self, adapters: Any) -> None:
        """Take the apps' radios from BlueZ. One that has gone since the radios were picked is
        lost like one that stops answering: start afresh without it (20 Dec 2026: a dongle pulled
        while Oarlink restarted left the rowing apps off until the next restart)."""
        for adapter in adapters:
            if radio.release(adapter):
                continue
            if not any(a.mac and a.mac == adapter.mac for a in radio.list_adapters()):
                log.warning("%s (%s) is gone since the radios were picked", adapter.name, adapter.mac)
                self.radio_lost(adapter)

    def radio_lost(self, adapter: radio.Adapter, wait_s: float = 15.0) -> None:
        """An apps radio stopped answering. A dongle that hangs is reset by the kernel and comes
        back under another hciN (15 Dec 2026: hci1 became hci2), so wait for its MAC to show up
        again and start afresh, which picks the radios anew. Without this the apps stayed off until
        someone restarted Oarlink."""
        if self.restart_requested or self._lost_tasks:
            return

        async def restart_when_back() -> None:
            loop = asyncio.get_running_loop()
            end = loop.time() + wait_s
            await asyncio.sleep(1.0)
            while loop.time() < end:
                if any(a.mac and a.mac == adapter.mac for a in radio.list_adapters()):
                    break
                await asyncio.sleep(1.0)
            else:
                log.warning("%s (%s) did not come back; restarting without it", adapter.name, adapter.mac)
            log.warning("Restarting to pick the radios anew after losing %s", adapter.name)
            self.restart()

        task = asyncio.get_running_loop().create_task(restart_when_back())
        self._lost_tasks.add(task)
        task.add_done_callback(self._lost_tasks.discard)

    async def remember_devices(
        self, known: Any, source: Any, coach: Callable[[], Any], every_s: float = 5.0
    ) -> None:
        """Keep the rower and the seat pod in use in My devices (the strap keeps itself): looked at
        every few seconds, so no source needs to know about it."""
        while True:
            await asyncio.sleep(every_s)
            for role, owner in (("rower", source), ("seat_pod", getattr(coach(), "pod", None))):
                link = _ble_link(owner)
                if link is not None and link.connected and link.address:
                    known.remember(role, link.address, link.device_name, link.address_type)

    async def watch_dongles(
        self, adapters: list[radio.Adapter], quiet_s: Callable[[], float], every_s: float = 10.0
    ) -> None:
        """Something for the apps had no place: start afresh when another dongle is plugged in, which
        places the apps anew (radio_layout.place), but not while someone rows (quiet_s: seconds
        since the last stroke; a restart waits for QUIET_FOR_NEW_DONGLE_S of it)."""
        known = {a.mac for a in adapters if a.mac}
        new: radio.Adapter | None = None
        while True:
            await asyncio.sleep(every_s)
            if new is None:
                now = await asyncio.to_thread(radio.list_adapters)
                found = [a for a in now if a.usb and a.mac not in known]
                if not found:
                    continue
                new = found[0]
                log.info("A dongle was plugged in (%s); placing the apps anew when nobody rows", new.mac)
            if quiet_s() >= QUIET_FOR_NEW_DONGLE_S:
                log.warning("Restarting to place the apps on the new dongle %s", new.mac)
                self.restart()
                return

    def ant_lost(self, loop: asyncio.AbstractEventLoop, wait_s: float = 600.0) -> None:
        """The ANT+ stick left the USB bus (AntStick.on_lost, from a thread): restart once it is back,
        which opens it afresh. A stick that stays away leaves ANT+ off, with the problem on the page."""

        async def restart_when_back() -> None:
            from .antstick import stick_present

            end = loop.time() + wait_s
            await asyncio.sleep(2.0)
            # The stick must stay on the bus for ANT_BACK_CHECKS checks in a row: pulling it out
            # bounces, and on 16 December 2026 a restart in the second it was briefly seen found
            # it gone again, so Oarlink ran without ANT+ after it was put back.
            present = 0
            while loop.time() < end:
                present = present + 1 if await asyncio.to_thread(stick_present) else 0
                if present >= ANT_BACK_CHECKS:
                    log.warning("The ANT+ stick is back; restarting to open it again")
                    self.restart()
                    return
                await asyncio.sleep(ANT_CHECK_S)
            log.warning("The ANT+ stick did not come back within %.0f s; ANT+ stays off", wait_s)

        def start() -> None:
            if self.restart_requested or self._lost_tasks:
                return
            task = loop.create_task(restart_when_back())
            self._lost_tasks.add(task)
            task.add_done_callback(self._lost_tasks.discard)

        post(loop, start)

    def own_addresses(self) -> set[str]:
        return {
            DEFAULT_ADDRESS,
            COPY_ADDRESS,
            PM5_ADDRESS,
            CPS_ADDRESS,
            CSC_ADDRESS,
            BIKE_ADDRESS,
            pod_copy.DEFAULT_ADDRESS,
            HR_ADDRESS,
        }

    def rower_address(self) -> str | None:
        src: Any = self.app.source if self.app else None
        inner = getattr(src, "inner", None) or src
        link = getattr(inner, "link", None)
        address = getattr(link, "address", None) or getattr(inner, "address", None)
        return str(address) if address else None

    def build_source(
        self, plan: radio.Plan, hub: Any, idle_s: Any, may_switch: Any = lambda: False
    ) -> Source:
        args, s = self.args, self.settings
        kind = args.source or s.source.kind
        address = s.source.rower_address or None
        rower_radio = plan.source("rower")
        central = rower_radio.name if rower_radio else None

        def make(kind: str, address: str | None) -> Source:
            if kind == "flywheel":
                from .flywheel.profiles import parse_settings, rower_settings
                from .sources.flywheel_gpio import FlywheelSource

                fw = s.flywheel
                return FlywheelSource(
                    rower_settings(fw.profile, parse_settings(fw.rower_settings)),
                    chip=fw.gpio_chip,
                    pin=fw.gpio_pin,
                    flank=fw.flank,
                    debounce_us=fw.debounce_us,
                    profile=fw.profile,
                    capture=Path(fw.capture) if fw.capture else None,
                )
            if kind == "waterrower_a1":
                from .sources.waterrower_a1 import WaterRowerA1Source

                fw = s.flywheel
                return WaterRowerA1Source(
                    chip=fw.gpio_chip,
                    pin=fw.gpio_pin,
                    flank=fw.flank,
                    debounce_us=fw.debounce_us,
                    capture=Path(fw.capture) if fw.capture else None,
                )
            if kind == "pm_usb":
                from .sources.pm_usb import PmUsbSource

                return PmUsbSource()
            if kind == "kettler":
                from .sources.kettler_rfcomm import KettlerSource

                return KettlerSource(s.source.rower_address.strip(), s.source.rfcomm_channel)
            if kind == "nordictrack":
                from .sources.nordictrack_ifit import NordicTrackSource

                return NordicTrackSource(s.source.rower_address)
            if kind == "s4":
                from .sources.s4_usb import S4Source

                return S4Source(capture=args.s4_capture)
            if kind == "fdf":
                from .sources.fdf_usb import FdfSource

                return FdfSource()
            if central is None:
                raise RuntimeError(f"a {kind} rower needs a second Bluetooth radio (USB dongle)")
            if kind in settings_mod.BRAND_KINDS:
                from .rowers import by_id
                from .sources.brand_ble import BrandRowerSource

                chosen = None if kind == "ble_rower" else [by_id(kind)]
                return BrandRowerSource(
                    central, hub=hub, address=address, exclude=self.own_addresses, protocols=chosen
                )
            if kind == "pm5":
                from .sources.pm5_ble import Pm5Source

                return Pm5Source(central, hub=hub, address=address, exclude=self.own_addresses)
            if kind in ("ftms", "commodule"):
                from .sources.ftms_ble import FtmsSource

                return FtmsSource(central, hub=hub, address=address, exclude=self.own_addresses)
            from .sources.smartrow_ble import SmartRowSource

            return SmartRowSource(
                central,
                address=address,
                exclude_addresses=tuple(self.own_addresses()),
                idle_s=idle_s,
                hub=hub,
                bridge=self.bridge,
            )

        if kind == "replay":
            from .sources.replay import ReplaySource

            name = args.replay.name.lower()
            replay_kind = args.replay_kind or (
                "smartrow" if "smartrow" in name else "s4" if "s4" in name else "ftms"
            )
            if replay_kind == "flywheel":
                from .flywheel.profiles import parse_settings, rower_settings

                fw = s.flywheel
                return ReplaySource(
                    "flywheel",
                    args.replay,
                    speed=args.speed,
                    loop=args.loop,
                    rower_settings=rower_settings(fw.profile, parse_settings(fw.rower_settings)),
                )
            return ReplaySource(replay_kind, args.replay, speed=args.speed, loop=args.loop)
        if kind != "auto":
            return make(kind, address)
        from .sources.auto import AutoSource
        from .sources.s4_usb import find_port

        async def s4_present() -> bool:
            return await asyncio.to_thread(find_port) is not None

        async def pm_usb_present() -> bool:
            from .sources.pm_usb import find_pm

            return await asyncio.to_thread(find_pm) is not None

        return AutoSource(
            make,
            hub,
            s4_present,
            exclude=self.own_addresses,
            may_switch=may_switch,
            pm_usb_present=pm_usb_present,
        )

    async def run(self) -> None:
        args, s = self.args, self.settings
        self.task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        session_box: list[SessionManager] = []
        from .watchdog import Watchdog

        dog = asyncio.create_task(
            Watchdog(
                last_tick=lambda: self.app.last_tick if self.app is not None else None,
                idle=lambda: (
                    not session_box
                    or not session_box[0].has_rowed
                    or session_box[0].idle_s(loop.time()) > IDLE_RESTART_S
                ),
                restart=self.restart,
                clock=loop.time,
            ).run()
        )
        try:
            await self._run(args, s, loop, session_box)
        finally:
            dog.cancel()

    async def _run(
        self,
        args: argparse.Namespace,
        s: settings_mod.Settings,
        loop: asyncio.AbstractEventLoop,
        session_box: list[SessionManager],
    ) -> None:
        adapters = radio.list_adapters()
        log.info(
            "Bluetooth adapters: %s",
            ", ".join(f"{a.name}={a.mac or '?'} ({'usb' if a.usb else 'built-in'})" for a in adapters)
            or "none",
        )
        from . import radio_layout

        kind = args.source or s.source.kind
        try:
            lay = radio_layout.layout(s, adapters, kind)
        except RuntimeError as exc:
            # A radio named in the settings that isn't there (a dongle unplugged, another Pi) ended
            # Oarlink at every start before the 13 Dec 2026 review, web page and all.
            log.error("%s: choosing the radios automatically", exc)
            self.problems.append(
                f"The [radio] settings don't fit the radios on this Pi ({exc}); "
                "they were chosen automatically. Fix [radio] in settings.toml."
            )
            lay = radio_layout.layout(
                dataclasses.replace(s, radio=settings_mod.RadioSettings()), adapters, kind
            )
        plan = lay.plan
        from .sources.scan import ScanHub

        hubs = {a.name: ScanHub(a.name) for a in plan.source_radios}  # one scanner per radio that reads

        def hub_for(role: str) -> Any:
            a = plan.source(role)
            return hubs.get(a.name) if a is not None else None

        hub = hub_for("rower")

        o = s.outputs
        use_ble = plan.peripheral is not None and any(keys for _, keys in lay.groups)
        smartrow = (args.source or s.source.kind) in ("auto", "smartrow")
        pod_copy_wanted = use_ble and o.seat_pod_copy and s.coach.seat_sensor == "pod"
        log.info(
            "Radios: rower and strap on %s, apps on %s%s%s%s",
            plan.central.name if plan.central else "none",
            plan.peripheral.name if plan.peripheral else "none",
            f", cycling profiles on {plan.second.name}" if plan.second else "",
            "".join(f", {role} on {a.name}" for role, a in plan.sources.items()),
            " (one radio: the apps' radio reads the sources too)" if plan.shared else "",
        )
        placed = {k for _, keys in lay.groups for k in keys}
        for key in lay.unplaced:
            label = radio_layout.LABELS[key]
            log.warning("No place on the Bluetooth radios for the %s", label)
            self.problems.append(
                f"No place left on the Bluetooth dongles for the {label}: turn off something you "
                "don't use in Settings, or plug in another dongle."
            )
        if use_ble and s.outputs.smartrow_copy and smartrow and "smartrow_copy" in placed:
            self.bridge = PulleyBridge()
        pod_bridge = PulleyBridge() if pod_copy_wanted and "pod_copy" in placed else None
        copy_host: BleOutput | None = None  # the radio the pod's copy goes on
        try:
            source = self.build_source(
                plan,
                hub,
                lambda: session_box[0].idle_s(loop.time()) if session_box else 0.0,
                lambda: not session_box[0].has_rowed if session_box else True,
            )
        except RuntimeError as exc:
            log.error("%s; change the rower on the web page", exc)
            source = UnavailableSource(str(exc))
        session = SessionManager(source.capabilities)
        session_box.append(session)

        def on_command(command: Command) -> None:
            if self.app is not None:
                self.app.handle_command(command)

        def on_heart_rate(bpm: int, time: float, src: str) -> None:
            if self.app is not None:
                self.app.heart_rate(bpm, time, src)

        outputs: list[Output] = []
        if use_ble and plan.peripheral is not None:
            made: dict[str, Persona] = {}
            ftms_apps = AppOrder()
            if s.outputs.ftms:
                made["ftms"] = FtmsPersona(
                    name=s.outputs.name,
                    on_command=on_command,
                    capabilities=lambda: session.capabilities,
                    apps=ftms_apps,
                )
            if s.outputs.pm5:
                made["pm5"] = Pm5Persona(on_heart_rate=lambda bpm: on_heart_rate(bpm, loop.time(), "pm5_app"))
            # One bike with FTMS, CPS and CSC as they are on (bike_ble.py: one identity for watches
            # that pair, and one device in Zwift's lists)
            if s.outputs.cps or s.outputs.csc or s.outputs.ftms_bike:
                made["bike"] = BikePersona(
                    s.outputs.name,
                    ftms_bike=FtmsBikePersona(
                        name=s.outputs.name,
                        on_command=on_command,
                        capabilities=lambda: session.capabilities,
                        apps=ftms_apps,
                    )
                    if s.outputs.ftms_bike
                    else None,
                    cps=CyclingPersona(True, s.outputs.name, wheel_mm=s.outputs.wheel_mm)
                    if s.outputs.cps
                    else None,
                    csc=CyclingPersona(False, s.outputs.name, wheel_mm=s.outputs.wheel_mm)
                    if s.outputs.csc
                    else None,
                )
            # The heart rate as a sensor of its own, for apps that take it only from one (CityRow Go):
            # with the cycling profiles, so on a second dongle it leaves the rowing apps their room
            if s.outputs.heart_rate_sensor:
                made["hr_sensor"] = HeartRatePersona(s.outputs.name)
            # radio_layout places them on the dongles with room; the copies are offered below on
            # the radio radio_layout put them on
            groups = [(adapter, [made[k] for k in keys if k in made]) for adapter, keys in lay.groups]
            # a radio without sets offers only the first: the one the settings choose
            profile = PROFILE_KINDS[s.outputs.one_radio_profile]
            keys_dir = Path(s.sessions.directory).parent
            for n, (adapter, group) in enumerate(groups):
                group.sort(key=lambda p: not isinstance(p, profile))
                ble = BleOutput(
                    group,
                    transport=f"hci-socket:{adapter.index}",
                    keys_file=str(keys_dir / ("bluetooth-keys.json" if n == 0 else "bluetooth-keys-2.json")),
                    on_lost=functools.partial(self.radio_lost, adapter),
                )
                if plan.shared and adapter is plan.peripheral:
                    from .sources import ble_backend

                    ble_backend.share(adapter.name, ble)  # the sources are read through its Bumble device
                keys = lay.groups[n][1]
                if self.bridge is not None and "smartrow_copy" in keys:
                    pulley_copy.offer(ble, self.bridge)
                if pod_bridge is not None and "pod_copy" in keys:
                    copy_host = ble
                    pod_copy.offer(ble, pod_bridge)
                outputs.append(ble)
        background = []
        from . import known_devices
        from .known_devices import FILE as KNOWN_FILE
        from .known_devices import KnownDevices

        # My devices (Devices page): the rower, straps and seat pods used, kept beside the sessions
        known = KnownDevices(Path(s.sessions.directory).parent / KNOWN_FILE if s.sessions.save else None)
        known_devices.ACTIVE = known  # searches for a rower or seat pod prefer what it knows
        recorder = None  # (set below with sessions.save; the strap hands it the RR intervals)
        strap_radio = plan.source("strap")
        ble_strap: Any = None  # the Bluetooth strap, for its signal on the Devices page
        if s.heart_rate.ble_strap and strap_radio is not None and hub_for("strap") is not None:
            from .sources.heartrate_ble import HeartRateStrap

            def not_the_strap() -> set[str]:
                rower = self.rower_address()
                return self.own_addresses() | ({rower} if rower else set())

            strap = HeartRateStrap(
                strap_radio.name,
                on_heart_rate,
                hub=hub_for("strap"),
                address=s.heart_rate.strap_address or None,
                exclude=not_the_strap,
                on_rr=lambda rr: recorder.add_rr(rr) if recorder is not None else None,
                quiet=lambda: session.hr_source not in (None, "ble_strap"),
                hold=lambda: not s.heart_rate.ble_beside_ant and session.hr_source == "ant_strap",
                on_battery=lambda name, pct: self.batteries.report(name, pct),
                memory=known,
            )
            background.append(strap.run)
            ble_strap = strap

        if s.witmotion.enabled and strap_radio is not None and hub_for("strap") is not None:
            # on the radio that reads the strap: on testdag 5 it carried the WitMotion at 50 Hz
            # beside the SmartRow and the pod
            from .sources.witmotion_ble import WitMotion

            def not_the_motion_sensor() -> set[str]:
                rower = self.rower_address()
                return self.own_addresses() | ({rower} if rower else set())

            witmotion = WitMotion(
                strap_radio.name,
                hub_for("strap"),
                address=s.witmotion.address or None,
                exclude=not_the_motion_sensor,
                on_battery=lambda pct: self.batteries.report("Motion sensor", pct),
            )
            background.append(witmotion.run)

        stick = None
        if s.outputs.ant or s.heart_rate.ant_strap or s.temperature.ant:
            from .antstick import AntStick

            stick = AntStick(on_lost=functools.partial(self.ant_lost, asyncio.get_running_loop()))
            try:
                await asyncio.to_thread(stick.open)
            except Exception as exc:
                log.warning("No ANT+: %s", exc)
                stick = None
                from .antstick import stick_present

                # No stick on the bus (yet): start ANT+ when one is put in. A stick that is there
                # but fails to open is not watched, or Oarlink would restart over and over.
                if not await asyncio.to_thread(stick_present):
                    log.info("Oarlink starts ANT+ when a stick is put in")
                    self.ant_lost(asyncio.get_running_loop(), wait_s=math.inf)
        if stick is not None:
            if s.outputs.ant:
                from .outputs.ant import AntOutput

                outputs.append(AntOutput(stick, device_number=s.outputs.ant_device_number or None))
            if s.heart_rate.ant_strap:
                from .sources.heartrate_ant import AntHeartRateStrap

                ant_strap = AntHeartRateStrap(
                    stick, on_heart_rate, device_number=s.heart_rate.ant_strap_number
                )
                ant_strap.on_battery = lambda pct, status: self.batteries.report(
                    f"ANT+ strap {ant_strap.found}" if ant_strap.found else "ANT+ strap", pct, status
                )  # with its number: a strap heard over Bluetooth too is then seen to be the same one
                ant_strap.start()
            if s.temperature.ant:
                from .sources.temperature_ant import AntTemperature

                def on_temperature(celsius: float, time: float) -> None:
                    if self.app is not None:
                        self.app.temperature(celsius, time)

                AntTemperature(
                    stick,
                    on_temperature,
                    device_number=s.temperature.sensor_number,
                    on_battery=lambda status: self.batteries.report("Temperature sensor", None, status),
                ).start()
            stick.start()

        if s.mqtt.enabled:
            mqtt = mqtt_output(args, s)
            mqtt.batteries = self.batteries.all
            outputs.append(mqtt)
        uploader = None
        pages_language = pages_language_of(s)
        reporter = ReporterSlot(lambda new: claude_reporter(args, new, lambda: pages_language.code))
        coach = None
        if s.coach.enabled:
            from .outputs.coach import CoachOutput

            intervals = None
            try:
                from .uploads import IntervalsIcu

                intervals = IntervalsIcu(_secrets_dir(args) / "intervals.json")
            except ImportError:  # no aiohttp (the web extra): no settings from intervals.icu
                pass
            coach = CoachOutput(
                s.coach.ftp_w,
                s.coach.sensitivity,
                w_prime_j=s.coach.w_prime_j,
                max_hr=s.coach.max_hr,
                weight_kg=s.coach.weight_kg,
                hr_zones=s.coach.hr_zones,
                sessions_dir=Path(s.sessions.directory) if s.sessions.save else None,
                workouts_dir=s.coach.workouts,
                seat_sensor=s.coach.seat_sensor,
                seat_pod=(
                    pod_radio.name if (pod_radio := plan.source("seat_pod")) else None,
                    hub_for("seat_pod"),
                    s.coach.seat_pod_address,
                    self.own_addresses,
                ),
                technique_level=s.coach.technique_level,
                pod_beside=s.coach.pod_beside,
                raw_data=s.sessions.raw_data,
                intervals=intervals,
                current_session=lambda: recorder.current() if recorder is not None else None,
                battery_notes=self.batteries.notes,
            )
            if coach.pod is not None:
                coach.pod.on_battery = lambda pct: self.batteries.report("Seat pod", pct)
            if pod_bridge is not None and copy_host is not None and hasattr(coach.seat, "use_copy"):
                coach.seat.use_copy(pod_bridge, Path(s.sessions.directory).parent / "seat-pod-gatt.json")
            outputs.append(coach)

        if s.sessions.save:
            from .recording import Recorder

            # A recording played back is no rowing: no Claude report (it costs), no uploads
            # (uploads.py skips such sessions too, also after a switch back to the rower)
            replay = (args.source or s.source.kind) == "replay"
            if not replay:
                from .uploads import Uploader

                # both always there, also with nothing to do yet: Settings can turn them on (live_settings.py)
                reporter.use(s)
                background.append(reporter.run)
                uploader = Uploader(
                    Path(s.sessions.directory),
                    destinations(args, s),
                    prepare=reporter.ensure,
                    language=lambda: pages_language.code,
                )
                background.append(uploader.run)
            report_tasks: set[asyncio.Task[Any]] = set()

            def on_saved(session_id: str) -> None:
                if uploader is not None and uploader.sends():
                    uploader.saved(session_id)  # the uploads write the report first
                elif reporter.current is not None:  # no uploads: the report for the session page
                    task = asyncio.get_running_loop().create_task(reporter.ensure(session_id))
                    report_tasks.add(task)
                    task.add_done_callback(report_tasks.discard)

            recorder = Recorder(
                Path(s.sessions.directory),
                source_name=lambda: source.name,
                on_saved=on_saved,
                uploads_status=uploader.status if uploader else None,
                coach_summary=coach.summary if coach is not None else None,
                coach_snapshot=coach.snapshot if coach is not None else None,
            )
            outputs.append(recorder)
            from .deleted import tidy_loop

            background.append(lambda: tidy_loop(Path(s.sessions.directory)))

        def use_pause(seconds: float) -> None:
            """How long a pause may last before the session is over: the same for whoever ends one."""
            if recorder is not None:
                recorder.end_after_s = seconds
            if coach is not None:
                coach.coach.new_session_s = seconds
            for output in outputs:
                if isinstance(state := getattr(output, "fe_state", None), FeState):
                    state.finished_after_s = seconds

        use_pause(s.sessions.pause_min * 60.0)

        keep_raw = recorder is not None and s.sessions.raw_data
        raw_capture.use(keep_raw)
        if recorder is not None and keep_raw:
            # the raw messages of the pulley and the pod beside each session (raw_capture.py)
            from .raw_capture import SUFFIXES, RawWriter

            raw_writers = [RawWriter(s.sessions.directory, log, suffix) for suffix, log in SUFFIXES.items()]
            raw_rec = recorder

            async def save_raw() -> None:
                while True:
                    for w in raw_writers:
                        await asyncio.to_thread(w.update, raw_rec.current())
                    await asyncio.sleep(1.0)

            background.append(save_raw)

        handle = None
        if s.handle.enabled and s.web.enabled and not args.no_web:
            from .handle import HandleSensor, HandleWriter, phyphox_loop

            handle = HandleSensor()
            handle.easy = coach.easy_now if coach is not None else None
            if coach is not None and coach.seat is not None:
                handle.seat = coach.seat_window
            if s.handle.phyphox != "off":
                setting = s.handle.phyphox
                background.append(lambda: phyphox_loop(handle, setting))
            if recorder is not None:
                recorder.phone_rhythm = handle.summary
            if recorder is not None and keep_raw:
                writer = HandleWriter(s.sessions.directory, handle)
                rec = recorder

                async def save_handle() -> None:
                    while True:
                        await asyncio.to_thread(writer.update, rec.current())
                        await asyncio.sleep(1.0)

                background.append(save_handle)

        if s.peloton.enabled:
            from .peloton import PelotonJobs
            from .uploads import IntervalsIcu

            calendar = IntervalsIcu(_secrets_dir(args) / "intervals.json") if s.peloton.calendar else None
            background.append(PelotonJobs(peloton_paths(args, s), calendar=calendar).run)

        from .pi_health import PiHealth

        health = PiHealth(Path(s.sessions.directory).parent)
        background.append(health.run)
        from .system_updates import SystemUpdates

        system_updates = SystemUpdates(state=Path(s.sessions.directory).parent)

        updater = None
        if s.web.enabled and not args.no_web:
            from . import system_files
            from .selfupdate import Updater

            old_files = system_files.outdated()
            if old_files:
                self.problems.append(system_files.PROBLEM)
            # the state dir, as batteries.json
            updater = Updater(Path(s.sessions.directory).parent, system_files=old_files)
            background.append(updater.run)

        if lay.unplaced and use_ble:
            background.append(
                lambda: self.watch_dongles(
                    adapters, lambda: session.idle_s(loop.time()) if session.has_rowed else float("inf")
                )
            )
        background.append(lambda: self.remember_devices(known, source, lambda: coach))
        self.app = App(source, outputs, session=session, status_path=args.status_file, background=background)

        web_server = None
        if s.web.enabled and not args.no_web:
            from .web import WebServer

            app = self.app
            control = None
            if recorder is not None:
                from .session_control import SessionControl

                control = SessionControl(recorder, coach.new_session if coach is not None else None)
            live = LiveSettings(
                coach,
                uploader,
                lambda new: destinations(args, new),
                reporter if uploader is not None else None,
                use_pause,
            )

            def page_status() -> dict[str, Any]:
                claude = reporter.current
                return {
                    **app.status_dict(),
                    "pi": health.status(),
                    "system_updates": system_updates.status(),
                    **({"claude": claude.status()} if claude is not None else {}),
                }

            web_server = WebServer(
                page_status,
                s,
                args.config,
                self.restart,
                coach=coach.page_state if coach is not None else None,
                sessions_dir=Path(s.sessions.directory) if s.sessions.save else None,
                session_control=control,
                handle=handle,
                claude=lambda: reporter.current,
                apply_live=live,
                settings_problem=self.settings_problem,
                batteries=self.batteries.all,
                updater=updater,
                switch_system_updates=system_updates.switch,
                peloton_index=peloton_paths(args, s).index if s.peloton.enabled else None,
                known=known,
                language_seen=pages_language.seen,
                send_again=uploader.again if uploader is not None else None,
                signals=lambda: {
                    "rower": _rssi(source),
                    "strap": _rssi(ble_strap),
                    "seat_pod": _rssi(coach.pod if coach is not None else None),
                },
                problems=lambda: [
                    *self.problems,
                    *([found] if (found := getattr(source, "problem", None)) else []),
                    *([weak] if (weak := getattr(getattr(coach, "pod", None), "problem", None)) else []),
                    *health.problems(),
                    *system_updates.problems(),
                    *(uploader.problems() if uploader is not None else []),
                    *(
                        [
                            "The ANT+ stick was removed or reset; Oarlink restarts as soon as it is back."
                            if stick.lost
                            else f"The ANT+ stick stopped ({stick.error}); ANT+ is off till Oarlink restarts."
                        ]
                        if stick is not None and stick.error is not None
                        else []
                    ),
                ],
            )
            try:
                await web_server.start(
                    s.web.port,
                    https_port=s.handle.https_port,
                    tls_dir=Path(s.sessions.directory).parent / "tls",
                )
            except OSError as exc:
                log.warning("No web page on port %d: %s", s.web.port, exc)
                web_server = None

        if use_ble:
            if not plan.shared:
                from .sources.stale_links import release

                await release(known.addresses())  # links a killed Oarlink left behind
            self.take_radios(plan.peripherals)
        try:
            await self.app.run()
        except asyncio.CancelledError:
            log.info("Restarting" if self.restart_requested else "Stopping")
        finally:
            if web_server is not None:
                await web_server.stop()
            if stick is not None:
                await asyncio.to_thread(stick.stop)
            if use_ble:
                for adapter in plan.peripherals:
                    radio.give_back(adapter)


async def run(args: argparse.Namespace) -> int:
    s, problem = settings_mod.load_or_recover(args.config)
    runtime = Runtime(args, s, settings_problem=problem)
    loop = asyncio.get_running_loop()
    main_task = asyncio.current_task()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, lambda: main_task.cancel() if main_task else None)
    try:
        with contextlib.suppress(asyncio.CancelledError):
            await runtime.run()
    except BaseException:
        log.exception("Oarlink stopped with an error")  # here, so that it is in the lines kept
        raise
    finally:
        if s.sessions.save:
            diagnosis.KEPT.save(Path(s.sessions.directory).parent)
    return RESTART_EXIT_CODE if runtime.restart_requested else 0


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if (code := tools(args)) is not None:
        sys.exit(code)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format=diagnosis.FORMAT,
    )
    logging.getLogger().addHandler(diagnosis.KEPT)
    logging.getLogger("bleak").setLevel(logging.INFO)
    logging.getLogger("bumble").setLevel(logging.WARNING)
    logging.getLogger("openant").setLevel(logging.WARNING)
    # the Anthropic SDK logs every request in full at DEBUG (the session's data, Claude's prompt)
    for name in ("anthropic", "httpx", "httpx2", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    faulthandler.enable()  # the watchdog's SIGABRT, or a crash in a library, prints every stack
    log.info("Oarlink %s starting", __version__)
    code = 0
    try:
        code = asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except BaseException:
        # 13 Dec 2026: a crash left the process up (a worker thread stuck in a blocking call), so
        # systemd never restarted it. Exit for sure, so the service comes back.
        code = 1
    logging.shutdown()
    sys.stdout.flush()
    os._exit(code)


if __name__ == "__main__":
    main()

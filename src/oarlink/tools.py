# SPDX-License-Identifier: GPL-3.0-only
"""The one-off commands of python -m oarlink: choosing a PIN, setting up the services, writing or sending
one saved session (__main__.py lists them)."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from pathlib import Path
from typing import Any

from . import settings as settings_mod
from .people import GUEST, People
from .services import destinations, pages_language_of, peloton_paths, settings_dir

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


def setup_mqtt(args: argparse.Namespace) -> int:
    from .uploads import save_secret

    password = getpass.getpass("MQTT password (empty: none): ")
    path = settings_dir(args) / "mqtt.json"
    save_secret(path, {"password": password})
    print(f"Saved in {path} (readable by the service only)")
    return 0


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

    intervals = IntervalsIcu(settings_dir(args) / "intervals.json")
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
    path = settings_dir(args) / KEY_FILE
    save_secret(path, {"api_key": key})
    print(f"Saved in {path} (readable by the service only).")
    if not s.claude.enabled:
        print("Turn the reports on with enabled = true under [claude] in the settings.")
    return 0


def _people(args: argparse.Namespace, s: settings_mod.Settings) -> People:
    return People(Path(s.sessions.directory), settings_dir(args), s.people.current)


def _links_of_who_rows(args: argparse.Namespace) -> Path:
    """The folder for a link to intervals.icu or Strava: of who rows now, as on the web page; said when
    there is a choice."""
    people = _people(args, settings_mod.load(args.config))
    if people.several():
        who = "the guest" if people.current == GUEST else people.name(people.current)
        print(f"This is for {who}, who rows now. For someone else: choose them on Live first.\n")
    folder = people.secrets()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def _said_if_off(args: argparse.Namespace, service: str) -> None:
    if not getattr(settings_mod.load(args.config).uploads, service):
        print("Sending is still switched off: turn it on in Settings, Sessions and services.")


async def _setup_intervals(args: argparse.Namespace) -> int:
    import time

    import aiohttp

    from .uploads import IntervalsIcu, save_secret

    folder = _links_of_who_rows(args)
    print("intervals.icu: Settings, Developer settings, API key.")
    key = getpass.getpass("API key: ").strip()
    if not key:
        return 1
    path = folder / "intervals.json"
    secret = {"api_key": key, "since": time.time()}
    trial = path.with_name("intervals-new.json")  # a key that works stays until the new one does too
    save_secret(trial, secret)
    try:
        async with aiohttp.ClientSession() as http:
            name = await IntervalsIcu(trial).athlete_name(http)
    except Exception as exc:
        print(f"intervals.icu did not accept the key ({exc}); nothing saved.", file=sys.stderr)
        return 1
    finally:
        trial.unlink(missing_ok=True)
    save_secret(path, secret)
    print(f"Saved in {path}. Sessions rowed from now on go to intervals.icu as {name}.")
    _said_if_off(args, "intervals")
    return 0


async def _setup_strava(args: argparse.Namespace) -> int:
    import time

    import aiohttp

    from . import uploads

    folder = _links_of_who_rows(args)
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
        path = folder / "strava.json"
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
        try:
            who = f" as {await uploads.Strava(path).athlete_name(http)}"
        except Exception:  # saved all the same: only the name is missing
            who = ""
    print(f"Saved in {path}. Sessions rowed from now on go to Strava{who}.")
    _said_if_off(args, "strava")
    print(
        "Switch off other uploads of the same sessions (the SmartRow app's own Strava link),"
        " or they arrive twice."
    )
    return 0


def _whose(people: People, session_id: str) -> str | None:
    """Who rowed that session, looked for with who rows now first; None, and said, when nobody did."""
    from . import recording

    if recording.ID_PATTERN.fullmatch(session_id):
        for person in dict.fromkeys([people.current, *people.ids()]):
            if recording.session_path(people.folder(person), session_id).is_file():
                return person
    where = "of anybody here" if people.several() else f"in {people.folder()}"
    print(f"There is no session {session_id} {where}.", file=sys.stderr)
    return None


async def _upload(args: argparse.Namespace, s: settings_mod.Settings, folder: Path, links: Path) -> int:
    import aiohttp

    from .uploads import Uploader

    code = pages_language_of(s).code
    uploader = Uploader(folder, destinations(args, s, links), language=lambda: code)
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


def run(args: argparse.Namespace) -> int | None:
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
    people = _people(args, s)
    session_id = args.upload or (args.fit or args.tcx)[0]
    if (person := _whose(people, session_id)) is None:
        return 1
    if args.fit or args.tcx:
        from . import fit, recording, tcxfile

        out = (args.fit or args.tcx)[1]
        record = recording.read(people.folder(person), session_id)
        Path(out).write_bytes(fit.build(record) if args.fit else tcxfile.build(record))
        print(f"Wrote {out}")
        return 0
    # to their own accounts, and only where they have it switched on
    mine = people.settings_of(person, s)
    return asyncio.run(_upload(args, mine, people.folder(person), people.secrets(person)))

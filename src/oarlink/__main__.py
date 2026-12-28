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
import faulthandler
import logging
import os
import signal
import sys
from pathlib import Path

from . import __version__, diagnosis, status, tools
from . import settings as settings_mod
from .runtime import Runtime

log = logging.getLogger("oarlink")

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
    if (code := tools.run(args)) is not None:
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

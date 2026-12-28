# SPDX-License-Identifier: GPL-3.0-only
"""What isn't there yet when the Pi has just been switched on (28 Dec 2026): Oarlink starts without
waiting for the network.

The network: what needs it at the start waits a little for it, instead of failing and trying again much later.
The Bluetooth radios: a dongle may still be loading its firmware. The radios are
chosen once, at the start: one that comes later would be left out. So right after the Pi has started, those
of the last run are waited for; it notes which they were.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path

from . import radio, recording

log = logging.getLogger(__name__)

FILE = "radios.json"
JUST_STARTED_S = 120.0  # the Pi has been on for less than this: radios and the network may still come
WAIT_S = 20.0
NETWORK_S = 60.0
STEADY_S = 4.0  # nothing known of a last run: until no radio was added for this long (there may be none)


def up_s(path: Path = Path("/proc/uptime")) -> float:
    """How long the Pi has been on; for ever where that can't be told (a computer to develop on)."""
    try:
        return float(path.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return float("inf")


async def network(wait_s: float = NETWORK_S, look_s: float = 1.0) -> None:
    """Right after the Pi has started: returns once it has an address, or after `wait_s`. Else at once."""
    from .handle import own_ip

    if up_s() >= JUST_STARTED_S:
        return
    loop = asyncio.get_running_loop()
    begin = loop.time()
    while own_ip() is None and loop.time() - begin < wait_s:
        await asyncio.sleep(look_s)


def _last(path: Path) -> set[str]:
    try:
        return {str(m) for m in json.loads(path.read_text(encoding="utf-8"))["radios"]}
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def _macs() -> set[str]:
    return {a.mac for a in radio.list_adapters() if a.mac}


async def radios(
    state: Path, up: Callable[[], float] | None = None, wait_s: float = WAIT_S, look_s: float = 0.5
) -> set[str]:
    """Waits for the radios when that is needed, and notes which there are. Returns the ones that did not
    come: worth a restart when they still do."""
    path, missing = state / FILE, set[str]()
    known = _last(path)
    if (up or up_s)() < JUST_STARTED_S:
        loop = asyncio.get_running_loop()
        begin = steady = loop.time()
        here = _macs()
        while loop.time() - begin < wait_s:
            if known and known <= here:
                break
            if not known and loop.time() - steady >= STEADY_S:
                break
            await asyncio.sleep(look_s)
            now = _macs()
            if now != here:
                here, steady = now, loop.time()
        missing = known - here
        log.info(
            "The Pi has just started: waited %.1f s for the Bluetooth radios%s",
            loop.time() - begin,
            f"; still missing: {', '.join(sorted(missing))}" if missing else "",
        )
    now = _macs()
    if now and now != known:
        try:
            await asyncio.to_thread(recording.write_json, path, {"radios": sorted(now)})
        except OSError as exc:  # the next start waits until no more come
            log.warning("Could not note the Bluetooth radios: %s", exc)
    return missing

# SPDX-License-Identifier: GPL-3.0-only
"""Restarts an Oarlink that hangs, or that has grown far too large.

systemd's watchdog: Oarlink says every so often that it is well, and systemd kills and restarts it
when that stays out for HANGS_S. Oarlink switches it on itself, with its first message; the unit only
lets it (deploy/oarlink.service, NotifyAccess). Restart=always alone only helps when
the process ends. On 21 Dec 2026 a call that never came back held Oarlink at its start for good,
with the event loop itself still running; so "well" here means that the app's own once-a-second
tick has run lately, not only that this task gets its turn.

Memory: about 85 MB on a Pi 3B. Raspberry Pi OS has the kernel's memory control for services
switched off (MemoryMax does nothing), so Oarlink looks at itself, and restarts while nobody rows.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

EVERY_S = 15.0
HANGS_S = 60
START_WITHIN_S = 300.0  # no tick yet: still starting (radios to take, the web page to set up)
TICK_WITHIN_S = 30.0
MEMORY_MB = 450.0
STATM = Path("/proc/self/statm")


def memory_mb() -> float | None:
    """What this process has in memory now; None where the system doesn't say it this way."""
    try:
        return int(STATM.read_text().split()[1]) * 4096 / 1e6
    except (OSError, ValueError, IndexError):
        return None


def notify(message: str) -> bool:
    """Tell systemd (sd_notify): a datagram to the socket it named. False without systemd."""
    address = os.environ.get("NOTIFY_SOCKET", "")
    family = getattr(socket, "AF_UNIX", None)
    if not address or family is None:
        return False
    if address.startswith("@"):  # an abstract socket
        address = "\0" + address[1:]
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.setblocking(False)
            s.connect(address)
            s.send(message.encode())
    except OSError as exc:
        log.warning("Could not tell systemd that Oarlink is well: %s", exc)
        return False
    return True


class Watchdog:
    def __init__(
        self,
        last_tick: Callable[[], float | None],  # on `clock`; None: the app doesn't run yet
        idle: Callable[[], bool],  # nobody rows
        restart: Callable[[], None],
        clock: Callable[[], float] = time.monotonic,
        tell: Callable[[str], bool] = notify,
        memory: Callable[[], float | None] = memory_mb,
    ) -> None:
        self.last_tick = last_tick
        self.idle = idle
        self.restart = restart
        self.clock = clock
        self.tell = tell
        self.memory = memory
        self._began = clock()
        self._on = False
        self._unwell = False
        self._large = False

    def well(self) -> bool:
        tick, now = self.last_tick(), self.clock()
        if tick is None:
            return now - self._began < START_WITHIN_S
        return now - tick < TICK_WITHIN_S

    def check(self) -> None:
        if self.well():
            self._unwell = False
            self.tell("WATCHDOG=1" if self._on else f"WATCHDOG_USEC={HANGS_S * 1_000_000}\nWATCHDOG=1")
            self._on = True
        elif not self._unwell:
            self._unwell = True
            log.error("Oarlink hangs: the app has not run for a while; systemd restarts it within a minute")
        mb = self.memory()
        if mb is None or mb < MEMORY_MB:
            return
        if not self._large:
            self._large = True
            log.warning("Oarlink uses %.0f MB of memory (normally about 85); restarting when nobody rows", mb)
        if self.idle():
            self.restart()

    async def run(self) -> None:
        while True:
            self.check()
            await asyncio.sleep(EVERY_S)

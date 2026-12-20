# SPDX-License-Identifier: GPL-3.0-only
"""A Concept2 PM3, PM4 or PM5 on a USB cable, read through Linux's hidraw.

The PM is a HID device (USB vendor 0x17A4). PyRow and Py3Row (BSD-2-Clause) take it from the
kernel's HID driver with pyusb; this reads and writes its HID reports through /dev/hidrawN
instead, which needs no extra package and leaves the kernel's driver in place (a udev rule gives
the plugdev group access). The frames are in protocols/pm_csafe.py.

Polled every 100 ms (the PM wants 50 ms between frames) in its own thread; after each drive the
stroke's numbers are asked for too. The PM is looked for again when it is unplugged or switched off.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import select
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ..metrics import Capabilities
from ..protocols import pm_csafe
from ..threads import post
from . import Emit, Message

log = logging.getLogger(__name__)

SYS_HIDRAW = Path("/sys/class/hidraw")
POLL_INTERVAL_S = 0.1
READ_TIMEOUT_S = 1.0
SEARCH_INTERVAL_S = 5.0
MISSES_BEFORE_LOST = 5  # answers missed in a row before the PM counts as gone


def find_pm(root: Path = SYS_HIDRAW) -> str | None:
    """The /dev/hidrawN of a Concept2 PM, by the USB vendor in its HID id."""
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return None
    for entry in entries:
        try:
            uevent = (entry / "device" / "uevent").read_text(encoding="ascii", errors="replace")
        except OSError:
            continue
        for line in uevent.splitlines():
            if line.startswith("HID_ID="):
                parts = line[7:].split(":")
                if len(parts) == 3 and int(parts[1], 16) == pm_csafe.C2_VENDOR_ID:
                    return f"/dev/{entry.name}"
    return None


class PmUsbSource:
    def __init__(
        self,
        find: Callable[[], str | None] = find_pm,
        opener: Callable[[str], int] = lambda path: os.open(path, os.O_RDWR),
    ) -> None:
        self.name = "Concept2 PM (USB)"
        self.decoder = pm_csafe.PmCsafeDecoder()
        self._find = find
        self._open = opener
        self.path: str | None = None
        self._connected = False
        self._stop = threading.Event()

    @property
    def capabilities(self) -> Capabilities:
        return pm_csafe.CAPABILITIES

    @property
    def connected(self) -> bool:
        return self._connected

    async def run(self, emit: Emit) -> None:
        loop = asyncio.get_running_loop()

        def deliver(messages: list[Message]) -> None:
            for msg in messages:
                emit(msg)

        self._stop.clear()
        thread = threading.Thread(
            target=self._io_thread,
            args=(lambda m: post(loop, deliver, m), loop.time),
            name="pm-usb",
            daemon=True,
        )
        thread.start()
        try:
            while thread.is_alive():
                await asyncio.sleep(0.5)
        finally:
            self._stop.set()
            await asyncio.to_thread(thread.join, 3)

    def _io_thread(self, send: Callable[[list[Message]], object], clock: Callable[[], float]) -> None:
        while not self._stop.is_set():
            path = self._find()
            if path is None:
                self._stop.wait(SEARCH_INTERVAL_S)
                continue
            try:
                fd = self._open(path)
            except OSError as exc:
                log.warning("Concept2 PM at %s: cannot open it (%s); is the udev rule installed?", path, exc)
                self._stop.wait(SEARCH_INTERVAL_S)
                continue
            self.path = path
            try:
                self._identify(fd)
                self._connected = True
                log.info("Concept2 PM connected at %s", path)
                self._serve(fd, send, clock)
            except OSError as exc:
                log.warning("Concept2 PM: connection lost (%s)", exc)
            finally:
                self._connected = False
                with contextlib.suppress(OSError):
                    os.close(fd)
            self._stop.wait(SEARCH_INTERVAL_S)

    def _ask(self, fd: int, commands: tuple[pm_csafe.Command, ...]) -> pm_csafe.Response | None:
        os.write(fd, pm_csafe.request(commands))
        ready, _, _ = select.select([fd], [], [], READ_TIMEOUT_S)
        if not ready:
            return None
        try:
            return pm_csafe.parse_report(os.read(fd, 256))
        except pm_csafe.CsafeReadError as exc:
            log.debug("Concept2 PM: unreadable answer (%s)", exc)
            return None

    def _identify(self, fd: int) -> None:
        r = self._ask(fd, pm_csafe.IDENTIFY)
        if r is None:
            return
        version = r.values.get(pm_csafe.GETVERSION, b"")
        serial = r.values.get(pm_csafe.GETSERIAL, b"").decode("ascii", "replace").strip("\x00 ")
        if len(version) >= 7:
            model = {3: "PM3", 4: "PM4", 5: "PM5"}.get(version[2], f"model {version[2]}")
            firmware = int.from_bytes(version[5:7], "little")
            log.info("Concept2 %s, serial %s, firmware %d", model, serial or "?", firmware)
            self.name = f"Concept2 {model} (USB)"

    def _serve(self, fd: int, send: Callable[[list[Message]], object], clock: Callable[[], float]) -> None:
        missed = 0
        while not self._stop.is_set():
            started = time.monotonic()
            commands: tuple[pm_csafe.Command, ...] = pm_csafe.POLL
            if self.decoder.want_stats:
                commands = commands + pm_csafe.AFTER_DRIVE
                self.decoder.want_stats = False
            response = self._ask(fd, commands)
            if response is None:
                missed += 1
                if missed >= MISSES_BEFORE_LOST:
                    raise OSError("no answer")
            else:
                missed = 0
                messages = self.decoder.feed(response, clock())
                if messages:
                    send(messages)
            self._stop.wait(max(0.0, POLL_INTERVAL_S - (time.monotonic() - started)))

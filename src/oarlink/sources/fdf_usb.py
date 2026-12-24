# SPDX-License-Identifier: GPL-3.0-only
"""A First Degree Fitness water rower (or a Life Fitness Row GX) by its monitor's USB cable.

The cable ends in an FTDI USB-to-serial chip that says nothing about the monitor, and that is there
also while the monitor is off (the USB port feeds it, the monitor runs on batteries). So this source is
chosen in Settings, never found automatically, and it asks: every ASK_S it sends "C" to each such port
until one answers. After that the monitor sends a line per stroke by itself. When it has been quiet for
QUIET_S, "C" asks again whether it is still there.

A thread of its own reads the port, as for the S4. A port the seat's lidar has is left alone, and the
lidar leaves this one alone (serial_ports.py).

Not tried on a monitor yet.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from .. import serial_ports
from ..metrics import Capabilities
from ..protocols import fdf
from ..threads import post
from . import Emit

log = logging.getLogger(__name__)

FTDI_VID = 0x0403
OWNER = "rower"
ASK_S = 5.0  # between two rounds of asking
ANSWER_S = 1.5  # a monitor answers within 0.3 s
QUIET_S = 30.0
READ_TIMEOUT_S = 0.2


class SerialPort(Protocol):
    def read(self, size: int = 1) -> bytes: ...

    def write(self, data: bytes) -> int | None: ...

    def close(self) -> None: ...


def find_ports(ports: list[Any] | None = None) -> list[str]:
    """The ports of FTDI's USB-to-serial chips."""
    if ports is None:
        from serial.tools import list_ports

        ports = list(list_ports.comports())
    return sorted(str(p.device) for p in ports if getattr(p, "vid", None) == FTDI_VID)


def open_serial(path: str) -> SerialPort:
    import serial

    port: SerialPort = serial.Serial(path, baudrate=fdf.BAUD_RATE, timeout=READ_TIMEOUT_S)
    return port


class FdfSource:
    def __init__(
        self,
        find: Callable[[], list[str]] = find_ports,
        opener: Callable[[str], SerialPort] = open_serial,
        ask_s: float = ASK_S,
        answer_s: float = ANSWER_S,
        quiet_s: float = QUIET_S,
    ) -> None:
        self.name = "First Degree Fitness"
        self.decoder = fdf.FdfDecoder()
        self._find = find
        self._open = opener
        self.ask_s = ask_s
        self.answer_s = answer_s
        self.quiet_s = quiet_s
        self._connected = False
        self._told: set[str] = set()  # what the log already says, so asking on doesn't fill it
        self._stop = threading.Event()

    @property
    def capabilities(self) -> Capabilities:
        return fdf.CAPABILITIES

    @property
    def connected(self) -> bool:
        return self._connected

    async def run(self, emit: Emit) -> None:
        loop = asyncio.get_running_loop()

        def deliver(line: bytes) -> None:
            for msg in self.decoder.feed(line, loop.time()):
                emit(msg)

        def on_line(line: bytes) -> None:  # called in the I/O thread
            log.debug("Monitor: %s", line.decode("ascii", "replace"))
            post(loop, deliver, line)

        self._stop.clear()
        thread = threading.Thread(target=self._io_thread, args=(on_line,), name="fdf-io", daemon=True)
        thread.start()
        try:
            while thread.is_alive():
                await asyncio.sleep(0.5)
        finally:
            self._stop.set()
            await asyncio.to_thread(thread.join, 3)

    # ------------------------------------------------------------------ I/O thread

    def _io_thread(self, on_line: Callable[[bytes], None]) -> None:
        while not self._stop.is_set():
            ports: list[str] = []
            try:
                ports = self._find()
            except Exception as exc:
                self._tell(f"Could not look for the monitor's USB cable: {exc}")
            if not ports:
                self._tell("No USB cable of a First Degree Fitness monitor found yet; still looking")
            for path in ports:
                if self._stop.is_set():
                    return
                if not serial_ports.claim(path, OWNER):
                    continue
                try:
                    self._talk(path, on_line)
                finally:
                    serial_ports.release(path, OWNER)
            self._stop.wait(self.ask_s)

    def _tell(self, text: str) -> None:
        if text not in self._told:
            self._told.add(text)
            log.info("%s", text)

    def _talk(self, path: str, on_line: Callable[[bytes], None]) -> None:
        """Ask this port for a monitor, and stay with it for as long as it answers."""
        try:
            port = self._open(path)
        except Exception as exc:  # unplugged between listing and opening, or in use
            self._tell(f"Could not open {path}: {exc}")
            return
        try:
            self._serve(port, path, on_line)
        except Exception as exc:  # unplugged: serial errors
            log.warning("Monitor on %s lost: %s", path, exc)
        finally:
            self._connected = False
            with contextlib.suppress(Exception):
                port.close()

    def _serve(self, port: SerialPort, path: str, on_line: Callable[[bytes], None]) -> None:
        buffer = fdf.LineBuffer()
        port.write(fdf.CONNECT)
        asked: float | None = time.monotonic()  # waiting for the answer since; None: not waiting
        heard = time.monotonic()
        while not self._stop.is_set():
            data = port.read(max(1, getattr(port, "in_waiting", 0) or 0))
            now = time.monotonic()
            for line in buffer.feed(data):
                if line.startswith(b"W"):
                    port.write(fdf.STILL_HERE)
                elif not self._connected:
                    if not fdf.is_monitor(line):
                        continue
                    self._connected = True
                    self._told.clear()
                    log.info("First Degree Fitness monitor on %s: %s", path, line.decode("ascii", "replace"))
                heard, asked = now, None
                on_line(line)
            if asked is not None and now - asked > self.answer_s:
                if self._connected:
                    log.info("The monitor on %s no longer answers; asking again until it does", path)
                else:
                    self._tell(f"No answer from a monitor on {path} (off, or something else); asking again")
                return
            if asked is None and now - heard > self.quiet_s:
                port.write(fdf.CONNECT)
                asked = now

# SPDX-License-Identifier: GPL-3.0-only
"""WaterRower S4 (or S5) monitor over USB (a CDC serial port), with pyserial in its own thread.

Written new from the S4/S5 USB protocol (issue 1.04): the port is chosen only by its USB
identity (Microchip vendor ID and/or the "WR-S4" or "WR-S5" product string) and confirmed with the
"_WR_" answer to "USB"; no other serial port is ever opened. The thread reads every line
(the spec asks to service the port often, or it stalls) and sends at most one packet per
25 ms: memory reads in a round, as the spec recommends. Lines go to the event loop with
call_soon_threadsafe.

The S4 only appears on USB while its display is on, so the source keeps looking.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from ..metrics import Capabilities
from ..protocols import s4
from ..threads import post
from . import Emit

log = logging.getLogger(__name__)

MICROCHIP_VID = 0x04D8
# The S4's own USB id. Also a common id of Microchip's CDC example firmware, so a port found by it
# alone is confirmed by the "_WR_" answer, and left alone until unplugged if it doesn't give one.
# After PiRowFlo 13bd994 (GPL-3.0, Dec 2026): some S4s show no "WR" product text.
S4_USB_ID = (MICROCHIP_VID, 0x000A)
SEARCH_INTERVAL_S = 5.0
HANDSHAKE_TIMEOUT_S = 2.0
READ_TIMEOUT_S = 0.01  # the spec found 10 ms servicing "to great success"


class SerialPort(Protocol):
    def readline(self) -> bytes: ...

    def write(self, data: bytes) -> int | None: ...

    def close(self) -> None: ...


def find_port(ports: list[Any] | None = None, skip: set[str] | frozenset[str] = frozenset()) -> str | None:
    """The S4's device path, by USB identity only: its product text, or its USB id (skip: ports that
    did not answer as an S4)."""
    if ports is None:
        from serial.tools import list_ports

        ports = list(list_ports.comports())
    by_id = None
    for p in ports:
        if str(p.device) in skip:
            continue
        product = f"{getattr(p, 'product', '') or ''} {getattr(p, 'description', '') or ''}"
        named = any(marker in product for marker in s4.PRODUCT_MARKERS)
        if named or (getattr(p, "vid", None) == MICROCHIP_VID and "WR" in product):
            return str(p.device)
        if by_id is None and (getattr(p, "vid", None), getattr(p, "pid", None)) == S4_USB_ID:
            by_id = str(p.device)
    return by_id


def present_ports() -> set[str]:
    from serial.tools import list_ports

    return {str(p.device) for p in list_ports.comports()}


def open_serial(path: str) -> SerialPort:
    import serial

    port: SerialPort = serial.Serial(path, baudrate=s4.BAUD_RATE, timeout=READ_TIMEOUT_S)
    return port


class S4Source:
    def __init__(
        self,
        find: Callable[[], str | None] = find_port,
        opener: Callable[[str], SerialPort] = open_serial,
        search_interval_s: float = SEARCH_INTERVAL_S,
        capture: Path | None = None,
    ) -> None:
        self.name = "WaterRower S4"
        self.decoder = s4.S4Decoder()
        self._find = find
        self._open = opener
        self.search_interval_s = search_interval_s
        self.capture = capture  # write every line, with its time, for replay tests
        self.port_path: str | None = None
        self.not_s4: set[str] = set()  # ports that gave no "_WR_" answer: left alone until unplugged
        self._connected = False
        self._stop = threading.Event()

    @property
    def capabilities(self) -> Capabilities:
        return s4.CAPABILITIES

    @property
    def connected(self) -> bool:
        return self._connected

    async def run(self, emit: Emit) -> None:
        loop = asyncio.get_running_loop()

        def deliver(line: bytes) -> None:
            known = self.decoder.model
            for msg in self.decoder.feed(line, loop.time()):
                emit(msg)
            if self.decoder.model != known and self.decoder.model is not None:
                self._identified(self.decoder.model)

        capture = self.capture.open("a", encoding="ascii") if self.capture else None
        start = time.monotonic()

        def on_line(line: bytes) -> None:  # called in the I/O thread
            if capture is not None:
                capture.write(f"{time.monotonic() - start:.3f} {line.decode('ascii', 'replace').strip()}\n")
                capture.flush()
            post(loop, deliver, line)

        self._stop.clear()
        thread = threading.Thread(target=self._io_thread, args=(on_line,), name="s4-io", daemon=True)
        thread.start()
        try:
            while thread.is_alive():
                await asyncio.sleep(0.5)
        finally:
            self._stop.set()
            await asyncio.to_thread(thread.join, 3)
            if capture is not None:
                capture.close()

    def _identified(self, info: s4.ModelInfo) -> None:
        """The monitor's own answer to what it is: the name on the pages, and the log."""
        self.name = f"WaterRower S{info.model}"
        log.info("%s, firmware %d.%02d", self.name, info.version_major, info.version_minor)
        if info.model != 4:
            log.warning("%s: read as an S4, not tried yet; please report how it goes", self.name)

    # ------------------------------------------------------------------ I/O thread

    def _io_thread(self, on_line: Callable[[bytes], None]) -> None:
        while not self._stop.is_set():
            if self.not_s4:
                with contextlib.suppress(Exception):  # (no pyserial in a test)
                    self.not_s4 &= present_ports()  # unplugged: look at it again if it comes back
            path = self._find_new()
            if path is None:
                self._stop.wait(self.search_interval_s)
                continue
            try:
                port = self._open(path)
            except Exception as exc:  # the S4 may vanish between listing and opening
                log.warning("Could not open the S4 at %s: %s", path, exc)
                self._stop.wait(self.search_interval_s)
                continue
            try:
                if self._handshake(port, on_line):
                    self.port_path = path
                    self._connected = True
                    log.info("WaterRower S4 connected at %s", path)
                    self._serve(port, on_line)
                else:
                    log.warning(
                        "No _WR_ answer from %s; not an S4 after all: left alone until unplugged", path
                    )
                    self.not_s4.add(path)
            except Exception as exc:  # unplugged or switched off: serial errors
                log.warning("S4 connection lost: %s", exc)
            finally:
                if self._connected and self._stop.is_set():
                    with contextlib.suppress(Exception):
                        port.write(s4.EXIT)  # stop the automatic packets
                self._connected = False
                with contextlib.suppress(Exception):
                    port.close()
            self._stop.wait(self.search_interval_s)

    def _find_new(self) -> str | None:
        """The S4's port, not one that already failed to answer as one."""
        if self._find is find_port:
            return find_port(skip=self.not_s4)  # (so an S4 beside such a port is still found)
        path = self._find()
        return None if path in self.not_s4 else path

    def _handshake(self, port: SerialPort, on_line: Callable[[bytes], None]) -> bool:
        port.write(s4.START)
        deadline = time.monotonic() + HANDSHAKE_TIMEOUT_S
        while time.monotonic() < deadline and not self._stop.is_set():
            line = port.readline()
            if not line:
                continue
            on_line(line)
            if isinstance(s4.parse(line), s4.HardwareType):
                time.sleep(s4.MIN_SEND_INTERVAL_S)
                port.write(s4.MODEL_REQUEST)
                return True
        return False

    def _serve(self, port: SerialPort, on_line: Callable[[bytes], None]) -> None:
        pending: deque[bytes] = deque()
        last_send = time.monotonic()
        while not self._stop.is_set():
            line = port.readline()
            if line:
                on_line(line)
            now = time.monotonic()
            if now - last_send >= s4.MIN_SEND_INTERVAL_S:
                if not pending:
                    pending.extend(s4.poll_commands())
                port.write(pending.popleft())
                last_send = now

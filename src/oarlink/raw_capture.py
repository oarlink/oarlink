# SPDX-License-Identifier: GPL-3.0-only
"""The raw messages of a source, kept beside each session for analysis afterwards; only with
sessions.raw_data on (off by default: it is for developing and testing Oarlink).

21 Dec 2026 (David: keep all raw data, together with the pod's and the SmartRow's): every
notification the SmartRow pulley sends is kept as it came, with its arrival time, in
<id>.smartrow.csv. Its time column is seconds from the session's first stroke, the same as in
<id>.seat.csv, <id>.pod.csv and <id>.handle.csv, so all of a session's files line up.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from .seat import SeatWriter

BUFFER = 200_000  # messages kept in memory (the pulley sends about 10 a second)
KEEP = 30  # newest files kept per kind


class RawLog:
    """Messages as they came: (seq, monotonic arrival time, hex)."""

    on = True  # off: nothing is kept in memory either (use())

    def __init__(self) -> None:
        self.rows: deque[tuple[int, float, str]] = deque(maxlen=BUFFER)
        self.seq = 0
        self._lock = threading.Lock()

    def add(self, data: bytes, t: float | None = None) -> None:
        if not self.on:
            return
        with self._lock:
            self.seq += 1
            self.rows.append((self.seq, time.monotonic() if t is None else t, data.hex()))

    def since(self, seq: int, mono_from: float = float("-inf")) -> list[tuple[int, float, str]]:
        out = []
        with self._lock:
            for r in reversed(self.rows):
                if r[0] <= seq or r[1] < mono_from:
                    break
                out.append(r)
        out.reverse()
        return out


class WriteLog(RawLog):
    """What apps write to the pulley through its copy: (seq, arrival time, "handle,hex")."""

    def add_write(self, handle: int, data: bytes, t: float | None = None) -> None:
        if not self.on:
            return
        with self._lock:
            self.seq += 1
            self.rows.append((self.seq, time.monotonic() if t is None else t, f"{handle},{data.hex()}"))


SMARTROW = RawLog()  # the SmartRow source writes here, whichever way it was started (auto or set)
POD = RawLog()  # every notification of the seat pod, all three axes, before any is left out
WITMOTION = RawLog()  # a WitMotion motion sensor, on the handle or the body (sources/witmotion_ble.py)
# Open point 8 (21 Dec 2026): apps on the pulley's copy (Rower.IQ, the SmartRow app) write to the real
# pulley. Each write is kept, on the same clock as <id>.smartrow.csv, to see whether gaps follow them.
PULLEY_WRITES = WriteLog()
SUFFIXES = {
    ".smartrow.csv": SMARTROW,
    ".podraw.csv": POD,
    ".witmotion.csv": WITMOTION,
    ".pulleywrites.csv": PULLEY_WRITES,
}
HEADERS = {".pulleywrites.csv": "t,handle,hex\n"}


def use(on: bool) -> None:
    """Keep the raw messages, or not (the setting sessions.raw_data)."""
    for log in SUFFIXES.values():
        log.on = on


class RawWriter(SeatWriter):
    """Saves a RawLog's messages of the session being recorded to <id><suffix>."""

    HEADER = "t,hex\n"
    KEEP = KEEP

    def __init__(self, directory: str, log: RawLog, suffix: str) -> None:
        super().__init__(directory, log)
        self.SUFFIX = suffix
        self.HEADER = HEADERS.get(suffix, RawWriter.HEADER)

    @staticmethod
    def line(t: float, row: tuple[Any, ...]) -> str:
        return f"{t:.3f},{row[2]}\n"

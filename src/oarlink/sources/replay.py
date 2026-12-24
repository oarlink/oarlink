# SPDX-License-Identifier: GPL-3.0-only
"""Fake rower: plays back a recorded session as if a rower were sending it.

Used by the tests, and to try outputs and apps without rowing (`--source replay-smartrow`).

Capture formats:
- SmartRow: a SmartRowBridge sniff log ("  4.136  0x000C 1236  len=17  78 40 ... |...|");
- FTMS: Rower Data lines ("19:59:19 DATA flags=0x0f2c 2c0f...");
- S4: lines as `--s4-capture` writes them ("12.345 IDD055012C");
- flywheel: an Open Rowing Monitor recording, one time between impulses per line ("0.0123"),
  through the flywheel physics with the given rower settings;
- waterrower_a1: the same kind of file, with the pulses of a WaterRower A1's paddle;
- fdf: lines as fdf-console-recorder writes them ("1670790034841 A8000050000810519011106066304").
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from ..metrics import Capabilities
from ..protocols import fdf, ftms, s4, smartrow
from . import Emit

_SMARTROW_LINE = re.compile(r"^\s*([\d.]+)\s+0x000C 1236\s+len=17\s+([0-9a-f ]+?)\s+\|")
_FTMS_LINE = re.compile(r"^(\d\d:\d\d:\d\d) DATA flags=0x[0-9a-f]{4} ([0-9a-f]+)")


def read_smartrow(path: Path) -> Iterator[tuple[float, bytes]]:
    """(seconds, raw 17-byte record) from a SmartRowBridge sniff log."""
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _SMARTROW_LINE.match(line)
        if m:
            yield float(m.group(1)), bytes.fromhex(m.group(2).replace(" ", ""))


def read_s4(path: Path) -> Iterator[tuple[float, bytes]]:
    """(seconds, line) from an S4 capture."""
    for line in path.read_text(encoding="ascii", errors="replace").splitlines():
        t, _, text = line.partition(" ")
        try:
            yield float(t), text.encode("ascii", "replace")
        except ValueError:
            continue


def read_fdf(path: Path) -> Iterator[tuple[float, bytes]]:
    """(seconds, line) from fdf-console-recorder's file, which has milliseconds."""
    for t, line in read_s4(path):
        yield t / 1000, line


def read_ftms(path: Path) -> Iterator[tuple[float, bytes]]:
    """(seconds since the first message, Rower Data) from a capture with whole seconds.

    Messages within one second are spread evenly over it.
    """
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _FTMS_LINE.match(line)
        if m:
            rows.append((datetime.strptime(m.group(1), "%H:%M:%S"), bytes.fromhex(m.group(2))))
    if not rows:
        return
    start = rows[0][0]
    i = 0
    while i < len(rows):
        j = i
        while j < len(rows) and rows[j][0] == rows[i][0]:
            j += 1
        base = (rows[i][0] - start).total_seconds()
        for k in range(i, j):
            yield base + (k - i) / (j - i), rows[k][1]
        i = j


class ReplaySource:
    """Plays a capture at `speed` times real time.

    Messages carry the event loop's clock, or with `capture_time` the time in the capture,
    so a fast replay in a test still sees the real gaps (standstill, pauses).
    """

    def __init__(
        self,
        kind: str,
        path: Path,
        speed: float = 1.0,
        loop: bool = False,
        capture_time: bool = False,
        rower_settings: Mapping[str, Any] | None = None,
    ) -> None:
        if kind not in ("smartrow", "ftms", "s4", "flywheel", "waterrower_a1", "fdf"):
            raise ValueError(f"unknown capture kind {kind!r}")
        if kind == "flywheel" and rower_settings is None:
            raise ValueError("a flywheel recording needs the rower's settings")
        self.rower_settings = rower_settings
        self.kind = kind
        self.path = path
        self.speed = speed
        self.loop = loop
        self.capture_time = capture_time
        self.name = f"replay:{path.name}"
        self._connected = False
        self._ftms = ftms.FtmsDecoder()
        self._smartrow = smartrow.SmartRowDecoder()
        self._s4 = s4.S4Decoder()
        self._fdf = fdf.FdfDecoder()

    @property
    def capabilities(self) -> Capabilities:
        if self.kind == "smartrow":
            return smartrow.CAPABILITIES
        if self.kind == "s4":
            return s4.CAPABILITIES
        if self.kind == "fdf":
            return fdf.CAPABILITIES
        if self.kind == "flywheel":
            from .flywheel_gpio import CAPABILITIES

            return CAPABILITIES
        if self.kind == "waterrower_a1":
            from . import waterrower_a1

            return waterrower_a1.CAPABILITIES
        caps = self._ftms.capabilities()
        if not caps.counters:  # nothing decoded yet: learn from the first record
            for _, raw in read_ftms(self.path):
                self._ftms.feed(raw, 0.0)
                break
            caps = self._ftms.capabilities()
        return caps

    @property
    def connected(self) -> bool:
        return self._connected

    async def run(self, emit: Emit) -> None:
        clock = asyncio.get_running_loop().time
        if self.kind in ("flywheel", "waterrower_a1"):
            await self._run_flywheel(emit, clock)
            return
        while True:
            reader = {"smartrow": read_smartrow, "ftms": read_ftms, "s4": read_s4, "fdf": read_fdf}[self.kind]
            records = list(reader(self.path))
            if not records:
                raise ValueError(f"no records in {self.path}")
            self._connected = True
            start, first = clock(), records[0][0]
            for t, raw in records:
                delay = start + (t - first) / self.speed - clock()
                if delay > 0:
                    await asyncio.sleep(delay)
                now = t if self.capture_time else clock()
                if self.kind == "fdf":
                    for reading in self._fdf.feed(raw, now):
                        emit(reading)
                elif self.kind in ("smartrow", "s4"):
                    decoder = self._smartrow if self.kind == "smartrow" else self._s4
                    for msg in decoder.feed(raw, now):
                        emit(msg)
                else:
                    sample = self._ftms.feed(raw, now)
                    if sample is not None:
                        emit(sample)
            self._connected = False
            if not self.loop:
                return

    async def _run_flywheel(self, emit: Emit, clock: Any) -> None:
        from .flywheel_gpio import FlywheelDecoder, PulseDecoder, read_flywheel
        from .waterrower_a1 import MAX_STROKE_S, A1Decoder

        a1 = self.kind == "waterrower_a1"
        settings = self.rower_settings or {}
        pause = MAX_STROKE_S if a1 else settings["maximumStrokeTimeBeforePause"]
        while True:
            records = list(read_flywheel(self.path))
            if not records:
                raise ValueError(f"no impulses in {self.path}")
            decoder: PulseDecoder = A1Decoder() if a1 else FlywheelDecoder(settings)
            self._connected = True
            start = clock()
            for t, dt in records:
                delay = start + t / self.speed - clock()
                if delay > 0:
                    await asyncio.sleep(delay)
                now = t if self.capture_time else start + t
                for msg in decoder.feed(dt, now):
                    emit(msg)
            last = records[-1][0]
            end = (last if self.capture_time else start + last) + pause
            for msg in decoder.idle(end):  # the flywheel has stopped
                emit(msg)
            self._connected = False
            if not self.loop:
                return

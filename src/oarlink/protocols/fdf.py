# SPDX-License-Identifier: GPL-3.0-only
"""The USB serial protocol of First Degree Fitness' monitors (also on the Life Fitness Row GX).

Written new from two descriptions: splits (dgloeckner, Apache-2.0), specs/int/0001-ipm-serial-protocol.md,
worked out on a Row GX, and fdf-console-monitor (Stefan Jenkner, MIT), made with a NEON plus.

ASCII lines at 9600 baud. The host sends one letter, the monitor answers with that letter and a value:
C connects ("C1154"). From then on the monitor sends one line per stroke by itself, "A8" and 27 digits:

    A8 0 01 34 00384 1 02 10 033 165 0865 04
       | |  |  |     | |  |  |   |   |    resistance level
       | |  |  |     | |  |  |   |   kcal per hour
       | |  |  |     | |  |  |   watts
       | |  |  |     | |  |  strokes per minute
       | |  |  |     | pace per 500 m, minutes and seconds
       | |  |  |     not known, always 1
       | |  |  metres
       | time, minutes and seconds (whole seconds, so Oarlink keeps its own time)
       not known, always 0

About ten seconds after the last stroke comes a line with a stroke rate of 0, whose pace and watts are
the row's averages. "W" asks whether the host is still there and wants a "K"; "R" is a reset on the
monitor. The calories are Concept2's formula over the watts, which is also Oarlink's own estimate.
"""

from __future__ import annotations

import re

from ..metrics import Capabilities, Counter, Live, Sample

BAUD_RATE = 9600
CONNECT = b"C\n"
STILL_HERE = b"K\n"
MAX_LINE = 200  # longer without an end of line is no monitor

CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W}),
    wraps={Counter.DISTANCE_M: 100_000},
)

_STROKE = re.compile(rb"A\d\d\d\d\d\d(\d{5})\d(\d\d)([0-5]\d)(\d{3})(\d{3})\d{4}\d\d")
_ANSWER = re.compile(rb"C[A-Z0-9 ]{3,20}")  # C1154, C2135 or CFDF IPM


def is_monitor(line: bytes) -> bool:
    """A line only such a monitor sends: its answer to C, or a stroke."""
    return _ANSWER.fullmatch(line) is not None or _STROKE.fullmatch(line) is not None


class LineBuffer:
    """Whole lines from the pieces a serial port gives: a stroke's line comes in two or three."""

    def __init__(self) -> None:
        self._rest = b""

    def feed(self, data: bytes) -> list[bytes]:
        *lines, self._rest = (self._rest + data).split(b"\n")
        self._rest = self._rest[-MAX_LINE:]
        return [line.strip() for line in lines if line.strip()]


class FdfDecoder:
    """Turns the monitor's lines into Samples; a stroke is a line with a stroke rate."""

    def __init__(self) -> None:
        self.strokes = 0

    def feed(self, line: bytes, time: float) -> list[Sample]:
        if line == b"R":  # so the next row's metres count from 0, however many there were
            return [Sample(time, counters={Counter.DISTANCE_M: 0.0})]
        m = _STROKE.fullmatch(line)
        if m is None:
            return []
        distance, minutes, seconds, rate, watts = (int(x) for x in m.groups())
        counters = {Counter.DISTANCE_M: float(distance)}
        if not rate:  # standing still: pace and watts are averages here
            return [Sample(time, counters=counters)]
        out = []
        if not self.strokes:  # a first total is where the count starts, so the first stroke needs a 0
            out.append(Sample(time, counters={Counter.STROKES: 0.0}))
        self.strokes += 1
        counters[Counter.STROKES] = float(self.strokes)
        live = {
            Live.STROKE_RATE_SPM: float(rate),
            Live.PACE_S_PER_500M: float(minutes * 60 + seconds),
            Live.POWER_W: float(watts),
        }
        return [*out, Sample(time, counters=counters, live=live)]

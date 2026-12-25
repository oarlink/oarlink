# SPDX-License-Identifier: GPL-3.0-only
"""The shared data model between input adapters, the session manager and output adapters.

Input adapters turn what a rower sends into `Sample` and `StrokeEvent` messages and say
what they can deliver in `Capabilities`. The session manager turns those into `Metrics`,
the one state that every output reads. Output adapters leave out what a source does not
deliver instead of sending zeros.

The flags `moving`, `drive_start`, `recovery_start` and `stroke_complete` follow the
idea of Open Rowing Monitor's metricsContext (GPL-3.0), rewritten here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Counter(StrEnum):
    """Values that only go up during a session. The source may restart or wrap them."""

    DISTANCE_M = "distance_m"
    STROKES = "strokes"
    ELAPSED_S = "elapsed_s"
    ENERGY_KCAL = "energy_kcal"


class Live(StrEnum):
    """Instantaneous values. They drop to "not rowing" when the rower stands still."""

    STROKE_RATE_SPM = "stroke_rate_spm"
    PACE_S_PER_500M = "pace_s_per_500m"
    POWER_W = "power_w"
    STROKE_LENGTH_CM = "stroke_length_cm"


class Average(StrEnum):
    """Session averages as the source computes them."""

    AVG_POWER_W = "avg_power_w"
    AVG_PACE_S_PER_500M = "avg_pace_s_per_500m"


@dataclass(frozen=True)
class Sample:
    """One reading from a source. Every field is optional: None means "not in this message".

    Counters are the source's own running totals, as sent. The session manager turns them
    into session totals (reset, rollover, restarts of the source).
    """

    time: float
    counters: dict[Counter, float] = field(default_factory=dict)
    live: dict[Live, float] = field(default_factory=dict)
    averages: dict[Average, float] = field(default_factory=dict)
    heart_rate_bpm: int | None = None


class StrokePhase(StrEnum):
    DRIVE_START = "drive_start"
    RECOVERY_START = "recovery_start"
    STROKE_COMPLETE = "stroke_complete"


@dataclass(frozen=True)
class StrokeEvent:
    time: float
    phase: StrokePhase
    # only with STROKE_COMPLETE, when the source measures it; newtons, unless Capabilities.force_relative
    force_curve_n: tuple[int, ...] = ()
    # handle travel between two of its points, when the source measures by distance and knows that
    force_curve_cm: float | None = None
    work_j: float | None = None
    # With STROKE_COMPLETE: when this stroke's drive ended, from a source that knows that but not
    # when it began (a SmartRow without the drive flag). For the coach only: apps get no phases.
    finish_t: float | None = None


@dataclass(frozen=True)
class Capabilities:
    """What a source delivers, so outputs can leave out the rest."""

    counters: frozenset[Counter] = frozenset()
    live: frozenset[Live] = frozenset()
    averages: frozenset[Average] = frozenset()
    heart_rate: bool = False
    stroke_phases: bool = False  # sends DRIVE_START / RECOVERY_START
    force_curve: bool = False
    # Its force has no known unit: the shape counts, and strokes compare with each other, but no newtons.
    force_relative: bool = False
    # Counters that wrap at a fixed value (e.g. a uint16 in FTMS), so a drop near it is a rollover.
    wraps: dict[Counter, int] = field(default_factory=dict)
    # Largest believable step of a counter between two samples; bigger steps are glitches.
    max_step: dict[Counter, float] = field(default_factory=dict)


class SessionState(StrEnum):
    WAITING = "waiting"  # no stroke since the start or the last reset
    ROWING = "rowing"
    PAUSED = "paused"  # no new stroke for the standstill time


@dataclass(frozen=True)
class Metrics:
    """The current state, as every output sees it.

    Live values are None when the source does not deliver them, and 0 while not rowing.
    """

    time: float
    state: SessionState
    capabilities: Capabilities
    distance_m: float = 0.0
    strokes: int = 0
    elapsed_s: float = 0.0
    energy_kcal: float = 0.0
    stroke_rate_spm: float | None = None
    pace_s_per_500m: float | None = None
    power_w: float | None = None
    stroke_length_cm: float | None = None
    avg_power_w: float | None = None
    avg_pace_s_per_500m: float | None = None
    heart_rate_bpm: int | None = None
    heart_rate_source: str | None = None  # "ant_strap", "ble_strap", "pm5_app" or "rower"
    temperature_c: float | None = None  # the room's, from a temperature sensor beside the rower
    # Event flags: true only in the Metrics produced for that event.
    drive_start: bool = False
    recovery_start: bool = False
    stroke_complete: bool = False
    force_curve_n: tuple[int, ...] = ()
    force_curve_cm: float | None = None  # handle travel between its points (StrokeEvent)
    work_j: float | None = None  # the stroke's work, with STROKE_COMPLETE, when the source measures it
    finish_t: float | None = None  # the end of its drive, with STROKE_COMPLETE (StrokeEvent.finish_t)

    @property
    def moving(self) -> bool:
        return self.state is SessionState.ROWING

# SPDX-License-Identifier: GPL-3.0-only
"""A WaterRower with the A1 monitor: its paddle's sensor, tapped to a GPIO pin.

The A1 has no USB or Bluetooth. waterrower-a1-logger (andresol, MIT) reads the rower beside it with a
splitter on the sensor's cable, and gives the figures used here: one pulse for every 20.81 cm of
distance (4.805 a metre), power = 2.80 x speed^3, and a stroke where the pulses speed up. The code is
written new. The pin is read as for a flywheel sensor (flywheel_gpio.py, the [flywheel] settings).

- Speed: over the last PULSES_AVERAGED pulses, so that magnets that aren't spaced evenly don't look
  like strokes.
- A drive begins when the speed has risen SWING above its lowest since the last drive; the recovery
  when it has fallen as much below its highest.
- The water keeps the paddle turning after the last stroke: MAX_STROKE_S after the last drive began
  the rower has stopped, and those pulses no longer count.
- Too few pulses (five to twenty a second) for a force curve, so the coach stays quiet.

Not tried on an A1 yet.
"""

from __future__ import annotations

from collections import deque
from pathlib import Path

from ..flywheel.profiles import rower_settings
from ..metrics import Capabilities, Counter, Live, Sample, StrokeEvent, StrokePhase
from . import Message
from .flywheel_gpio import SAMPLE_INTERVAL_S, FlywheelSource, StreamFilter

CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W}),
    stroke_phases=True,
)

METRES_PER_PULSE = 1 / 4.805
WATTS_PER_SPEED_CUBED = 2.80
MIN_PULSE_S = 0.010  # sooner after the last one: the switch bouncing (10 ms would be 20 m/s)
PULSES_AVERAGED = 6
SWING = 0.08  # the share the speed must rise or fall by
MIN_SPEED = 0.8  # m/s: slower is water moving, not rowing
MIN_STROKE_S = 1.0  # between two drives: 60 strokes a minute
MAX_STROKE_S = 6.0  # as Open Rowing Monitor's maximumStrokeTimeBeforePause
STROKES_AVERAGED = 3  # as the flywheel sensor (6 phases)


class A1Decoder:
    """Turns the times between the paddle's pulses into Samples and StrokeEvents."""

    def __init__(self) -> None:
        self.distance = 0.0
        self.strokes = 0
        self.moving_time = 0.0
        self.work = 0.0
        self.rowing = False
        self.in_drive = False
        self.last_sample = float("-inf")
        self._bounce = 0.0  # the time of pulses left out, to add to the next
        self._recent: deque[float] = deque(maxlen=PULSES_AVERAGED)
        self._low = 0.0  # the lowest speed since the last drive
        self._high = 0.0  # the highest since the drive began
        self._waiting: list[float] = []  # pulses since that lowest speed, while not rowing
        self._drive_at = float("-inf")
        self._drive_distance = 0.0
        self._cycles = StreamFilter(STROKES_AVERAGED)
        self._speeds = StreamFilter(STROKES_AVERAGED)

    def feed(self, dt: float, now: float) -> list[Message]:
        """One pulse: `dt` seconds after the previous one, at `now` (the clock of the Samples)."""
        dt += self._bounce
        if dt < MIN_PULSE_S:
            self._bounce = dt
            return []
        self._bounce = 0.0
        out = self.idle(now)
        if dt >= MAX_STROKE_S:  # from standstill: this pulse says nothing about the speed
            self._recent.clear()
            self._low, self._waiting = 0.0, []
            return out
        self._recent.append(dt)
        if self.rowing:
            self._count([dt])
        else:
            self._waiting.append(dt)
        if len(self._recent) == PULSES_AVERAGED:
            out.extend(self._phase(PULSES_AVERAGED * METRES_PER_PULSE / sum(self._recent), now))
        if self.rowing and (out or now - self.last_sample >= SAMPLE_INTERVAL_S):
            out.append(self.sample(now))
        return out

    def idle(self, now: float) -> list[Message]:
        """Past the longest stroke since the last drive began, the rower has stopped."""
        if not self.rowing or now - self._drive_at < MAX_STROKE_S:
            return []
        self.rowing = self.in_drive = False
        self._cycles.reset()
        self._speeds.reset()
        self._waiting = []
        self._low = float("inf")  # the paddle still turns: only a rise from its speed now is a drive
        return [self.sample(now)]

    def _count(self, times: list[float]) -> None:
        self.distance += len(times) * METRES_PER_PULSE
        self.moving_time += sum(times)

    def _phase(self, speed: float, now: float) -> list[Message]:
        if self.in_drive:
            self._high = max(self._high, speed)
            if speed > self._high * (1 - SWING):
                return []
            self.in_drive = False
            self.strokes += 1
            self._low = speed
            return [StrokeEvent(now, StrokePhase.RECOVERY_START)]
        if speed <= self._low:
            self._low = speed
            self._waiting = []
            return []
        if speed < max(MIN_SPEED, self._low * (1 + SWING)) or now - self._drive_at < MIN_STROKE_S:
            return []
        if self.rowing:
            duration = now - self._drive_at
            mean = (self.distance - self._drive_distance) / duration
            self._cycles.push(duration)
            self._speeds.push(mean)
            self.work += WATTS_PER_SPEED_CUBED * mean**3 * duration
        else:
            self._count(self._waiting)
            self._waiting = []
        self.rowing = self.in_drive = True
        self._high = speed
        self._drive_at, self._drive_distance = now, self.distance
        return [StrokeEvent(now, StrokePhase.DRIVE_START)]

    def sample(self, now: float) -> Sample:
        self.last_sample = now
        live = {Live.STROKE_RATE_SPM: 0.0, Live.POWER_W: 0.0}
        duration, speed = self._cycles.clean(), self._speeds.clean()
        if self.rowing and duration and speed:
            live[Live.STROKE_RATE_SPM] = 60.0 / duration
            live[Live.PACE_S_PER_500M] = 500.0 / speed
            live[Live.POWER_W] = WATTS_PER_SPEED_CUBED * speed**3
        counters = {
            Counter.DISTANCE_M: self.distance,
            Counter.STROKES: float(self.strokes),
            Counter.ELAPSED_S: self.moving_time,
            Counter.ENERGY_KCAL: (4 * self.work + 350 * self.moving_time) / 4200,  # as the flywheel sensor
        }
        return Sample(time=now, counters=counters, live=live)


class WaterRowerA1Source(FlywheelSource):
    """Reads the A1's paddle sensor from a GPIO pin."""

    def __init__(
        self,
        chip: str = "/dev/gpiochip0",
        pin: int = 17,
        flank: str = "rising",
        debounce_us: int = 50,
        capture: Path | None = None,
    ) -> None:
        super().__init__(rower_settings("DEFAULT"), chip, pin, flank, debounce_us, capture=capture)
        self.name = "WaterRower A1"
        self.decoder = A1Decoder()

    @property
    def capabilities(self) -> Capabilities:
        return CAPABILITIES

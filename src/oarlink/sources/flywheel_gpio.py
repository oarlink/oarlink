# SPDX-License-Identifier: GPL-3.0-only
"""A rower without electronics of its own: a reed or Hall sensor at its flywheel, on a GPIO pin.

The way of measuring is Open Rowing Monitor's (GPL-3.0): the time between the flywheel's
impulses goes through its physics (`oarlink.flywheel`), and the stroke values shown are the
median of the last strokes, as ORM's RowingStatistics.js and StreamFilter.js do it (rewritten
here, with ORM's default of 6 phases). ORM reads the pin with pigpio; this reads it with the
kernel's GPIO character device (libgpiod), which stamps each edge with the kernel's monotonic
clock, so a busy Pi does not change the measured times.

Wiring as for ORM: the sensor between the pin (GPIO 17 by default) and ground, with the Pi's
pull-up; see ORM's docs/hardware_setup_*.md. The rower's settings come from ORM's profiles
(`[flywheel] profile`), with the user's own values on top (`[flywheel] rower_settings`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any, Protocol

from ..flywheel.engine import DRIVE, RECOVERY, STOPPED, WAITING, Rower
from ..metrics import Capabilities, Counter, Live, Sample, StrokeEvent, StrokePhase
from ..threads import post
from . import Emit, Message

log = logging.getLogger(__name__)

CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W, Live.STROKE_LENGTH_CM}),
    stroke_phases=True,
    force_curve=True,
)

AVERAGING_PHASES = 6  # ORM's numOfPhasesForAveragingScreenData
SAMPLE_INTERVAL_S = 0.5  # a Sample at least this often while the flywheel turns
WAIT_S = 0.5  # how long the reader waits for an edge before it checks for a stopped flywheel


class StreamFilter:
    """The median of the last `length` values (ORM's StreamFilter.js)."""

    def __init__(self, length: int) -> None:
        self.length = length
        self.values: list[float] = []
        self.last_raw: float | None = None

    def push(self, value: float | None) -> None:
        if value is None or value != value:
            return
        self.last_raw = value
        self.values.append(value)
        if self.length > 0 and len(self.values) > self.length:
            del self.values[0]

    def clean(self) -> float | None:
        if not self.values:
            return None
        ordered = sorted(self.values)
        mid = len(ordered) // 2
        return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2

    def reset(self) -> None:
        self.values = []
        self.last_raw = None


def align_curve(curve: list[float], minimum: float) -> list[float]:
    """The drive's force curve without the noise before and after it (ORM's CurveAligner.js)."""
    curve = list(curve)
    while len(curve) > 5 and any(v < minimum for v in curve[:5]):
        del curve[0]
    while len(curve) > 5 and any(v < minimum for v in curve[-5:]):
        curve.pop()
    return curve


class FlywheelDecoder:
    """Turns the times between flywheel impulses into Samples and StrokeEvents."""

    def __init__(self, settings: Mapping[str, Any], averaging: int = AVERAGING_PHASES) -> None:
        self.s = settings
        self.rower = Rower(settings)
        half = int(averaging / 2 + 0.5)  # Math.round
        self.cycle_duration = StreamFilter(averaging)
        self.cycle_power = StreamFilter(averaging)
        self.cycle_velocity = StreamFilter(averaging)
        self.drive_length = StreamFilter(half)
        self.minimum_stroke = settings["minimumRecoveryTime"] + settings["minimumDriveTime"]
        self.maximum_stroke = settings["maximumStrokeTimeBeforePause"]
        self.last_state = WAITING
        self.last_impulse: float | None = None
        self.last_sample = float("-inf")
        self.strokes = 0
        self.distance = 0.0
        self.moving_time = 0.0
        self.work = 0.0

    def feed(self, dt: float, now: float) -> list[Message]:
        """One impulse: `dt` seconds after the previous one, at `now` (the clock of the Samples)."""
        rower = self.rower
        rower.impulse(dt)
        self.last_impulse = now
        state = rower.stroke_state()
        before = self.last_state
        self.last_state = state
        out: list[Message] = []
        if state in (DRIVE, RECOVERY):
            self.moving_time = max(self.moving_time, rower.moving_time())
            self.distance = max(self.distance, rower.total_distance())
            self.work = max(self.work, rower.total_work())
        complete: StrokeEvent | None = None
        if before == WAITING and state == DRIVE:
            out.append(StrokeEvent(now, StrokePhase.DRIVE_START))
        elif before == WAITING and state == RECOVERY:
            out.append(StrokeEvent(now, StrokePhase.RECOVERY_START))
        elif before == RECOVERY and state == DRIVE:
            self._cycle()
            self.strokes = max(self.strokes, rower.strokes)
            out.append(StrokeEvent(now, StrokePhase.DRIVE_START))
        elif before == DRIVE and state == RECOVERY:
            self._cycle()
            if rower.drive_duration() is not None:
                self.drive_length.push(rower.drive_length())
                curve = align_curve(
                    rower.drive_handle_force_curve() or [], self.s["minimumForceBeforeStroke"]
                )
                complete = StrokeEvent(
                    now,
                    StrokePhase.STROKE_COMPLETE,
                    force_curve_n=tuple(max(0, round(f)) for f in curve),
                    work_j=rower.drive_flywheel_work(),
                )
            out.append(StrokeEvent(now, StrokePhase.RECOVERY_START))
        elif before in (DRIVE, RECOVERY) and state == WAITING:
            self._pause()
        if out or complete is not None or now - self.last_sample >= SAMPLE_INTERVAL_S:
            out.append(self.sample(now))
        if complete is not None:
            out.append(complete)
        return out

    def idle(self, now: float) -> list[Message]:
        """No impulse for a while: past the rower's longest stroke, the flywheel has stopped
        (ORM's watchdog in SessionManager.js)."""
        if self.last_impulse is None or self.last_state in (WAITING, STOPPED):
            return []
        if now - self.last_impulse < self.maximum_stroke:
            return []
        self.rower.pause_moving()
        self.last_state = WAITING
        self._pause()
        return [self.sample(now)]

    def _cycle(self) -> None:
        r = self.rower
        duration = r.cycle_duration()
        if duration is not None and self.minimum_stroke < duration < self.maximum_stroke and r.strokes > 0:
            self.cycle_duration.push(duration)
            self.cycle_velocity.push(r.cycle_linear_velocity())
            self.cycle_power.push(r.cycle_power())

    def _pause(self) -> None:
        self.cycle_duration.reset()
        self.cycle_power.reset()
        self.cycle_velocity.reset()

    def sample(self, now: float) -> Sample:
        self.last_sample = now
        kcal = (4 * self.work + 350 * self.moving_time) / 4200
        counters = {
            Counter.DISTANCE_M: self.distance,
            Counter.STROKES: float(self.strokes),
            Counter.ELAPSED_S: self.moving_time,
            Counter.ENERGY_KCAL: kcal,
        }
        live: dict[Live, float] = {}
        moving = self.last_state in (DRIVE, RECOVERY)
        duration = self.cycle_duration.clean()
        velocity = self.cycle_velocity.clean()
        raw_velocity = self.cycle_velocity.last_raw or 0.0
        if moving and duration and velocity and velocity > 0 and raw_velocity > 0:
            live[Live.STROKE_RATE_SPM] = 60.0 / duration
            live[Live.PACE_S_PER_500M] = 500.0 / velocity
            live[Live.POWER_W] = max(0.0, self.cycle_power.clean() or 0.0)
        else:
            live[Live.STROKE_RATE_SPM] = 0.0
            live[Live.POWER_W] = 0.0
        length = self.drive_length.clean()
        if moving and length:
            live[Live.STROKE_LENGTH_CM] = length * 100
        return Sample(time=now, counters=counters, live=live)


def read_flywheel(path: Path) -> Iterator[tuple[float, float]]:
    """(seconds since the start, the impulse's dt) from a recording as ORM writes them: one time
    between impulses per line, in seconds."""
    t = 0.0
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            dt = float(line)
        except ValueError:
            continue
        t += dt
        yield t, dt


class PulseDecoder(Protocol):
    """What turns the pulses into strokes: the flywheel's physics, or a rower's own way (waterrower_a1.py)."""

    def feed(self, dt: float, now: float) -> list[Message]: ...

    def idle(self, now: float) -> list[Message]: ...


class FlywheelSource:
    """Reads the flywheel's impulses from a GPIO pin."""

    def __init__(
        self,
        rower_settings: Mapping[str, Any],
        chip: str = "/dev/gpiochip0",
        pin: int = 17,
        flank: str = "rising",
        debounce_us: int = 50,
        profile: str = "",
        capture: Path | None = None,
    ) -> None:
        self.name = f"flywheel sensor ({profile})" if profile else "flywheel sensor"
        self.decoder: PulseDecoder = FlywheelDecoder(rower_settings)
        self.chip = chip
        self.pin = pin
        self.flank = flank
        self.debounce_us = debounce_us
        self.capture = capture  # every dt, as ORM records them, for replay
        self._connected = False
        self._stop = threading.Event()

    @property
    def capabilities(self) -> Capabilities:
        return CAPABILITIES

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
            target=self._io_thread, args=(lambda m: post(loop, deliver, m),), name="flywheel", daemon=True
        )
        thread.start()
        try:
            while thread.is_alive():
                await asyncio.sleep(0.5)
        finally:
            self._stop.set()
            await asyncio.to_thread(thread.join, 3)

    def _request(self) -> Any:
        import gpiod
        from gpiod.line import Bias, Direction, Edge

        edge = {"rising": Edge.RISING, "falling": Edge.FALLING, "both": Edge.BOTH}[self.flank]
        settings = gpiod.LineSettings(
            direction=Direction.INPUT,
            edge_detection=edge,
            bias=Bias.PULL_UP,
            debounce_period=timedelta(microseconds=self.debounce_us),
        )
        # a large buffer: the physics may take a moment at the end of a recovery
        return gpiod.request_lines(
            self.chip, consumer="oarlink", config={self.pin: settings}, event_buffer_size=1024
        )

    def _io_thread(self, send: Callable[[list[Message]], Any]) -> None:
        while not self._stop.is_set():
            try:
                request = self._request()
            except Exception as exc:  # no gpiod, no such chip or pin, no access
                log.error("Flywheel sensor: cannot read %s line %d: %s", self.chip, self.pin, exc)
                self._stop.wait(10)
                continue
            self._connected = True
            log.info("Flywheel sensor on %s line %d (%s edges)", self.chip, self.pin, self.flank)
            capture = self.capture.open("a", encoding="ascii") if self.capture else None
            try:
                self._serve(request, send, capture)
            except Exception as exc:
                log.warning("Flywheel sensor: %s", exc)
                self._stop.wait(2)
            finally:
                self._connected = False
                with contextlib.suppress(Exception):
                    request.release()
                if capture is not None:
                    capture.close()

    def _serve(self, request: Any, send: Callable[[list[Message]], Any], capture: Any) -> None:
        previous: int | None = None
        decoder = self.decoder
        while not self._stop.is_set():
            if not request.wait_edge_events(timedelta(seconds=WAIT_S)):
                messages = decoder.idle(time.monotonic())
                if messages:
                    send(messages)
                continue
            out: list[Message] = []
            for event in request.read_edge_events():
                stamp = event.timestamp_ns
                if previous is not None:
                    dt = (stamp - previous) / 1e9
                    if capture is not None:
                        capture.write(f"{dt:.9f}\n")
                    out.extend(decoder.feed(dt, stamp / 1e9))
                previous = stamp
            if capture is not None:
                capture.flush()
            if out:
                send(out)

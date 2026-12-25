# SPDX-License-Identifier: GPL-3.0-only
"""Session manager: turns a source's samples into the session state every output sees.

One place, for every source, for what PiRowFlo and SmartRowBridge each did in their own
way (or not at all):

- totals start at what the rower shows, and a reset (from an app or the web page) sets
  them to 0 here even when the rower itself keeps counting;
- a counter that wraps (uint16 elapsed time in FTMS) keeps counting up;
- a counter that jumps back because the source restarted (the SmartRow after a long rest,
  a reconnect) keeps counting up from where it was;
- a short wild jump forward is ignored as a glitch, but a jump that lasts (the rower
  counted on during a reconnect) is counted, so the totals keep matching its display;
- after `standstill_s` without a new stroke the session pauses and live values drop to 0;
- heart rate comes from one source at a time. The one in use is kept while it stays
  fresh, so two copies of the same strap (ANT+ and BLE) do not take turns, but a strap
  always takes over from the rower's relayed value. When the source falls silent, the
  first fresh one in the order ANT+ strap, BLE strap, the strap a Concept2 app relays
  through the PM5, rower takes over (the user's choice, 11 Dec 2026: ANT+ costs no
  connection and leaves the strap free).

All methods take the time from the message or the caller, so tests can drive the clock.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from .metrics import (
    Average,
    Capabilities,
    Counter,
    Live,
    Metrics,
    Sample,
    SessionState,
    StrokeEvent,
    StrokePhase,
)

STANDSTILL_S = 10.0  # the user's choice for every source (PiRowFlo #94)
HEART_RATE_STALE_S = 5.0
TEMPERATURE_STALE_S = 300.0  # a room temperature older than this is not shown (a Tempe sends every ~2 s)
GLITCH_CONFIRM_S = 3.0  # a big step that lasts this long is real and counts
DEFAULT_HR_PRIORITY = ("ant_strap", "ble_strap", "pm5_app", "rower")
RELAYED_HR_SOURCE = "rower"  # second hand: a strap always takes over from it


class CounterTracker:
    """Session total of one counter from a source's raw running total."""

    def __init__(self, modulus: int | None = None, max_step: float | None = None) -> None:
        self.modulus = modulus
        self.max_step = max_step
        self.total = 0.0
        self.last: float | None = None
        self.restarts = 0
        self.rollovers = 0
        self.glitches = 0
        self._suspect_since: float | None = None
        # After a drop taken as a restart: (value before the drop, amount the restart added),
        # so a quick return to the old value can be recognised as a blip and undone.
        self._restart: tuple[float, float] | None = None

    def update(self, raw: float, time: float) -> float:
        """Take a new raw value; returns how much the session total went up."""
        if self.last is None:
            self.last = raw
            self.total = raw
            return 0.0
        delta = raw - self.last
        restarted = False
        if delta < 0:
            m = self.modulus
            if m is not None and self.last >= 0.75 * m and raw < 0.25 * m:
                delta += m
                self.rollovers += 1
            else:
                delta = raw  # the source restarted from 0
                self.restarts += 1
                restarted = True
        big = self.max_step is not None and delta > self.max_step
        if big and self._restart is not None and self.max_step is not None:
            before, added = self._restart
            if 0 <= raw - before <= self.max_step:
                # Back near the value from before the drop: the drop was a blip (ComModule
                # elapsed time 59 -> 0 -> 60). Undo what the "restart" added.
                delta = raw - before - added
                self.restarts -= 1
                self.glitches += 1
                big = False
        if big:
            if self._suspect_since is None:
                self._suspect_since = time
            if time - self._suspect_since < GLITCH_CONFIRM_S:
                self.glitches += 1  # a short wild value (ComModule elapsed time 119 -> 179 -> 120)
                return 0.0
            # A lasting jump is real: the rower counted on while we were not connected.
            # Count it, so the totals keep matching the rower's display (as PiRowFlo does).
            self._suspect_since = None
            self._restart = None
        self._suspect_since = None
        self._restart = (self.last, delta) if restarted else None
        self.last = raw
        self.total += delta
        return delta

    def reset(self) -> None:
        self.total = 0.0


@dataclass
class _HeartRateReading:
    bpm: int
    time: float


def estimated_kcal(power_ws: float, rowing_s: float) -> float:
    """Energy for a rower that measures none (the SmartRow): Concept2's formula, kcal/h =
    4 * 0.8604 * W + 300 while rowing, as the PM5 shows it (protocols/pm5_workout.py)."""
    return (4 * 0.8604 * power_ws + 300 * rowing_s) / 3600


def _with_energy(caps: Capabilities) -> Capabilities:
    """With power but without energy, the energy is estimated: the outputs may show it."""
    if Counter.ENERGY_KCAL in caps.counters or Live.POWER_W not in caps.live:
        return caps
    return replace(caps, counters=caps.counters | {Counter.ENERGY_KCAL})


class SessionManager:
    def __init__(
        self,
        capabilities: Capabilities,
        standstill_s: float = STANDSTILL_S,
        hr_priority: Sequence[str] = DEFAULT_HR_PRIORITY,
        hr_stale_s: float = HEART_RATE_STALE_S,
    ) -> None:
        self._capabilities = capabilities
        self._shown_caps = _with_energy(capabilities)
        self.standstill_s = standstill_s
        self.hr_priority = tuple(hr_priority)
        self.hr_stale_s = hr_stale_s
        self.state = SessionState.WAITING
        self.counters = {
            c: CounterTracker(capabilities.wraps.get(c), capabilities.max_step.get(c)) for c in Counter
        }
        self._live: dict[Live, float] = {}
        self._device_averages: dict[Average, float] = {}
        self._was_reset = False
        self._last_stroke_time: float | None = None
        self._last_time: float | None = None
        self._first_time: float | None = None
        self._own_elapsed = 0.0
        self._rowing_s = 0.0
        self._power_integral = 0.0
        self._heart_rates: dict[str, _HeartRateReading] = {}
        self._temperature: tuple[float, float] | None = None  # (degrees C, when)
        self.hr_source: str | None = None  # the heart rate source in use

    @property
    def capabilities(self) -> Capabilities:
        """What the outputs get: the source's, with energy when it is estimated from power."""
        return self._shown_caps

    @capabilities.setter
    def capabilities(self, caps: Capabilities) -> None:
        """A source shows what it delivers as it goes (FTMS) or once chosen (automatic choice)."""
        self._capabilities = caps
        self._shown_caps = _with_energy(caps)
        for counter, tracker in self.counters.items():
            tracker.modulus = caps.wraps.get(counter)
            tracker.max_step = caps.max_step.get(counter)

    # ------------------------------------------------------------------ input

    def on_sample(self, sample: Sample) -> Metrics:
        self._advance(sample.time)
        for counter, raw in sample.counters.items():
            step = self.counters[counter].update(raw, sample.time)
            if counter is Counter.STROKES and step > 0:
                self._last_stroke_time = sample.time
                self.state = SessionState.ROWING
        self._live.update(sample.live)
        self._device_averages.update(sample.averages)
        if sample.heart_rate_bpm:
            self._heart_rates["rower"] = _HeartRateReading(sample.heart_rate_bpm, sample.time)
        self._check_standstill(sample.time)
        return self.snapshot(sample.time)

    def on_stroke_event(self, event: StrokeEvent) -> Metrics:
        self._advance(event.time)
        self._check_standstill(event.time)
        return self.snapshot(
            event.time,
            drive_start=event.phase is StrokePhase.DRIVE_START,
            recovery_start=event.phase is StrokePhase.RECOVERY_START,
            stroke_complete=event.phase is StrokePhase.STROKE_COMPLETE,
            force_curve_n=event.force_curve_n,
            force_curve_cm=event.force_curve_cm,
            work_j=event.work_j,
            finish_t=event.finish_t,
        )

    def on_heart_rate(self, bpm: int, time: float, source: str) -> Metrics:
        if source not in self.hr_priority:
            raise ValueError(f"unknown heart rate source {source!r}")
        if bpm > 0:
            self._heart_rates[source] = _HeartRateReading(bpm, time)
        return self.tick(time)

    def on_temperature(self, celsius: float, time: float) -> Metrics:
        """A reading from the room's temperature sensor (sources/temperature_ant.py)."""
        self._temperature = (celsius, time)
        return self.tick(time)

    def _room_temperature(self, now: float) -> float | None:
        t = self._temperature
        return t[0] if t is not None and now - t[1] <= TEMPERATURE_STALE_S else None

    @property
    def has_rowed(self) -> bool:
        """At least one stroke since the start."""
        return self._last_stroke_time is not None

    def idle_s(self, now: float) -> float:
        """Seconds since the last stroke, or since the first message when there was none."""
        since = self._last_stroke_time if self._last_stroke_time is not None else self._first_time
        return 0.0 if since is None else max(0.0, now - since)

    def tick(self, now: float) -> Metrics:
        """Call regularly (e.g. once a second): ends a stroke-less stretch in a pause."""
        self._advance(now)
        self._check_standstill(now)
        return self.snapshot(now)

    def reset(self, now: float) -> Metrics:
        """Totals and averages to 0, here, whatever the rower itself shows."""
        self._advance(now)
        for tracker in self.counters.values():
            tracker.reset()
        self._own_elapsed = 0.0
        self._rowing_s = 0.0
        self._power_integral = 0.0
        self._was_reset = True
        self.state = SessionState.WAITING
        return self.snapshot(now)

    # ------------------------------------------------------------------ state

    def _advance(self, now: float) -> None:
        """Account the time since the last message to the rowing time."""
        if self._last_time is not None and self.state is SessionState.ROWING:
            dt = max(0.0, now - self._last_time)
            self._own_elapsed += dt
            self._rowing_s += dt
            power = self._live.get(Live.POWER_W)
            if power is not None:
                self._power_integral += power * dt
        self._last_time = now
        if self._first_time is None:
            self._first_time = now

    def _check_standstill(self, now: float) -> None:
        if (
            self.state is SessionState.ROWING
            and self._last_stroke_time is not None
            and now - self._last_stroke_time > self.standstill_s
        ):
            self.state = SessionState.PAUSED

    def _fresh(self, source: str, now: float) -> _HeartRateReading | None:
        reading = self._heart_rates.get(source)
        return reading if reading is not None and now - reading.time <= self.hr_stale_s else None

    def _heart_rate(self, now: float) -> int | None:
        current = self.hr_source
        if current is not None and (reading := self._fresh(current, now)) is not None:
            strap_waiting = current == RELAYED_HR_SOURCE and any(
                self._fresh(src, now) for src in self.hr_priority if src != RELAYED_HR_SOURCE
            )
            if not strap_waiting:
                return reading.bpm  # keep the source in use while it stays fresh
        self.hr_source = None
        for source in self.hr_priority:
            if (reading := self._fresh(source, now)) is not None:
                self.hr_source = source
                return reading.bpm
        return None

    def _live_value(self, key: Live) -> float | None:
        if key not in self.capabilities.live:
            return None
        if self.state is not SessionState.ROWING:
            return 0.0
        return self._live.get(key, 0.0)

    def snapshot(
        self,
        now: float,
        *,
        drive_start: bool = False,
        recovery_start: bool = False,
        stroke_complete: bool = False,
        force_curve_n: tuple[int, ...] = (),
        force_curve_cm: float | None = None,
        work_j: float | None = None,
        finish_t: float | None = None,
    ) -> Metrics:
        caps = self.capabilities
        distance = self.counters[Counter.DISTANCE_M].total
        if caps is self._capabilities:
            energy = self.counters[Counter.ENERGY_KCAL].total
        else:  # estimated (_with_energy)
            energy = estimated_kcal(self._power_integral, self._rowing_s)
        if Counter.ELAPSED_S in caps.counters:
            elapsed = self.counters[Counter.ELAPSED_S].total
        else:
            elapsed = self._own_elapsed

        avg_pace: float | None = None
        if distance > 0 and elapsed > 0:
            avg_pace = elapsed / distance * 500
        elif Average.AVG_PACE_S_PER_500M in caps.averages and not self._was_reset:
            avg_pace = self._device_averages.get(Average.AVG_PACE_S_PER_500M)

        avg_power: float | None = None
        if Live.POWER_W in caps.live:
            avg_power = self._power_integral / self._rowing_s if self._rowing_s > 0 else 0.0
        elif Average.AVG_POWER_W in caps.averages and not self._was_reset:
            avg_power = self._device_averages.get(Average.AVG_POWER_W)

        return Metrics(
            time=now,
            state=self.state,
            capabilities=caps,
            distance_m=distance,
            strokes=int(self.counters[Counter.STROKES].total),
            elapsed_s=elapsed,
            energy_kcal=energy,
            stroke_rate_spm=self._live_value(Live.STROKE_RATE_SPM),
            pace_s_per_500m=self._live_value(Live.PACE_S_PER_500M),
            power_w=self._live_value(Live.POWER_W),
            stroke_length_cm=self._live_value(Live.STROKE_LENGTH_CM),
            avg_power_w=avg_power,
            avg_pace_s_per_500m=avg_pace,
            heart_rate_bpm=self._heart_rate(now),
            heart_rate_source=self.hr_source,
            temperature_c=self._room_temperature(now),
            drive_start=drive_start,
            recovery_start=recovery_start,
            stroke_complete=stroke_complete,
            force_curve_n=force_curve_n,
            force_curve_cm=force_curve_cm,
            work_j=work_j,
            finish_t=finish_t,
        )

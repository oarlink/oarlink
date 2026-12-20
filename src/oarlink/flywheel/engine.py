# SPDX-License-Identifier: GPL-3.0-only
"""Open Rowing Monitor's physics of a rowing machine's flywheel, ported to Python.

Ported from JaapvanEkris/openrowingmonitor (GPL-3.0) `app/engine/Flywheel.js` and
`app/engine/Rower.js`, as on its main branch (0.9.7, commit 502d077). The flywheel turns the
time between impulses into its position, speed, acceleration, torque and drag; the rower is a
state machine over drive and recovery that turns those into strokes, distance, power and the
force on the handle. See ORM's docs/physics_openrowingmonitor.md for the physics.

Values that are not known (JavaScript's `undefined`) are None in the rower's results.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .stats import (
    NAN,
    CurveMetrics,
    CyclicErrorFilter,
    Filtered,
    MovingRegressor,
    TSLinearSeries,
    WeighedSeries,
    jmax,
    jpow,
)

Settings = Mapping[str, Any]  # ORM's names (profiles.DEFAULT)


def numbers(settings: Settings) -> dict[str, float]:
    """The settings as numbers (true and false as 1 and 0)."""
    return {key: float(value) for key, value in settings.items()}


def _known(value: float | None) -> float | None:
    return None if value is None or math.isnan(value) else value


class Flywheel:
    def __init__(self, settings: Settings) -> None:
        self.s = s = numbers(settings)
        self.angle_per_impulse = 2.0 * math.pi / s["numOfImpulsesPerRevolution"]
        self.flank_length = int(s["flankLength"])
        self.minimum_drag_samples = math.floor(s["minimumRecoveryTime"] / s["maximumTimeBetweenImpulses"])
        self.minimum_angular_velocity = self.angle_per_impulse / s["maximumTimeBetweenImpulses"]
        self.minimum_torque = s["minimumForceBeforeStroke"] * (s["sprocketRadius"] / 100)
        self.angular_distance = MovingRegressor(self.flank_length)
        self.delta_time = TSLinearSeries(self.flank_length)
        self.drag = WeighedSeries(int(s["dragFactorSmoothing"]), s["dragFactor"] / 1000000)
        self.recovery_delta_time = TSLinearSeries()
        self.filter = CyclicErrorFilter(s, self.recovery_delta_time)
        self.minimum_recovery_slope = WeighedSeries(int(s["dragFactorSmoothing"]), s["minimumRecoverySlope"])
        self.reset()

    def reset(self) -> None:
        self.maintain_metrics = False
        self.in_recovery = False
        self.raw_time = 0.0
        self.raw_impulses = 0
        self.time_spinning = 0.0
        self.impulses = -1
        self.work = 0.0
        self.drag.reset()
        self.filter.reset()
        self.filter.apply(0, self.flank_length - 1)
        self.recovery_delta_time.reset()
        self.delta_time.reset()
        self.angular_distance.reset()
        self.delta_time.push(0, 0)
        self.angular_distance.push(0, 0)
        self.before_flank = Filtered(0.0, 0.0)
        self.velocity_at_begin = NAN
        self.velocity_before = 0.0
        self.acceleration_at_begin = NAN
        self.acceleration_before = 0.0
        self.torque_at_begin = 0.0
        self.torque_before = 0.0

    def push(self, dt: float) -> None:
        s = self.s
        if math.isnan(dt) or dt < 0 or dt > s["maximumStrokeTimeBeforePause"]:
            return
        if dt < s["minimumTimeBetweenImpulses"] and not (
            self.delta_time.length() >= self.flank_length and self.maintain_metrics
        ):
            return  # start-up noise of a slow flywheel

        if self.maintain_metrics and self.delta_time.length() >= self.flank_length:
            self.impulses += 1
            self.before_flank = self.filter.at_begin()
            self.time_spinning += self.before_flank.clean
            self.velocity_before = self.velocity_at_begin
            self.acceleration_before = self.acceleration_at_begin
            self.torque_before = (
                s["flywheelInertia"] * self.acceleration_before
                + self.drag.weighed_average() * self.velocity_before * self.velocity_before
            )
            if self.in_recovery:
                self.recovery_delta_time.push(
                    self.time_spinning, self.before_flank.clean, self.before_flank.goodness_of_fit
                )
                self.filter.record(self.impulses, self.time_spinning, self.before_flank.raw)
            else:
                self.work += jmax(self.torque_before * self.angle_per_impulse, 0)
                self.filter.process_next()
        else:
            self.before_flank.clean = 0.0
            self.velocity_before = 0.0
            self.acceleration_before = 0.0
            self.torque_before = 0.0

        clean = self.filter.apply(dt, self.impulses + self.flank_length)
        self.raw_time += clean.clean
        self.raw_impulses += 1
        self.delta_time.push(self.raw_time, clean.clean, clean.goodness_of_fit)
        self.angular_distance.push(
            self.raw_time, self.raw_impulses * self.angle_per_impulse, clean.goodness_of_fit
        )
        self.velocity_at_begin = self.angular_distance.first_derivative(0)
        self.acceleration_at_begin = self.angular_distance.second_derivative(0)
        self.torque_at_begin = (
            s["flywheelInertia"] * self.acceleration_at_begin
            + self.drag.weighed_average() * self.velocity_at_begin * self.velocity_at_begin
        )

    def maintain_state_only(self) -> None:
        self.maintain_metrics = False

    def maintain_state_and_metrics(self) -> None:
        self.maintain_metrics = True
        self.filter.reset_filter_configuration()

    def mark_recovery_start(self) -> None:
        self.in_recovery = True
        self.recovery_delta_time.reset()
        self.filter.clear_buffer()

    def mark_recovery_completed(self) -> None:
        s = self.s
        self.in_recovery = False
        recovery = self.recovery_delta_time
        if (
            s["autoAdjustDragFactor"]
            and recovery.length() > self.minimum_drag_samples
            and recovery.slope() > 0
            and (not self.drag.reliable() or recovery.goodness_of_fit() >= s["minimumDragQuality"])
        ):
            self.drag.push(self._slope_to_drag(recovery.slope()), recovery.goodness_of_fit())
            if s["autoAdjustRecoverySlope"]:
                self.minimum_recovery_slope.push(
                    (1 - s["autoAdjustRecoverySlopeMargin"]) * recovery.slope(), recovery.goodness_of_fit()
                )
        elif s["autoAdjustDragFactor"]:
            self.filter.force_flush()

    def _slope_to_drag(self, slope: float) -> float:
        return slope * self.s["flywheelInertia"] / self.angle_per_impulse

    def spinning_time(self) -> float:
        return self.time_spinning

    def total_work(self) -> float:
        return jmax(self.work, 0)

    def delta_t(self) -> float:
        return self.before_flank.clean

    def angular_position(self) -> float:
        return float(max(self.impulses, 0) * self.angle_per_impulse)

    def _metrics(self) -> bool:
        return self.maintain_metrics and self.delta_time.length() >= self.flank_length

    def angular_velocity(self) -> float:
        return jmax(0, self.velocity_before) if self._metrics() else 0.0

    def torque(self) -> float:
        return self.torque_before if self._metrics() else 0.0

    def drag_factor(self) -> float:
        return self.drag.weighed_average()

    def drag_factor_is_reliable(self) -> bool:
        return self.drag.reliable() if self.s["autoAdjustDragFactor"] else True

    def is_dwelling(self) -> bool:
        return self.velocity_at_begin < self.minimum_angular_velocity and self._slope_above(
            self.minimum_recovery_slope.weighed_average()
        )

    def is_above_minimum_speed(self) -> bool:
        first = self.delta_time.Y.at_begin()
        return (
            self.velocity_at_begin >= self.minimum_angular_velocity
            and first <= self.s["maximumTimeBetweenImpulses"]
            and first > self.s["minimumTimeBetweenImpulses"]
        )

    def is_unpowered(self) -> bool:
        return self._slope_above(self.minimum_recovery_slope.weighed_average()) and (
            self.torque_at_begin < self.minimum_torque
            or (bool(self.s["autoAdjustDragFactor"]) and not self.drag.reliable())
        )

    def is_powered(self) -> bool:
        return (
            self.delta_time.slope() < self.minimum_recovery_slope.weighed_average()
            and self.delta_time.length() >= self.flank_length
            and self.torque_at_begin >= self.minimum_torque
        )

    def _slope_above(self, threshold: float) -> bool:
        return (
            self.delta_time.slope() >= threshold
            and self.delta_time.goodness_of_fit() >= self.s["minimumStrokeQuality"]
            and self.delta_time.length() >= self.flank_length
        )


WAITING = "WaitingForDrive"
DRIVE = "Drive"
RECOVERY = "Recovery"
STOPPED = "Stopped"


class Rower:
    """Strokes, distance and power from the flywheel's impulses."""

    def __init__(self, settings: Settings) -> None:
        self.s = s = numbers(settings)
        self.flywheel = Flywheel(s)
        self.sprocket_radius = s["sprocketRadius"] / 100
        self.handle_force = CurveMetrics()
        self.handle_velocity = CurveMetrics()
        self.handle_power = CurveMetrics()
        self.minimum_cycle = s["minimumDriveTime"] + s["minimumRecoveryTime"]
        self._reset_values()
        # Not known until the first full stroke (ORM's reset() sets them to 0, its start leaves them out)
        self.recovery_time = self.drive_time = NAN
        self.cycle_time = self.cycle_velocity = self.cycle_power_w = NAN
        self.flywheel.maintain_state_only()

    def _reset_values(self) -> None:
        self.state = WAITING
        self.strokes = -1
        self.recovery_start_time = 0.0
        self.recovery_time = 0.0
        self.drive_start_time = 0.0
        self.drive_time = 0.0
        self.drive_start_work = 0.0
        self.drive_work = 0.0
        self.drive_start_angle = 0.0
        self.drive_angle = 0.0
        self.drive_distance = 0.0
        self.recovery_start_angle = 0.0
        self.recovery_angle = 0.0
        self.recovery_distance = 0.0
        self.cycle_time = 0.0
        self.cycle_velocity = 0.0
        self.cycle_power_w = 0.0
        self.distance = 0.0
        self.preliminary_distance = 0.0
        self.drive_length_m = 0.0

    def reset(self) -> None:
        self.flywheel.reset()
        self.handle_force.reset()
        self.handle_velocity.reset()
        self.handle_power.reset()
        self._reset_values()

    def impulse(self, dt: float) -> None:
        """One impulse of the flywheel sensor: the time since the previous one, in seconds."""
        fw = self.flywheel
        s = self.s
        fw.push(dt)
        state = self.state
        if state == STOPPED:
            return
        if state == WAITING:
            if fw.is_above_minimum_speed() and fw.is_powered():
                fw.maintain_state_and_metrics()
                self.state = DRIVE
                self._start_drive()
            elif fw.is_above_minimum_speed() and fw.is_unpowered():
                fw.maintain_state_and_metrics()
                self.strokes += 1
                self.state = RECOVERY
                self._start_recovery()
            return
        if state == DRIVE:
            long_enough = (fw.spinning_time() - self.drive_start_time) >= s[
                "minimumDriveTime"
            ] or self.strokes < 1
            if long_enough and fw.is_unpowered():
                self.state = RECOVERY
                self._end_drive()
                self._start_recovery()
            else:
                self._update_drive()
            return
        # RECOVERY
        if (fw.spinning_time() - self.drive_start_time) >= s[
            "maximumStrokeTimeBeforePause"
        ] and fw.is_dwelling():
            fw.maintain_state_only()
            self.state = WAITING
            self._end_recovery()
        elif (fw.spinning_time() - self.recovery_start_time) >= s["minimumRecoveryTime"] and fw.is_powered():
            self.state = DRIVE
            self._end_recovery()
            self._start_drive()
        else:
            self._update_recovery()

    def _push_handle(self) -> None:
        fw = self.flywheel
        self.handle_force.push(fw.delta_t(), fw.torque() / self.sprocket_radius)
        self.handle_velocity.push(fw.delta_t(), fw.angular_velocity() * self.sprocket_radius)
        self.handle_power.push(fw.delta_t(), fw.torque() * fw.angular_velocity())

    def _start_drive(self) -> None:
        fw = self.flywheel
        self.strokes += 1
        self.drive_start_time = fw.spinning_time()
        self.drive_start_angle = fw.angular_position()
        self.handle_force.reset()
        self.handle_velocity.reset()
        self.handle_power.reset()
        self._push_handle()

    def _update_drive(self) -> None:
        fw = self.flywheel
        self.drive_angle = fw.angular_position() - self.drive_start_angle
        self.drive_distance = self._linear_distance(self.drive_angle)
        self.preliminary_distance = self.distance + self.drive_distance
        self._push_handle()

    def _end_drive(self) -> None:
        fw = self.flywheel
        self.drive_time = fw.spinning_time() - self.drive_start_time
        self.drive_work = fw.total_work() - self.drive_start_work
        self.drive_start_work = fw.total_work()
        self.drive_angle = fw.angular_position() - self.drive_start_angle
        self.drive_length_m = self.drive_angle * self.sprocket_radius
        self.drive_distance = self._linear_distance(self.drive_angle)
        self.distance += self.drive_distance
        self.preliminary_distance = self.distance
        self._end_cycle()

    def _start_recovery(self) -> None:
        fw = self.flywheel
        self.recovery_start_time = fw.spinning_time()
        self.recovery_start_angle = fw.angular_position()
        fw.mark_recovery_start()

    def _update_recovery(self) -> None:
        fw = self.flywheel
        self.recovery_angle = fw.angular_position() - self.recovery_start_angle
        self.recovery_distance = self._linear_distance(self.recovery_angle)
        self.preliminary_distance = self.distance + self.recovery_distance

    def _end_recovery(self) -> None:
        fw = self.flywheel
        fw.mark_recovery_completed()  # before the drag factor is used below
        self.recovery_time = fw.spinning_time() - self.recovery_start_time
        self.recovery_angle = fw.angular_position() - self.recovery_start_angle
        self.recovery_distance = self._linear_distance(self.recovery_angle)
        self.distance += self.recovery_distance
        self.preliminary_distance = self.distance
        self._end_cycle()

    def _end_cycle(self) -> None:
        if self._cycle_valid():
            self.cycle_time = self.recovery_time + self.drive_time
            self.cycle_velocity = self._linear_velocity(
                self.drive_angle + self.recovery_angle, self.cycle_time
            )
            self.cycle_power_w = self._cycle_power()
        else:
            self.cycle_time = NAN
            self.cycle_velocity = NAN
            self.cycle_power_w = NAN

    def _cycle_valid(self) -> bool:
        return (
            self.drive_time >= self.s["minimumDriveTime"]
            and self.recovery_time >= self.s["minimumRecoveryTime"]
        )

    def _ratio(self) -> float:
        return jpow(self.flywheel.drag_factor() / self.s["magicConstant"], 1.0 / 3.0)

    def _linear_distance(self, angle: float) -> float:
        return self._ratio() * angle if angle >= 0 else 0.0

    def _linear_velocity(self, angle: float, time: float) -> float:
        if angle > 0 and time > 0:
            return self._ratio() * (angle / time)
        return self.cycle_velocity

    def _cycle_power(self) -> float:
        if self.drive_time >= self.s["minimumDriveTime"] and self.cycle_time >= self.minimum_cycle:
            return self.flywheel.drag_factor() * jpow(
                (self.recovery_angle + self.drive_angle) / self.cycle_time, 3.0
            )
        return self.cycle_power_w

    # Results, as ORM's Rower.js gives them (None: not known)

    def stroke_state(self) -> str:
        return self.state

    def total_strokes(self) -> int:
        """Strokes since the start (ORM counts from stroke 0; this is that count plus one)."""
        return self.strokes + 1

    def moving_time(self) -> float:
        return self.flywheel.spinning_time()

    def total_work(self) -> float:
        return self.flywheel.total_work()

    def drive_last_start_time(self) -> float:
        return self.drive_start_time

    def total_distance(self) -> float:
        return jmax(self.preliminary_distance, self.distance)

    def cycle_duration(self) -> float | None:
        return _known(self.cycle_time) if self._cycle_valid() else None

    def cycle_distance(self) -> float | None:
        return _known(self.drive_distance + self.recovery_distance) if self._cycle_valid() else None

    def cycle_linear_velocity(self) -> float | None:
        return _known(self.cycle_velocity) if self._cycle_valid() else None

    def cycle_power(self) -> float | None:
        return _known(self.cycle_power_w) if self._cycle_valid() else None

    def _drive_valid(self) -> bool:
        return self.drive_time >= self.s["minimumDriveTime"]

    def drive_duration(self) -> float | None:
        return self.drive_time if self._drive_valid() else None

    def drive_linear_distance(self) -> float | None:
        return self.drive_distance if self._drive_valid() else None

    def drive_length(self) -> float | None:
        return self.drive_length_m if self._drive_valid() else None

    def drive_flywheel_work(self) -> float | None:
        return _known(self.drive_work) if self._drive_valid() else None

    def drive_average_handle_force(self) -> float | None:
        return self.handle_force.average() if self._drive_valid() else None

    def drive_peak_handle_force(self) -> float | None:
        return self.handle_force.peak() if self._drive_valid() else None

    def drive_handle_force_curve(self) -> list[float] | None:
        return self.handle_force.curve() if self._drive_valid() else None

    def recovery_duration(self) -> float | None:
        return self.recovery_time if self.recovery_time >= self.s["minimumRecoveryTime"] else None

    def recovery_drag_factor(self) -> float | None:
        return self.flywheel.drag_factor() * 1000000 if self.flywheel.drag_factor_is_reliable() else None

    def instant_handle_power(self) -> float:
        if self.state == DRIVE:
            return self.flywheel.torque() * self.flywheel.angular_velocity()
        return 0.0

    def pause_moving(self) -> None:
        self.flywheel.maintain_state_only()
        self.state = WAITING

    def stop_moving(self) -> None:
        self.flywheel.maintain_state_only()
        self.state = STOPPED

    def allow_movement(self) -> None:
        if self.state == STOPPED:
            self.state = WAITING

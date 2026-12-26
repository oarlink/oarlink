# SPDX-License-Identifier: GPL-3.0-only
"""Optional seat sensor: a Quiske pod (an MbientLab MetaWear board) on the seat.

The pod sends its accelerometer about 100 times a second over Bluetooth; the coach wants the
seat's position (seat.py's lidar gives it in cm). PodTrack turns the one into the other:

- the pod's x axis runs along the rails (Pi test of 13 December 2026: spread 0.24 g while
  rowing, y and z about 0.04);
- the seat is still at the back while the rower is parked, and comes back to the same place.
  Between two such rests the speed is zero at both ends and so is the distance moved; integrating
  the acceleration twice, a bias that changes linearly over the stroke (the tilt of the pod, the
  sensor's offset) is fitted so both hold. On the 13 December recording (8 minutes, 131 strokes)
  129 strokes got positions, with 67.8 to 71.7 cm of seat travel (10th to 90th percentile);
- whether the seat is still: the acceleration steady for QUIET_N samples and at the level it reads
  at rest (gravity along the rails, as the pod is tilted), so a steady push in the recovery isn't
  taken for a rest;
- a stroke's positions are known once the seat is still again after it, a few tenths of a second
  after legs flat: before the coach asks for them (phases.py works a stroke out about 0.4 s after
  the finish);
- the pod sends no time stamps: samples are timed on arrival, and a burst that arrives at once
  after a delay is spread back at the sampling interval. Missing samples (seen up to 0.43 s while
  rowing) are filled in by a straight line up to GAP_FILL_S; a longer gap loses that stroke;
- rowing on without a rest at the back (a high stroke rate): from the end of one drive to the end
  of the next, speed and place are the same at both ends, so the acceleration averages to zero
  over that cycle and its mean is the bias; the starting speed is what brings the seat back.
  Until the next cycle is known, the positions are carried on from the last (PROVISIONAL_S);
- a slide forward at an even speed reads the same as a rest, so between two rests at the back there
  must be a drive (_really_rests), and a seat that shakes is rolling (ROLLING_MG);
- the rower may also pause at the front for a second or more (a drill): a movement from one end to
  the other is worked out with the speed zero at both ends only, and the faster of two such
  movements is the drive, which tells front from back;
- the pod's readings come a little later than the lidar's (the Bluetooth connection interval);
  how much is to be measured with both on the seat [Niet geverifieerd].

The readings go into the same buffer as the lidar's (seq, monotonic time, cm, strength), cm
growing towards the front as the lidar's do, so phases.py, the seat file and the coach use them
unchanged. The positions are relative: the back stop is BACK_CM.

The pod: the coach setting seat_sensor = "pod"; the first board advertising the MetaWear service
is taken, or the one in seat_pod_address. It takes one connection at a time, so the Quiske app
must not be connected to it, but to the copy of the pod (outputs/pod_copy.py, outputs.seat_pod_copy): then the
app's writes go to the pod and the pod's notifications to the app, and while the app is attached it
drives the pod and Oarlink reads its accelerometer along, at the rate and range the app set (taken
from the app's data config command; above 100 Hz every n-th sample is used, below it none).
The pod is always on and runs on a battery, so it is connected only while rowing:
the first drive wakes it (the first stroke or two have no seat readings while it connects), and
IDLE_S without a drive turns the accelerometer off and drops the connection. At start Oarlink only
listens for the pod's advertising (LOOK_S), which costs the pod nothing, to tell whether it is there.
The command numbers are those of MbientLab's MetaWear C++ SDK (accelerometer module 0x03 on a
BMI160: power mode 0x01, data interrupt 0x02, data config 0x03, data 0x04), the settings those of
Bosch's BMI160 datasheet; the code is Oarlink's own, none of it from the SDK. They set the
accelerometer for this connection only and nothing is written to the pod's flash.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import statistics
import struct
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import known_devices, raw_capture
from .seat import SeatWriter
from .waiting import within

log = logging.getLogger(__name__)

SERVICE = "326a9000-85cb-9195-d9dd-464cfbbae75a"
COMMAND = "326a9001-85cb-9195-d9dd-464cfbbae75a"
NOTIFY = "326a9006-85cb-9195-d9dd-464cfbbae75a"
ACC = 0x03
ODR_100HZ_NORMAL = 0x28  # BMI160 ACC_CONF: 100 Hz, normal bandwidth
RANGE_4G = 0x05
LSB_PER_G = 8192.0  # at +-4 g
START = (
    bytes([ACC, 0x03, ODR_100HZ_NORMAL, RANGE_4G]),  # data config
    bytes([ACC, 0x04, 0x01]),  # subscribe to the data
    bytes([ACC, 0x02, 0x01, 0x00]),  # enable the data interrupt
    bytes([ACC, 0x01, 0x01]),  # power on
)
STOP = (bytes([ACC, 0x01, 0x00]), bytes([ACC, 0x02, 0x00, 0x01]), bytes([ACC, 0x04, 0x00]))

DT = 0.01  # s between samples (100 Hz)
LOOK_S = 30.0  # s to listen for the pod at start
IDLE_S = 120.0  # s without a drive: the rower has stopped, let the pod rest (coach.NEW_SESSION_S)
G_CMS2 = 980.665
QUIET_N = 25  # samples (0.25 s) ...
QUIET_RANGE_G = 0.06  # ... within this of each other: the seat is still
REST_LEVEL_G = 0.03  # ... and this close to what the pod reads at rest (gravity along x, as tilted):
#                      a steady push in the recovery is not a rest
# A seat that rolls shakes, one that stands still doesn't: the spread of each sample against its two
# neighbours was 17-55 mg in the slides forward of 22 Dec 2026 and 1-4 mg parked.
ROLLING_MG = 10.0  # shaking more than this is not a rest, whatever the level
FRONT_LEVEL_G = 0.1  # at the front the pod may read this much differently at rest (0.05 g on 22 Dec: a
#                      pause of 3 s there went unseen); such a rest must be ...
FRONT_N, FRONT_RANGE_G, FRONT_MG = 50, 0.04, 4.0  # ... this long (samples), this even, shaking this little
DRIVE_G = 0.35  # the drive's start pulls at least this hard (13 Dec: 0.5 to 0.8 g)
SLOW_G = 0.12  # ... and the seat slows towards the back stop at least this hard after it
MARK_WINDOW_S = 1.0  # that slowing comes within this of the drive's start
MARK_AFTER_S = 0.15  # a mark is taken once this much has come after its window
MIN_CYCLE_S = 1.2  # strokes come at most 50 a minute
PROVISIONAL_S = 1.0
PAUSE_S = 1.0  # still this long without a drive since the last rest: a pause, at the front say. Shorter:
#                it is the slide forward: at an even speed the pod reads what it reads at rest
#                (22 Dec 2026: today's rows with the slide 1.6 times as long lost nearly every stroke)
SHUFFLE_CMS = 8.0  # a shuffle while parked: hardly moved, and no faster than this by the reckoning
REST_LEARN = 0.2  # how fast the rest level follows the rests
LEARN_S = 1.0  # ... in the first part of a rest after a drive, that is at the back with the rower on the
# seat. A long stop taught it the level at the front or without the rower, 0.03 to 0.06 g off, after which
# hardly a rest was known again: half of a row's strokes went untimed (23 Dec 2026).
RELEARN_STROKES = 3  # this many drives in a row ending in a stop at another level, the same: that is the
RELEARN_G = 0.015  # ... rest level (each within this of the one before)
RELEARN_N = 40  # samples (0.4 s) such a stop lasts: an even part of the drive or the slide is shorter
GAP_FILL_S = 0.5  # missing samples up to this long are filled in by a straight line
# A weak signal loses samples all over the stroke, in holes too short for GAP_FILL_S. On 26 Dec 2026, at
# -89 to -94 dBm, a third was missing and the strokes worked out went 95 cm and more, where the lidar beside
# it saw 65: more missing than this and there is no position rather than a wrong one.
MAX_MISSING = 0.2  # (0.15 also threw away a sixth of the strokes of a good row, 25 Dec)
MAX_SEGMENT_S = 8.0  # longer from rest to rest: not a stroke
MIN_TRAVEL_CM, MAX_TRAVEL_CM = 5.0, 110.0
TOPS_N, TOPS_MIN = 9, 3  # strokes whose top in front gives the place of a pause there; at least this many
ROUND_TRIP = 0.15  # a movement whose top speed one way is below this share of the other went one way
WRONG_WAY = 0.25  # a stroke may go this share of its travel the wrong way (noise), no more
BACK_CM = 30.0  # where the back stop is put (the lidar's readings are whole cm above 0)
STRENGTH = 1000  # "signal strength" of a pod reading: always good (seat.good)
BUFFER_READINGS = 90_000
POD_SAMPLES_KEEP = 30  # newest <id>.pod.csv files kept (~2.3 MB per 30 min each)
RETRY_S = 5.0
SHARE_S = 30.0  # over how long the share of the samples that arrive is counted
WEAK_SHARE = 0.85  # fewer than this arrive: many strokes get no position (MAX_MISSING)


DATA, PACKED = 0x04, 0x1C  # one sample (x, y, z), or three in one message
RANGE_LSB = {0x03: 16384.0, 0x05: 8192.0, 0x08: 4096.0, 0x0C: 2048.0}  # BMI160 ACC_RANGE: LSB per g
ODR_100HZ = 0x08  # BMI160 ACC_CONF's low nibble: 100 Hz; each step up doubles the rate


def parse(data: bytes, lsb_per_g: float = LSB_PER_G) -> float | None:
    """The x acceleration (g) in an accelerometer data message, else None."""
    if len(data) < 8 or data[0] != ACC or data[1] != DATA:
        return None
    return float(struct.unpack_from("<h", data, 2)[0]) / lsb_per_g


def parse_all(data: bytes, lsb_per_g: float = LSB_PER_G) -> list[float]:
    """The x accelerations (g) in a data message, one sample or three packed; else none."""
    if len(data) < 2 or data[0] != ACC:
        return []
    if data[1] == DATA and len(data) >= 8:
        return [float(struct.unpack_from("<h", data, 2)[0]) / lsb_per_g]
    if data[1] == PACKED and len(data) >= 20:
        return [float(struct.unpack_from("<h", data, 2 + 6 * k)[0]) / lsb_per_g for k in range(3)]
    return []


def app_config(data: bytes) -> tuple[float, int] | None:
    """(LSB per g, keep every n-th sample for 100 Hz; 0: below 100 Hz) from the accelerometer's
    data config command, as the app writes it; else None."""
    if len(data) < 4 or data[0] != ACC or data[1] != 0x03:
        return None
    lsb = RANGE_LSB.get(data[3] & 0x0F)
    if lsb is None:
        return None
    odr = data[2] & 0x0F
    return lsb, (2 ** (odr - ODR_100HZ) if odr >= ODR_100HZ else 0)


def _integrate(acc: list[float]) -> tuple[list[float], list[float]]:
    v, x = [0.0], [0.0]
    for k in range(1, len(acc)):
        v.append(v[-1] + (acc[k - 1] + acc[k]) / 2 * DT)
        x.append(x[-1] + (v[-2] + v[-1]) / 2 * DT)
    return v, x


def shaking_mg(gs: list[float]) -> float:
    """How much the samples jump about (mg): each against the mean of its two neighbours."""
    d = [gs[i] - (gs[i - 1] + gs[i + 1]) / 2 for i in range(1, len(gs) - 1)]
    return 1000 * statistics.pstdev(d) if d else 0.0


def one_way_positions(acc_g: list[float]) -> tuple[list[float], list[float]]:
    """(position cm, speed cm/s) with the speed zero at both ends; the acceleration without gravity,
    so only a bias growing linearly over the movement is fitted (the end position is free)."""
    a = [g * G_CMS2 for g in acc_g]
    v0, x0 = _integrate(a)
    v2, x2 = _integrate([k * DT for k in range(len(a))])
    c1 = v0[-1] / v2[-1] if v2[-1] else 0.0
    return [x0[k] - c1 * x2[k] for k in range(len(a))], [v0[k] - c1 * v2[k] for k in range(len(a))]


def stroke_positions(acc_g: list[float]) -> tuple[list[float], list[float]] | None:
    """(position cm, speed cm/s) for evenly spaced samples from one rest to the next, with the speed
    and the distance moved both zero at the end; None if the solution can't be a seat's movement."""
    n = len(acc_g)
    if n < 20:
        return None
    a = [g * G_CMS2 for g in acc_g]
    v0, x0 = _integrate(a)
    v1, x1 = _integrate([1.0] * n)
    v2, x2 = _integrate([k * DT for k in range(n)])
    det = v1[-1] * x2[-1] - v2[-1] * x1[-1]
    if not det:
        return None
    c0 = (v0[-1] * x2[-1] - v2[-1] * x0[-1]) / det
    c1 = (v1[-1] * x0[-1] - x1[-1] * v0[-1]) / det
    x = [x0[k] - c0 * x1[k] - c1 * x2[k] for k in range(n)]
    v = [v0[k] - c0 * v1[k] - c1 * v2[k] for k in range(n)]
    return x, v


def fitted(acc_g: list[float], start: float, end: float, end_speed: float = 0.0) -> list[float]:
    """Places (cm) from still at `start` to `end` with the speed there known too: the bias in the
    acceleration, growing linearly, is what makes them hold."""
    n = len(acc_g)
    v0, x0 = _integrate([g * G_CMS2 for g in acc_g])
    v1, x1 = _integrate([1.0] * n)
    v2, x2 = _integrate([k * DT for k in range(n)])
    det = v1[-1] * x2[-1] - v2[-1] * x1[-1]
    dv, dx = v0[-1] - end_speed, x0[-1] - (end - start)
    c0 = (dv * x2[-1] - v2[-1] * dx) / det
    c1 = (v1[-1] * dx - x1[-1] * dv) / det
    return [start + x0[k] - c0 * x1[k] - c1 * x2[k] for k in range(n)]


class PodTrack:
    """Accelerometer samples in (arrival time, x in g); seat readings out (time, cm)."""

    def __init__(self, emit: Callable[[float, float], None]) -> None:
        self.emit = emit
        self.raw: list[tuple[float, float]] = []  # since the last rest (with its last sample first)
        self.resting = False
        self.position: float | None = None  # cm where the seat rests now; None: not known yet
        self.last_t: float | None = None  # last reading emitted
        self.strokes = 0
        self.lost = 0  # movements that couldn't be turned into positions
        self.why: dict[str, int] = {}  # ... and why
        self.rest_level: float | None = None  # x (g) at rest: gravity along the rails
        self._learn_until: float | None = None  # this rest follows a drive: it teaches the level until then
        self._drive_new = False  # a drive's pull since the last stop looked at for _elsewhere
        self._elsewhere: list[float] = []  # the level of stops after a drive that aren't at the rest level
        self.forward: float | None = None  # the sign of x towards the front, learnt from the strokes
        self._pending: tuple[list[float], list[float], float] | None = (
            None  # a one-way move, direction unknown
        )
        # Rowing on without rests: the end of the last cycle worked out (time, cm, cm/s towards
        # the front, the acceleration's mean in g), to carry the positions on from until the next
        self._cycle: tuple[float, float, float, float] | None = None
        self._drive_seen = False  # a drive's pull since the last rest
        self._level_here: float | None = None  # what the pod read at a rest in front, if differently
        self._still_from: float | None = None  # looking still since, while not (yet) taken for a rest
        self._cycle_cm = BACK_CM  # the place at that end (_cycle's own place moves on with _provisional)
        self._tops: deque[float] = deque(maxlen=TOPS_N)  # how far to the front the last strokes went

    def restart(self) -> None:
        """The pod was connected again: what it read before may be of another place or tilt."""
        self.raw, self.resting, self.position = [], False, None
        self.rest_level, self._learn_until, self._elsewhere = None, None, []
        self._pending = self._cycle = self._level_here = self._still_from = None
        self._drive_seen = self._drive_new = False
        self._tops.clear()
        self._cycle_cm, self.last_t = BACK_CM, None  # (which way it is mounted, forward, stays)

    def _stopped_elsewhere(self, level: float) -> bool:
        """A stop after a drive at another level than the rest's: the same one a few strokes running is
        the rest level itself. True once it is taken."""
        lately = [g for _, g in self.raw[-RELEARN_N:]]
        if not self._drive_new or len(lately) < RELEARN_N or max(lately) - min(lately) >= QUIET_RANGE_G:
            return False
        self._drive_new = False
        if self._elsewhere and abs(level - self._elsewhere[-1]) > RELEARN_G:
            self._elsewhere = []
        self._elsewhere.append(level)
        if len(self._elsewhere) < RELEARN_STROKES:
            return False
        self.rest_level = sum(self._elsewhere) / len(self._elsewhere)
        self._elsewhere = []
        return True

    def feed(self, t: float, x_g: float) -> None:
        self.raw.append((t, x_g))
        recent = [g for _, g in self.raw[-QUIET_N:]]
        off = 0.0  # how far from what the pod reads at rest at the back
        quiet = len(recent) == QUIET_N and max(recent) - min(recent) < QUIET_RANGE_G
        if quiet:
            level = sum(recent) / QUIET_N
            shaking = shaking_mg(recent)
            off = 0.0 if self.rest_level is None else abs(level - self.rest_level)
            if off > REST_LEVEL_G and shaking <= ROLLING_MG and self._stopped_elsewhere(level):
                off = 0.0
            if shaking > ROLLING_MG or (off > REST_LEVEL_G and not self._still_in_front(off)):
                quiet = False
            elif self.rest_level is None:
                self.rest_level = level
            elif off <= REST_LEVEL_G:
                self._elsewhere = []
                if self.resting and self._learn_until is not None and t < self._learn_until:
                    self.rest_level += REST_LEARN * (level - self.rest_level) / QUIET_N
        if self.resting:
            if quiet:
                self._rest_to(t)
                self.raw = self.raw[-QUIET_N:]
            else:
                self.resting = False
            return
        if self.rest_level is None:
            self._drive_seen = True  # nothing to compare with yet
        else:
            pull = self.rest_level - x_g  # towards the back; which way that is may not be known yet
            if (abs(pull) if self.forward is None else pull * self.forward) >= DRIVE_G:
                self._drive_seen = self._drive_new = True
        if quiet and not self._really_rests(t, PAUSE_S if off <= REST_LEVEL_G else PAUSE_S - FRONT_N * DT):
            quiet = False
        elif not quiet:
            self._still_from = None
        if quiet:
            if not self._front_pause(level if off > REST_LEVEL_G else None):
                self._movement()
            self.resting = True
            self._level_here = level if off > REST_LEVEL_G else None
            self._learn_until = t + LEARN_S if self._drive_seen else None
            self._drive_seen, self._still_from = False, None
            self.raw = self.raw[-QUIET_N:]
            self._rest_to(t)
            return
        self._provisional(t, x_g)
        self._cycles()
        if self.raw[-1][0] - self.raw[0][0] > MAX_SEGMENT_S + 2:
            self.raw = self.raw[-QUIET_N:]  # moving on and on: not strokes; wait for a rest
            self._cycle = None
            self._lose("moving too long")

    def _still_in_front(self, off: float) -> bool:
        """At another level than at the back, but so even and for so long that the seat stands still."""
        recent = [g for _, g in self.raw[-FRONT_N:]]
        if self.resting:  # already taken for a rest there: the samples kept are fewer
            recent = recent[-QUIET_N:]
        return (
            off <= FRONT_LEVEL_G
            and len(recent) >= (QUIET_N if self.resting else FRONT_N)
            and max(recent) - min(recent) < FRONT_RANGE_G
            and shaking_mg(recent) < FRONT_MG
        )

    def _really_rests(self, t: float, pause_s: float) -> bool:
        """Still, or sliding forward at an even speed? Between two rests at the back there is a drive;
        without one it is a rest only if the seat has hardly moved, or stays still for PAUSE_S."""
        if self._drive_seen or self._cycle is not None:
            return True
        if self._still_from is None:
            self._still_from = t
            v = x = 0.0
            level = self.rest_level or 0.0
            for (t0, _), (t1, g) in itertools.pairwise(self.raw):
                v += (g - level) * G_CMS2 * (t1 - t0)
                x += v * (t1 - t0)
            if abs(x) < MIN_TRAVEL_CM and abs(v) < SHUFFLE_CMS:
                return True  # a shuffle while parked
        return t - self._still_from >= pause_s

    def _rest_to(self, t: float) -> None:
        if self.position is None:
            self.last_t = t
            return
        start = self.last_t if self.last_t is not None else t - DT
        if t - start > GAP_FILL_S:
            start = t - DT
        k = start + DT
        while k <= t + 1e-9:
            self._out(k, self.position)
            k += DT

    def _out(self, t: float, cm: float) -> None:
        if self.last_t is not None and t <= self.last_t:
            return
        self.last_t = t
        self.emit(t, cm)

    def _even(self, raw: list[tuple[float, float]]) -> tuple[list[float], list[float]] | None:
        """The samples every DT: a late burst spread back at the sample interval, missing samples
        filled in by a straight line; None for a gap longer than GAP_FILL_S, or too many missing."""
        times = [t for t, _ in raw]
        if len(times) < (1 - MAX_MISSING) * (times[-1] - times[0]) / DT:
            return None
        for i in range(len(times) - 2, -1, -1):
            times[i] = min(times[i], times[i + 1] - DT)
        gs = [g for _, g in raw]
        if len(times) < 2 or any(b - a > GAP_FILL_S for a, b in itertools.pairwise(times)):
            return None
        grid, acc, j = [], [], 0
        t = times[0]
        while t <= times[-1] + 1e-9:
            while j + 1 < len(times) - 1 and times[j + 1] < t:
                j += 1
            a, b = times[j], times[j + 1]
            f = (t - a) / (b - a) if b > a else 0.0
            grid.append(t)
            acc.append(gs[j] + (gs[j + 1] - gs[j]) * min(max(f, 0.0), 1.0))
            t += DT
        return grid, acc

    def _front_pause(self, level: float | None) -> bool:
        """A movement to or from a pause at the front, told by what the pod reads there (`level`; None:
        this rest is at the back). The bias is another one at each end, so worked out from one end the
        seat came to stand anywhere, and the next 2 or 3 strokes were lost (23 Dec 2026). But both
        ends are known: the back stop, and where the strokes before it turned. False: not such a
        movement, or it can't be worked out this way."""
        here, forward = self._level_here, self.forward
        if (level is None and here is None) or forward is None or len(self._tops) < TOPS_MIN:
            return False
        if self.rest_level is None or self._cycle is not None:
            return False  # rowed on without rests: the cycle's own end is too rough to start from
        if self.raw[-1][0] - self.raw[0][0] > MAX_SEGMENT_S:
            return False
        front = statistics.median(self._tops)
        if level is not None and here is not None:
            if self._drive_seen:
                return False
            self.position, self._pending = front, None  # rocking in front
            return True
        raw = self.raw
        if level is not None:  # it stood still from here on: a long stop would blur the way there
            last = len(raw) - 1
            while last > 0 and abs(raw[last][1] - level) < REST_LEVEL_G:
                last -= 1
            raw = raw[: last + 2]
        even = self._even(raw)
        if even is None or len(even[0]) < 20:
            return False
        grid, acc = even
        dyn = [forward * (g - self.rest_level) for g in acc]
        if level is None:
            xs = self._back_between(fitted(dyn, front, BACK_CM), front)
        else:
            xs = fitted(dyn, BACK_CM, front)
        room = WRONG_WAY * (front - BACK_CM)
        if min(xs) < BACK_CM - room or max(xs) > front + room:
            return False
        for t, cm in zip(grid, xs, strict=True):
            self._out(t, cm)
        self._pending = None
        self.position = front if level is not None else BACK_CM
        if level is None:
            self.strokes += 1
        else:  # ... and still there since
            t = grid[-1] + DT
            while t <= self.raw[-1][0] + 1e-9:
                self._out(t, front)
                t += DT
        return True

    @staticmethod
    def _back_between(xs: list[float], front: float) -> list[float]:
        """Rowed on after the pause: the seat was at the back stop between the drives too. That one
        place put right (it came out some 10 cm off), the rest in proportion."""
        half = (front + BACK_CM) / 2
        away = next((k for k, x in enumerate(xs) if x < half), len(xs))
        again = next((k for k in range(away, len(xs)) if xs[k] > half), None)
        if again is None:
            return xs
        low = min(range(away, again), key=lambda k: xs[k])
        off, end = xs[low] - BACK_CM, len(xs) - 1
        return [x - off * (k / low if k <= low else (end - k) / (end - low)) for k, x in enumerate(xs)]

    def _movement(self) -> None:
        """The samples from the last rest to this one: positions, if they make a stroke."""
        if self._cycle is not None:  # strokes without rests until now: the last one ends here
            self._last_cycle()
            return
        if self.raw[-1][0] - self.raw[0][0] > MAX_SEGMENT_S:
            self._lose("too long")
            return
        even = self._even(self.raw)
        if even is None:
            self._lose("gap")
            return
        grid, acc = even
        if self.rest_level is None:
            self._lose("no rest yet")
            return
        dyn = [g - self.rest_level for g in acc]  # without gravity: the seat's own acceleration
        # one way: from what the pod read where it started (at the front a little different)
        start = self.rest_level if self._level_here is None else self._level_here
        x1, v1 = one_way_positions([g - start for g in acc])
        travel1 = max(x1) - min(x1)
        if travel1 < MIN_TRAVEL_CM:  # a shuffle while parked: still there
            for t in grid:
                if self.position is not None:
                    self._out(t, self.position)
            return
        out, back_again = max(v1), -min(v1)
        if min(out, back_again) < ROUND_TRIP * max(out, back_again):  # one way only
            self._one_way(grid, x1, max(out, back_again))
            return
        self._pending = None
        solved = stroke_positions(dyn)
        if solved is None:
            self._lose("no solution")
            return
        x, v = solved
        # The drive is the faster of the two movements: it goes to the back.
        drive_sign = 1.0 if max(v) > -min(v) else -1.0
        back = [-drive_sign * p for p in x]  # cm towards the front from where the stroke began
        hi, lo = max(back), min(back)
        travel = hi - lo
        if travel > MAX_TRAVEL_CM:
            self._lose("travel")
            return
        if hi > -lo:  # from a rest at the back, out to the front and back again
            if lo < -WRONG_WAY * travel:
                self._lose("wrong way")
                return
            base = BACK_CM
            self._tops.append(BACK_CM + hi)
        else:  # from a rest at the front (a pause at the catch), back and out again
            if hi > WRONG_WAY * travel:
                self._lose("wrong way")
                return
            base = BACK_CM - lo
        for t, p in zip(grid, back, strict=True):
            self._out(t, base + p)
        self.position = base
        self.forward = -drive_sign
        self.strokes += 1

    def _last_cycle(self) -> None:
        """The stroke from the last cycle's end to this rest at the back: it has no next drive to
        close it, so it is closed here: from the cycle's end place to the rest, still at the back
        stop. Before 21 Dec 2026 this stroke was dropped: a gap of about 1.8 s each time the rower
        paused at the back after strokes without a rest."""
        assert self._cycle is not None
        t0, _cm, _v, _mean = self._cycle
        cm = self._cycle_cm
        self._cycle = None
        self.position = BACK_CM
        forward = self.forward
        moving = [(t, g) for t, g in self.raw if t >= t0]
        even = self._even(moving) if len(moving) > 2 else None
        if even is None or forward is None:
            if even is None and len(moving) > 2:
                self._lose("gap")
            return
        grid, acc = even
        n = len(acc)
        if n < 2 or (n - 1) * DT > MAX_SEGMENT_S:
            self._lose("too long")
            return
        if (n - 1) * DT < MIN_CYCLE_S:
            # Too short for a stroke: the drive had ended, the seat only came to rest at the back
            # (22 Dec 2026: counted as a lost stroke before)
            for k, t in enumerate(grid):
                self._out(t, cm + (BACK_CM - cm) * k / (n - 1))
            return
        # Two unknowns, the starting speed and the acceleration's bias, from the two things known
        # at the end: still, and at the back stop. (The cycle's own end speed is too rough.)
        f, duration = forward * G_CMS2, (n - 1) * DT
        v_rel, x_rel = _integrate([f * g for g in acc])  # with no bias and no starting speed
        bias = (BACK_CM - cm + v_rel[-1] * duration - x_rel[-1]) / (f * duration**2 / 2)
        v0 = f * bias * duration - v_rel[-1]
        xs = [cm + v0 * k * DT + x_rel[k] - f * bias * (k * DT) ** 2 / 2 for k in range(n)]
        travel = max(xs) - min(xs)
        if not MIN_TRAVEL_CM <= travel <= MAX_TRAVEL_CM or min(xs) < BACK_CM - MIN_TRAVEL_CM:
            self._lose("travel")
            return
        for t, p in zip(grid, xs, strict=True):
            self._out(t, p)
        self.strokes += 1

    def _one_way(self, grid: list[float], x: list[float], speed: float) -> None:
        """From a rest at one end to a rest at the other (a pause at the front). Which way is
        forward is known from the strokes before it, or else from the next movement: of the two,
        the faster is the drive."""
        if self.forward is not None:
            # Towards the back is a drive, and a drive ends at the back stop, wherever the seat was
            # thought to be: a slow slide forward can start so gently that it looks like the rest
            to_back = self.forward * x[-1] < 0
            if to_back and (
                self.position is None or self.position + self.forward * x[-1] < BACK_CM - MIN_TRAVEL_CM
            ):
                self.position = BACK_CM + abs(x[-1])
            elif self.position is None:
                self.position = BACK_CM
        if self.forward is None or self.position is None:
            pending, self._pending = self._pending, (grid, x, speed)
            if pending is None:
                return
            g0, x0, s0 = pending
            travel = max(abs(x0[-1]), abs(x[-1]))
            if x0[-1] * x[-1] >= 0 or abs(x0[-1] + x[-1]) > WRONG_WAY * 2 * travel:
                self._lose("one way, not a stroke")
                self._pending = (grid, x, speed)
                return
            drive_end = x[-1] if speed > s0 else x0[-1]
            self.forward = -1.0 if drive_end > 0 else 1.0
            self.position = BACK_CM if self.forward * x0[-1] > 0 else BACK_CM + abs(x0[-1])
            self._pending = None
            self._one_way(g0, x0, s0)
        cms = [self.position + self.forward * p for p in x]
        if (
            not BACK_CM - MIN_TRAVEL_CM <= cms[-1] <= BACK_CM + MAX_TRAVEL_CM
            or min(cms) < BACK_CM - MIN_TRAVEL_CM
        ):
            self._lose("one way, out of range")
            return
        for t, cm in zip(grid, cms, strict=True):
            self._out(t, cm)
        self.position = cms[-1]
        if self.position > BACK_CM + MIN_TRAVEL_CM:
            return  # out to the front: the stroke is counted when the seat is back
        self.position = BACK_CM  # back at the back stop: the drift of the way there is not kept
        self.strokes += 1

    def _marks(self) -> list[int]:
        """Indexes in raw of the moment each drive ends: the strongest pull the other way after
        the drive's start (the seat slowing towards the back stop), once all of it has come."""
        if len(self.raw) < 50:
            return []
        n = len(self.raw)
        level = self.rest_level if self.rest_level is not None else sum(g for _, g in self.raw) / n
        dyn = [g - level for _, g in self.raw]
        times = [t for t, _ in self.raw]
        now = times[-1]
        marks: list[int] = []
        i = 0
        while i < n:
            if abs(dyn[i]) < DRIVE_G:
                i += 1
                continue
            sign = 1.0 if dyn[i] > 0 else -1.0
            if self.forward is not None and sign != -self.forward:  # not a pull towards the back
                i += 1
                continue
            j = i
            while j < n and times[j] - times[i] < 0.15:  # the drive's start: its strongest sample
                if dyn[j] * sign > dyn[i] * sign:
                    i = j
                j += 1
            if now - times[i] < MARK_WINDOW_S + MARK_AFTER_S:
                break
            after = [k for k in range(i + 1, n) if 0.1 <= times[k] - times[i] <= MARK_WINDOW_S]
            if after:
                end = max(after, key=lambda k: -dyn[k] * sign)
                if -dyn[end] * sign >= SLOW_G:
                    marks.append(end)
                i = after[-1] + 1
            else:
                i += 1
            while i < n and marks and times[i] - times[marks[-1]] < MIN_CYCLE_S - MARK_WINDOW_S:
                i += 1
        return marks

    def _cycles(self) -> None:
        """Strokes without a rest between them: from the end of one drive to the end of the next,
        the seat's speed and place are the same at both ends, so the acceleration averages to zero
        over the cycle (its mean is gravity and the sensor's offset) and the starting speed is what
        brings the seat back to where it started."""
        marks = self._marks()
        if self._cycle is not None and (not marks or marks[0] > 0):
            marks.insert(0, 0)  # raw begins where the last cycle ended
        if len(marks) < 2:
            return
        a, b = marks[0], marks[1]
        lead = self.raw[: a + 1] if self._cycle is None and self.position is not None and a > 1 else None
        even = self._even(self.raw[a : b + 1])
        self.raw = self.raw[b:]
        if even is None:
            self._cycle = None
            self._lose("gap")
            return
        grid, acc = even
        n = len(acc)
        duration = (n - 1) * DT
        if not MIN_CYCLE_S <= duration <= MAX_SEGMENT_S:
            self._cycle = None
            self._lose("cycle length")
            return
        mean = sum(acc) / n
        v_rel, x_rel = _integrate([(g - mean) * G_CMS2 for g in acc])
        v0 = -x_rel[-1] / duration
        x = [x_rel[k] + v0 * k * DT for k in range(n)]
        v = [v_rel[k] + v0 for k in range(n)]
        # The drive is the faster way: towards the back
        forward = self.forward if self.forward is not None else (-1.0 if max(v) > -min(v) else 1.0)
        pos = [forward * p for p in x]
        lo = min(pos)
        travel = max(pos) - lo
        if not MIN_TRAVEL_CM <= travel <= MAX_TRAVEL_CM:
            self._cycle = None
            self._lose("travel")
            return
        if lead is not None and self.position is not None:
            self._from_rest(lead, self.position, BACK_CM + pos[0] - lo, forward * v[0], forward)
        for t, p in zip(grid, pos, strict=True):
            self._out(t, BACK_CM + p - lo)
        self.forward = forward
        self._tops.append(BACK_CM + travel)
        self._cycle_cm = BACK_CM + pos[-1] - lo
        self._cycle = (grid[-1], self._cycle_cm, forward * v[-1], mean)
        self.position = None
        self.strokes += 1
        # The samples that came after this cycle's end while it was being worked out (its mark is
        # known only some tenths of a second later): carried on from it now, or they never got a
        # position (21 Dec 2026: a gap of about 0.4 s every stroke rowed without a rest at the back)
        for t, g in self.raw[1:]:
            self._provisional(t, g)

    def _from_rest(
        self, raw: list[tuple[float, float]], start: float, end: float, speed: float, forward: float
    ) -> None:
        """The stroke between a rest and the first cycle rowed on from it: still at `start`, and at
        `end` with the cycle's own speed, so the bias (growing linearly) that makes both hold is
        fitted. Before 22 Dec 2026 this stroke was dropped: a gap of about 1.7 s."""
        even = self._even(raw)
        if even is None or self.rest_level is None:
            return
        grid, acc = even
        n = len(acc)
        if n < 20 or (n - 1) * DT > MAX_SEGMENT_S:
            return
        xs = fitted([forward * (g - self.rest_level) for g in acc], start, end, speed)
        travel = max(xs) - min(xs)
        if not MIN_TRAVEL_CM <= travel <= MAX_TRAVEL_CM or min(xs) < BACK_CM - WRONG_WAY * travel:
            return
        for t, p in zip(grid, xs, strict=True):
            self._out(t, p)
        self.strokes += 1

    def _provisional(self, t: float, x_g: float) -> None:
        """After a cycle, positions carried on from its end until the next is worked out (for at
        most PROVISIONAL_S): the coach asks for the stroke's end before the next cycle is known."""
        if self._cycle is None or self.forward is None:
            return
        t0, cm, v, mean = self._cycle
        if t - t0 > PROVISIONAL_S or t <= t0:
            return
        last = self.last_t if self.last_t is not None else t0
        step = t - last
        if not 0 < step <= GAP_FILL_S:
            return
        v += self.forward * (x_g - mean) * G_CMS2 * step
        cm += v * step
        if not BACK_CM - 5 * MIN_TRAVEL_CM <= cm <= BACK_CM + MAX_TRAVEL_CM:
            return  # run away (samples missing): nothing more until the next cycle
        self._cycle = (t0, cm, v, mean)
        self._out(t, cm)

    def _lose(self, why: str) -> None:
        self._pending = None
        self.lost += 1
        self.why[why] = self.why.get(why, 0) + 1
        self.position = None


class PodSamples:
    """The accelerometer samples as PodTrack got them (seq, arrival time, x in g), for
    PodSamplesWriter: with them a session's seat positions can be worked out again, and the
    radio's gaps told from the tracking's (21 Dec 2026, open point on the pod's gaps)."""

    def __init__(self) -> None:
        self.rows: deque[tuple[int, float, float]] = deque(maxlen=BUFFER_READINGS)
        self.seq = 0
        self._lock = threading.Lock()

    def add(self, t: float, x_g: float) -> None:
        with self._lock:
            self.seq += 1
            self.rows.append((self.seq, t, x_g))

    def since(self, seq: int, mono_from: float = float("-inf")) -> list[tuple[int, float, float]]:
        out = []
        with self._lock:
            for r in reversed(self.rows):
                if r[0] <= seq or r[1] < mono_from:
                    break
                out.append(r)
        out.reverse()
        return out


class PodSeatSensor:
    """The pod as a seat sensor, with the lidar's interface (seat.SeatSensor): readings
    (seq, monotonic time, cm, strength), since(), latest(), port, start(), stop()."""

    def __init__(
        self,
        adapter: str | None,
        hub: Any = None,
        address: str = "",
        exclude: Callable[[], set[str]] = set,
        clock: Callable[[], float] = time.monotonic,
        idle_s: float = IDLE_S,
    ) -> None:
        self.adapter = adapter
        # Addresses that are never the pod: Oarlink's own, above all the pod's copy for the Quiske
        # app, which offers the same service (19 Dec: with no address set, Oarlink took its copy)
        self.exclude = exclude
        self.clock = clock
        self.idle_s = idle_s
        self._started = False
        self._woken = 0.0
        self._watch: asyncio.Task[None] | None = None
        self._look_task: asyncio.Task[None] | None = None
        self.on_battery: Callable[[int | None], None] | None = None  # its battery %, at each connection
        self.look_s = LOOK_S
        self.seen: str | None = None  # the pod's address, once heard advertising
        self._manufacturer_data: dict[int, bytes] = {}
        self.looked = False  # the look at start is over
        self.hub = hub
        self.address = address.strip().upper() or None
        self.prefer = known_devices.Preference("seat_pod")  # a pod Oarlink knows goes first
        self.seen_rssi: int | None = None  # its signal when heard at start
        self.readings: deque[tuple[int, float, float, int]] = deque(maxlen=BUFFER_READINGS)
        self.seq = 0
        self._link: Any = None
        self.track = PodTrack(self._add)
        self.samples = PodSamples()  # what the track got, saved beside the session (<id>.pod.csv)
        self._lock = threading.Lock()
        self._task: asyncio.Task[None] | None = None
        # The copy for the Quiske app (use_copy): the bridge, where the pod's layout is kept, and
        # the app's writes waiting for the pod to be connected
        self.bridge: Any = None
        self.gatt_file: Path | None = None
        self._writes: asyncio.Queue[tuple[int, bytes]] | None = None
        self._writer: asyncio.Task[None] | None = None
        self._describing: asyncio.Task[None] | None = None
        self.lsb_per_g = LSB_PER_G
        self.keep_every = 1
        self._kept = 0
        self.share: float | None = None  # of the samples, how many arrived in the last SHARE_S
        self._share_from: tuple[float, int] | None = None
        self.app_samples = 0  # samples read along while the app drives the pod
        self._ready = False  # connected and subscribed: the app's writes may go out

    def use_copy(self, bridge: Any, gatt_file: Path) -> None:
        """Offer the pod to the Quiske app through its copy (outputs/pod_copy.py)."""
        self.bridge = bridge
        self.gatt_file = gatt_file
        bridge.to_pulley = self._forward_write
        bridge.on_app_connected = self._app_connected
        bridge.on_attach = self._app_attach

    @property
    def app_driving(self) -> bool:
        return self.bridge is not None and bool(self.bridge.app_attached())

    @property
    def connected(self) -> bool:
        return self._link is not None and self._link.connected

    @property
    def port(self) -> str | None:
        """What the coach's status shows: the pod's address while connected, whether it was found."""
        if self.connected:
            return f"pod {self._link.address}"
        if self.seen:
            return f"pod {self.seen}, resting until you row"
        if self.looked:
            return "pod not found"
        return None

    def _is_pod(self, device: Any, adv: Any) -> bool:
        address = str(device.address).upper()
        if address in {a.upper() for a in self.exclude()}:
            return False
        if self.address and address != self.address:
            return False
        return SERVICE in {u.lower() for u in adv.service_uuids} and (
            bool(self.address) or self.prefer.allows(device, adv)
        )

    async def _look(self) -> None:
        """Listen for the pod's advertising, without connecting: is it there?"""
        try:
            device, _adv = await within(self.hub.find(self._is_pod), self.look_s)
        except TimeoutError:
            log.warning(
                "Seat pod: not heard in %.0f s. Is it charged and on, and is no app connected "
                "to the pod itself? Oarlink looks for it again at the first stroke",
                self.look_s,
            )
        else:
            self.seen = str(device.address)
            self.seen_rssi = getattr(_adv, "rssi", None)
            self._manufacturer_data = dict(getattr(_adv, "manufacturer_data", None) or {})
            log.info("Seat pod %s found; it is connected once you row", self.seen)
            if (
                self.bridge is not None
                and self.bridge.snapshot is None
                and (self._task is None or self._task.done())
            ):
                self._describing = asyncio.get_running_loop().create_task(self._describe_once())
        finally:
            self.looked = True

    def _add(self, t: float, cm: float) -> None:
        with self._lock:
            self.seq += 1
            self.readings.append((self.seq, t, round(cm, 1), STRENGTH))

    def on_data(self, data: bytes, now: float | None = None) -> None:
        t = time.monotonic() if now is None else now
        raw_capture.POD.add(data, t)  # every message, all axes, kept beside the session (<id>.podraw.csv)
        samples = parse_all(data, self.lsb_per_g)
        if samples and not self.app_driving:
            self._count_share(t, len(samples))
        if samples and self.app_driving:
            self.app_samples += len(samples)
        for x in samples:
            if self.keep_every == 0:
                return  # the app set a rate below 100 Hz: no seat readings
            self._kept = (self._kept + 1) % self.keep_every
            if self._kept == 0:
                self.samples.add(t, x)
                self.track.feed(t, x)

    def _count_share(self, t: float, n: int) -> None:
        since, had = self._share_from or (t, 0)
        self._share_from = (since, had + n)
        if t - since >= SHARE_S:
            self.share = min(1.0, (had + n) * DT / (t - since))
            self._share_from = None
            if self.share < WEAK_SHARE:
                log.info("Seat pod: only %.0f%% of its samples arrive", 100 * self.share)

    @property
    def problem(self) -> str | None:
        """For Alerts, until the pod is heard well again (26 Dec 2026: a third of its samples missing)."""
        if self.share is None or self.share >= WEAK_SHARE:
            return None
        return (
            f"The signal of the seat pod is too weak: {self.share * 100:.0f}% of its readings arrive, "
            "so many strokes aren't timed. Put the Pi closer to the rower."
        )

    # ------------------------------------------------------------------ the copy for the Quiske app

    def _forward_write(self, handle: int, data: bytes) -> None:
        """A write from the Quiske app: to the pod as it came, once the pod is connected."""
        config = app_config(data)
        if config is not None:
            self.lsb_per_g, self.keep_every = config
            self._kept = 0
            log.info(
                "Seat pod: the Quiske app sets the accelerometer to %#04x, %.0f LSB/g%s",
                data[2],
                self.lsb_per_g,
                "" if self.keep_every else " (below 100 Hz: no seat readings while it drives the pod)",
            )
        if self._writes is not None:
            self._writes.put_nowait((handle, data))

    async def _write_loop(self) -> None:
        """The app's writes go out strictly in order; they wait while the pod is being connected."""
        assert self._writes is not None
        while True:
            handle, data = await self._writes.get()
            while not (self._ready and self.connected) and self.app_driving:
                await asyncio.sleep(0.05)  # the pod's answers must find the app subscribed
            client = self._link.client if self._link is not None else None
            if client is None or not client.is_connected:
                continue
            snapshot = self.bridge.snapshot if self.bridge is not None else None
            spec = snapshot.char(handle) if snapshot is not None else None
            response = spec is None or "write-without-response" not in spec.properties
            try:
                await client.write_gatt_char(handle, data, response=response)
            except Exception as exc:
                log.warning("Seat pod: passing a write from the Quiske app failed: %s", exc)

    def _app_connected(self) -> None:
        """An app connected to the copy: connect the pod now, so it is there when the app asks."""
        self.wake()

    def _app_attach(self, attached: bool) -> None:
        if attached:
            self.wake()
            return
        # The app let go: Oarlink's own settings again at the next connection (the next drive)
        self.lsb_per_g, self.keep_every, self._kept = LSB_PER_G, 1, 0
        if self._writes is not None:
            while not self._writes.empty():
                self._writes.get_nowait()
        if self._task is not None and not self._task.done():
            log.info(
                "Seat pod: the Quiske app let go (%d samples read along); letting the pod rest",
                self.app_samples,
            )
            self._task.cancel()

    def _load_layout(self) -> None:
        if self.bridge is None or self.gatt_file is None or self.bridge.snapshot is not None:
            return
        from .pulley import snapshot_from_json

        try:
            snapshot = snapshot_from_json(json.loads(self.gatt_file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning(
                "Seat pod: could not read its layout from %s (%s); it is described again", self.gatt_file, exc
            )
            return
        if self.address and snapshot.address.upper() != self.address:
            return  # another pod than the one set
        self.bridge.pulley_described(snapshot)

    async def _describe(self, client: Any) -> None:
        """The pod's GATT table, once: for the copy, kept in gatt_file."""
        if self.bridge is None or self.bridge.snapshot is not None or self._link is None:
            return
        from .pulley import PulleySnapshot, describe_services, snapshot_to_json

        skip = {"00001800-0000-1000-8000-00805f9b34fb", "00001801-0000-1000-8000-00805f9b34fb"}
        snapshot = PulleySnapshot(
            address=str(self._link.address or ""),
            name=self._link.device_name or "MetaWear",
            manufacturer_data=dict(self._manufacturer_data),
            services=await describe_services(client, skip),
        )
        if self.gatt_file is not None:
            try:
                self.gatt_file.write_text(json.dumps(snapshot_to_json(snapshot)), encoding="utf-8")
            except OSError as exc:
                log.warning("Seat pod: could not keep its layout in %s: %s", self.gatt_file, exc)
        log.info("Seat pod %s described for the Quiske app's copy", snapshot.address)
        self.bridge.pulley_described(snapshot)

    async def _describe_once(self) -> None:
        """At start, when the pod's layout isn't known yet: connect, describe, let go."""
        from .sources.ble_link import BleLink

        described = asyncio.Event()

        async def on_connected(client: Any) -> None:
            await self._describe(client)
            described.set()

        assert self.adapter is not None
        link = self._link = BleLink(
            "seat pod", self.adapter, self.hub, self._is_pod, self.address, self.exclude
        )
        task = asyncio.get_running_loop().create_task(link.run(on_connected))
        try:
            await described.wait()
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            if self._link is link:
                await link.drop()
                self._link = None

    def latest(self) -> tuple[int, float, float, int] | None:
        with self._lock:
            return self.readings[-1] if self.readings else None

    def since(self, seq: int, mono_from: float = float("-inf")) -> list[tuple[int, float, float, int]]:
        out = []
        with self._lock:
            for r in reversed(self.readings):
                if r[0] <= seq or r[1] < mono_from:
                    break
                out.append(r)
        out.reverse()
        return out

    def start(self) -> None:
        """Ready to connect: the pod itself is connected by wake(), once the rower moves."""
        if self.adapter is None or self.hub is None:
            log.warning("Seat pod: no Bluetooth radio for it")
            return
        self._started = True
        loop = asyncio.get_running_loop()
        if self.bridge is not None:
            self._load_layout()
            self._writes = asyncio.Queue()
            self._writer = loop.create_task(self._write_loop())
        self._look_task = loop.create_task(self._look())

    def wake(self) -> None:
        """A drive: connect the pod if it isn't, and keep it connected for another idle_s."""
        if not self._started:
            return
        self._woken = self.clock()
        if self._describing is not None and not self._describing.done():
            self._describing.cancel()  # the connection for rowing describes the pod as well
        if self._task is None or self._task.done():
            loop = asyncio.get_running_loop()
            self._task = loop.create_task(self._run())
            if self._watch is None or self._watch.done():
                self._watch = loop.create_task(self._sleep_when_idle())

    async def _sleep_when_idle(self) -> None:
        while self._task is not None and not self._task.done():
            if self.app_driving:
                self._woken = self.clock()  # the app drives the pod: it rests when the app lets go
            left = self._woken + self.idle_s - self.clock()
            if left <= 0:
                log.info("Seat pod: no rowing for %.0f s, letting it rest", self.idle_s)
                self.log_tracking()
                self._task.cancel()
                return
            await asyncio.sleep(min(left, 5.0))

    def log_tracking(self) -> None:
        """How the strokes since the last time went: worked out, or lost and why."""
        t = self.track
        if t.strokes or t.lost:
            why = ", ".join(f"{k} {n}" for k, n in sorted(t.why.items(), key=lambda kv: -kv[1]))
            log.info(
                "Seat pod: %d strokes worked out, %d lost%s", t.strokes, t.lost, f" ({why})" if why else ""
            )
        t.strokes, t.lost, t.why = 0, 0, {}

    def stop(self) -> None:
        self.log_tracking()
        self._started = False
        for task in (self._look_task, self._watch, self._task, self._writer, self._describing):
            if task is not None:
                task.cancel()

    async def _subscribe_all(self, client: Any) -> None:
        """Every characteristic that notifies, for the app; the data one is read along as well."""
        bridge = self.bridge
        for service in client.services:
            for char in service.characteristics:
                if not {"notify", "indicate"} & set(char.properties):
                    continue
                if char.uuid.lower() == NOTIFY:

                    def on_data(c: Any, d: bytearray) -> None:
                        self.on_data(bytes(d))
                        bridge.from_pulley(c.handle, bytes(d))

                    await client.start_notify(char, on_data)
                else:
                    await client.start_notify(char, lambda c, d: bridge.from_pulley(c.handle, bytes(d)))

    async def _run(self) -> None:
        from .sources.ble_link import BleLink

        assert self.adapter is not None
        link = self._link = BleLink(
            "seat pod", self.adapter, self.hub, self._is_pod, self.address, self.exclude
        )

        async def on_connected(client: Any) -> None:
            if self.bridge is None:
                await client.start_notify(NOTIFY, lambda _c, d: self.on_data(bytes(d)))
            else:
                await self._describe(client)
                await self._subscribe_all(client)
            self.track.restart()
            self._share_from = None  # not over the time it was away
            self._ready = True
            if self.app_driving:
                log.info("Seat pod %s: connected for the Quiske app, which drives it", link.address)
            else:
                self.lsb_per_g, self.keep_every, self._kept = LSB_PER_G, 1, 0
                for command in START:
                    await client.write_gatt_char(COMMAND, command, response=False)
            self.seen = link.address
            if self.on_battery is not None:
                from .battery import read_level

                self.on_battery(await read_level(client))
            log.info("Seat pod %s: accelerometer on", link.address)

        self._ready = False
        try:
            await link.run(on_connected)
        finally:
            self._ready = False
            client = link.client
            if client is not None and client.is_connected:
                with contextlib.suppress(Exception):
                    for command in STOP:
                        await client.write_gatt_char(COMMAND, command, response=False)
            await link.drop()


class PodBesideWriter(SeatWriter):
    """The pod's seat positions while a lidar is the seat sensor (coach.pod_beside): <id>.podseat.csv."""

    SUFFIX = ".podseat.csv"


class PodSamplesWriter(SeatWriter):
    """Saves the pod's samples of the session being recorded to <id>.pod.csv (t from the first
    stroke, x in g), as SeatWriter saves the positions."""

    HEADER = "t,x_g\n"
    SUFFIX = ".pod.csv"
    KEEP = POD_SAMPLES_KEEP

    @staticmethod
    def line(t: float, row: tuple[Any, ...]) -> str:
        return f"{t:.3f},{row[2]:.4f}\n"

# SPDX-License-Identifier: GPL-3.0-only
"""Optional handle sensor: a phone strapped to the handle, its accelerometer sent to Oarlink.

For rowers without a SmartRow (a WaterRower S4, a ComModule, an FTMS rower): the handle's
movement gives the timing of drive and recovery, which those rowers don't send. This module takes the
samples in, puts them on the Pi's clock and has handle_strokes.py time the strokes in them: the live
page's rhythm bar (rhythm) and the session's figures (summary). With the raw data kept
(sessions.raw_data), each session's samples are saved beside its strokes as <id>.handle.csv
(HandleWriter: t from the session's first stroke, ax, ay, az in m/s^2 without gravity, and the route).

Two routes:
- the browser (the default; nothing to install): the dashboard shows a QR code; the phone opens
  https://<pi>:8443/handle (browsers give a page the motion sensors only over https, so Oarlink
  makes a certificate of its own, which the phone asks to accept once) and sends what DeviceMotion
  gives, about 60 samples a second, every 0.2 s (Pi test of 13 December 2026: 60 a second, gaps up
  to 135 ms);
- phyphox (the free app, the handle setting phyphox "auto" or the phone's address): Oarlink asks
  its remote access for "Acceleration (without g)", 100 samples a second; the experiment must be
  open with remote access on. Its buffers are on the phone, so nothing is lost when the network
  stalls.

One of the two is timed: the one that sends; the other takes over when it falls silent.

The clocks: a browser sample has the phone's own time; with each batch the phone says what its
clock reads as it sends, and the Pi notes when it got it. The smallest difference in the last
CLOCK_WINDOW_S (the batch that came quickest) is the phone's clock against the Pi's, so a slow
batch doesn't move the samples. phyphox gives seconds of measuring since its experiment started; the
same lower envelope places that start on the Pi's clock. Those seconds stand still while it is paused,
so after a pause (or a cleared experiment) the envelope starts again.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import itertools
import logging
import math
import socket
import statistics
import subprocess
import threading
import time
from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import phases, rhythm
from .handle_strokes import CURVE_N, WAY_STEP_S, HandleStroke, HandleStrokes, style_factor
from .seat import SeatWriter

log = logging.getLogger(__name__)

BUFFER = 90_000  # ~15 min at 100 samples a second
CLOCK_WINDOW_S = 30.0
SLEPT_S = 10.0  # no batch is this late (the page gives up after 5 s), so the phone's clock changed
LIVE_S = 2.0  # the phone counts as sending while its last sample is this recent
STOPPED_FOR_S = 600.0  # a phone that sent this recently and doesn't now has stopped: worth saying
PAUSED_S = 0.5  # phyphox's clock this far behind, PAUSED_POLLS times in a row: it was paused
PAUSED_POLLS = 3
STROKES_KEPT = 10_000
EASY_FROM, EASY_OF = 5, 30  # your Easy stroke on the phone's screen: the median of the last ones
SEAT_STEP_S = 0.07  # the seat's speed: between this long before and after
STYLE_MIN = 20  # strokes timed with a seat sensor too, for the Rowing Style Factor
FRONT_S = 0.4  # the seat turns up to this long before the handle
PHYPHOX_PORTS = (8080, 80)  # Android, iPhone
PHYPHOX_LOST_S = 10.0
PHYPHOX_LOOK_S = 10.0
HANDLE_KEEP = 100
MAX_BATCH = 200  # samples in one batch from the browser


class _Envelope:
    """The smallest value seen in the last CLOCK_WINDOW_S (a monotonic deque)."""

    def __init__(self) -> None:
        self._q: deque[tuple[float, float]] = deque()

    @property
    def newest(self) -> float | None:
        return self._q[-1][1] if self._q else None

    def add(self, at: float, value: float) -> float:
        while self._q and self._q[-1][1] >= value:
            self._q.pop()
        self._q.append((at, value))
        while self._q[0][0] < at - CLOCK_WINDOW_S:
            self._q.popleft()
        return self._q[0][1]


class HandleSensor:
    """The handle's samples on the Pi's monotonic clock: readings (seq, time, ax, ay, az, route)."""

    def __init__(self) -> None:
        self.readings: deque[tuple[int, float, float, float, float, str]] = deque(maxlen=BUFFER)
        self.seq = 0
        self._lock = threading.Lock()
        self._clock: dict[str, _Envelope] = {}
        self._last: dict[str, float] = {}  # route -> time of its newest sample
        self._count: deque[float] = deque(maxlen=400)  # arrival times, for the rate
        self.phyphox_at: str | None = None  # the phone phyphox answers on, while it does
        self._late: list[float] = []  # phyphox's clock, at polls that found it behind
        self._timed: str | None = None  # the route whose strokes are timed
        self._timer = HandleStrokes()
        self.strokes: deque[HandleStroke] = deque(maxlen=STROKES_KEPT)
        # A seat sensor's (time, cm; most at the front) from one time to another, when there is one
        self.seat: Callable[[float, float], list[tuple[float, float]]] | None = None
        self.timed = 0  # strokes so far (that deque stops growing)
        self._seat_ways: deque[tuple[float, tuple[float, ...]]] = deque(maxlen=STROKES_KEPT)
        # For the phone's own screen (27 Dec 2026): the last stroke's speeds, and your Easy stroke's
        self.easy: Callable[[], bool] | None = None  # whether you row Easy just now (outputs/coach.py)
        self._shown: tuple[list[float], list[float | None] | None] | None = None
        self._easy: tuple[deque[list[float]], deque[list[float | None]]] = (
            deque(maxlen=EASY_OF),
            deque(maxlen=EASY_OF),
        )

    # ------------------------------------------------------------------ in

    def _add(self, route: str, t: float, ax: float, ay: float, az: float) -> None:
        if not all(map(math.isfinite, (t, ax, ay, az))):  # one would stay in the timer's averages for good
            return
        last = self._last.get(route)
        if last is not None and t <= last:
            return  # sent twice, or the clock estimate moved back a little
        self._last[route] = t
        with self._lock:
            self.seq += 1
            self.readings.append((self.seq, t, ax, ay, az, route))
            if route != self._timed and (
                self._timed is None or t - self._last.get(self._timed, 0.0) > LIVE_S
            ):
                self._timed, self._timer = route, HandleStrokes()
            new = self._timer.add(t, ax, ay, az) if route == self._timed else []
            self.strokes.extend(new)
            self.timed += len(new)
        self._count.append(time.monotonic())
        for s in new:
            if self.seat is not None and (gone := _seat_way(self.seat, s)):
                with self._lock:
                    self._seat_ways.append((s.catch, gone))
        if new:
            self._draw(new[-1])

    def add_browser(
        self,
        phone_now: float,
        samples: list[list[float]],
        received_wall: float | None = None,
        received_mono: float | None = None,
    ) -> int:
        """A batch from the handle page: phone_now and each sample's first item are the phone's
        clock (Unix seconds); then ax, ay, az. Returns the samples taken."""
        wall = time.time() if received_wall is None else received_wall
        mono = time.monotonic() if received_mono is None else received_mono
        behind = wall - phone_now
        clock = self._clock.setdefault("browser", _Envelope())
        if clock.newest is not None and behind - clock.newest > SLEPT_S:  # its clock stood still in its sleep
            clock = self._clock["browser"] = _Envelope()
        offset = clock.add(mono, behind)
        to_mono = offset + (mono - wall)
        taken = 0
        for s in samples[:MAX_BATCH]:
            if len(s) < 4 or not all(isinstance(v, (int, float)) for v in s[:4]):
                continue
            self._add("browser", float(s[0]) + to_mono, float(s[1]), float(s[2]), float(s[3]))
            taken += 1
        return taken

    def add_phyphox(
        self,
        times: list[float],
        axes: tuple[list[Any], list[Any], list[Any]],
        received_mono: float | None = None,
    ) -> int:
        """New samples from phyphox: times since its experiment started."""
        mono = time.monotonic() if received_mono is None else received_mono
        good = [i for i, t in enumerate(times) if t is not None and all(a[i] is not None for a in axes)]
        if not good:
            return 0
        now_start = mono - times[good[-1]]
        start = self._clock.setdefault("phyphox", _Envelope()).add(mono, now_start)
        self._late = [*self._late, now_start] if now_start - start > PAUSED_S else []
        if len(self._late) >= PAUSED_POLLS:  # not one slow answer: it was paused in between
            start = min(self._late)
            self.phyphox_restarted()
            self._clock["phyphox"] = _Envelope()
            self._clock["phyphox"].add(mono, start)
        for i in good:
            self._add("phyphox", start + times[i], *(float(a[i]) for a in axes))
        return len(good)

    def phyphox_restarted(self) -> None:
        """phyphox was paused, or its experiment cleared: its clock is found anew."""
        self._clock.pop("phyphox", None)
        self._late = []

    def _draw(self, s: HandleStroke) -> None:
        """The stroke for the phone's screen: how fast the handle and the seat went, catch to catch."""
        handle = self._timer.curve
        seat = _seat_speed(self.seat, s) if self.seat is not None else None
        with self._lock:
            self._shown = (handle, seat)
        if self.easy is not None and self.easy():
            with self._lock:
                self._easy[0].append(handle)
                if seat is not None:
                    self._easy[1].append(seat)

    # ------------------------------------------------------------------ out

    def drawing(self) -> dict[str, Any] | None:
        """The last stroke and your Easy stroke for the phone's screen, speeds in m/s (to the drive's
        side positive); None before the first."""
        with self._lock:
            if self._shown is None:
                return None
            handle, seat = self._shown
            easy, easy_seat = list(self._easy[0]), list(self._easy[1])
        return {
            "handle": handle,
            "seat": seat,
            "easy_handle": _middle(easy) if len(easy) >= EASY_FROM else None,
            "easy_seat": _middle(easy_seat) if len(easy_seat) >= EASY_FROM else None,
        }

    def rhythm(self, now: float | None = None) -> dict[str, Any] | None:
        """The live rhythm bar, as rhythm.live gives it for a rower that times its own strokes: the
        median of the last few; None when they are too few, too long ago or above the rate it is for."""
        now = time.monotonic() if now is None else now
        with self._lock:
            last = list(self.strokes)[-rhythm.LIVE_STROKES :]
        # known a stroke later than the rower's own: the next drive has to come first
        last = [s for s in last if last[-1].next_catch - s.next_catch < rhythm.LIVE_STALE_S * 3]
        if len(last) < rhythm.LIVE_MIN or now - last[-1].next_catch > rhythm.LIVE_STALE_S:
            return None
        out = _medians(last)
        if out["spm"] > rhythm.LOW_RATE_SPM:
            return None
        return {**out, "aim": rhythm.aim_ratio(out["spm"])}

    def summary(self, start: float, end: float) -> dict[str, Any] | None:
        """The session's figures (saved as "phone_rhythm"): medians over its strokes from start to end
        (the Metrics clock); None with too few."""
        with self._lock:
            inside = [s for s in self.strokes if start - 5.0 <= s.catch and s.finish <= end + 5.0]
        if len(inside) < rhythm.MIN_STROKES:
            return None
        out = {"strokes": len(inside), **_medians(inside)}
        with self._lock:
            seat = dict(self._seat_ways)
        style = style_factor(inside, seat)
        if style is not None and style[1] >= STYLE_MIN:
            out["style_pct"], out["style_strokes"] = round(style[0]), style[1]
        return out

    def since(self, seq: int, mono_from: float = float("-inf")) -> list[tuple[Any, ...]]:
        out = []
        with self._lock:
            for r in reversed(self.readings):
                if r[0] <= seq or r[1] < mono_from:
                    break
                out.append(r)
        out.reverse()
        return out

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        live = [r for r, t in self._last.items() if now - t < LIVE_S + 1.0]
        recent = [t for t in self._count if now - t <= 2.0]
        newest = max(self._last.values(), default=None)
        return {
            "connected": bool(live),
            "route": live[0] if live else None,
            "rate": round(len(recent) / 2.0),
            "samples": self.seq,
            "strokes": self.timed,
            "stopped": not live and newest is not None and now - newest < STOPPED_FOR_S,
            "phyphox": self.phyphox_at,
        }


def _seat_way(
    seat: Callable[[float, float], list[tuple[float, float]]], s: HandleStroke
) -> tuple[float, ...] | None:
    """How far the seat has gone from the front, at the moments of the stroke's way."""
    end = s.catch + WAY_STEP_S * (len(s.way) - 1)
    readings = seat(s.catch - FRONT_S, end + 0.1)
    times = [t for t, _ in readings]
    if len(readings) < 10 or times[0] > s.catch or times[-1] < end:
        return None
    if any(b - a > phases.MAX_GAP_S for a, b in itertools.pairwise(times)):
        return None
    front = max(cm for t, cm in readings if t <= s.catch)
    out = []
    for i in range(len(s.way)):
        t = s.catch + i * WAY_STEP_S
        k = max(1, min(len(times) - 1, bisect_left(times, t)))
        (ta, a), (tb, b) = readings[k - 1], readings[k]
        out.append(round(front - (a + (b - a) * (t - ta) / (tb - ta) if tb > ta else b), 1))
    return tuple(out)


def _seat_speed(
    seat: Callable[[float, float], list[tuple[float, float]]], s: HandleStroke
) -> list[float | None] | None:
    """The seat's speed (m/s, away from the front positive) at the points of the stroke's curve; None at
    a point without readings around it, and in all when half of them have none."""
    readings = seat(s.catch - 0.2, s.next_catch + 0.2)
    times = [t for t, _ in readings]

    def mean(t: float) -> float | None:
        near = [cm for _, cm in readings[bisect_left(times, t - 0.05) : bisect_right(times, t + 0.05)]]
        return sum(near) / len(near) if near else None

    out: list[float | None] = []
    for i in range(CURVE_N):
        t = s.catch + (s.next_catch - s.catch) * i / (CURVE_N - 1)
        before, after = mean(t - SEAT_STEP_S), mean(t + SEAT_STEP_S)
        known = before is not None and after is not None
        out.append(round((before - after) / (2 * SEAT_STEP_S) / 100, 2) if known else None)  # type: ignore[operator]
    return out if sum(v is not None for v in out) >= CURVE_N / 2 else None


def _middle(curves: Sequence[Sequence[float | None]]) -> list[float | None]:
    """The median at each point."""
    points = ([v for v in at if v is not None] for at in zip(*curves, strict=True))
    return [round(statistics.median(p), 2) if p else None for p in points]


def _medians(strokes: list[HandleStroke]) -> dict[str, Any]:
    drive = statistics.median(s.drive_s for s in strokes)
    recovery = statistics.median(s.recovery_s for s in strokes)
    return {
        "spm": round(60.0 / (drive + recovery), 1),
        "drive_s": round(drive, 2),
        "recovery_s": round(recovery, 2),
        "ratio": round(recovery / drive, 2),
        "source": "phone",
    }


class HandleWriter(SeatWriter):
    """Saves the handle's samples of the session being recorded to <id>.handle.csv."""

    HEADER = "t,ax,ay,az,route\n"
    SUFFIX = ".handle.csv"
    KEEP = HANDLE_KEEP

    @staticmethod
    def line(t: float, row: tuple[Any, ...]) -> str:
        _, _, ax, ay, az, route = row
        return f"{t:.3f},{ax:.3f},{ay:.3f},{az:.3f},{route}\n"


# ---------------------------------------------------------------------------- phyphox


async def phyphox_loop(sensor: HandleSensor, setting: str) -> None:
    """Find the phone with phyphox's remote access on (or use the address set) and poll it."""
    import aiohttp

    async with aiohttp.ClientSession() as http:
        while True:
            base = await find_phyphox(http, setting)
            if base is None:
                await asyncio.sleep(PHYPHOX_LOOK_S)
                continue
            sensor.phyphox_at = base
            try:
                await poll_phyphox(http, base, sensor)
            finally:
                sensor.phyphox_at = None
            log.info("Handle phone: phyphox at %s stopped answering; looking again", base)


async def find_phyphox(http: Any, setting: str) -> str | None:
    import aiohttp

    if setting not in ("auto", ""):
        host = setting if "://" in setting else f"http://{setting}"
        bases = [host] if ":" in host.split("//", 1)[1] else [f"{host}:{p}" for p in PHYPHOX_PORTS]
    else:
        subnet = own_subnet()
        if subnet is None:
            return None
        known = neighbours()
        hosts = [str(h) for h in subnet.hosts()]
        hosts = [h for h in known if h in hosts] + [h for h in hosts if h not in known]
        bases = [f"http://{h}:{p}" for h in hosts for p in PHYPHOX_PORTS]
    gate = asyncio.Semaphore(50)  # aiohttp holds 100 at a time; a queued probe times out unsent

    async def probe(base: str) -> str | None:
        async with gate:
            with contextlib.suppress(Exception):
                async with http.get(f"{base}/config", timeout=aiohttp.ClientTimeout(total=1.5)) as r:
                    data = await r.json(content_type=None)
                    if isinstance(data, dict) and "buffers" in data:
                        return base
        return None

    for found in await asyncio.gather(*(probe(b) for b in bases)):
        if found:
            return found
    return None


async def poll_phyphox(http: Any, base: str, sensor: HandleSensor) -> None:
    import aiohttp

    try:
        async with http.get(f"{base}/config", timeout=aiohttp.ClientTimeout(total=3)) as r:
            config = await r.json(content_type=None)
    except Exception as exc:
        log.info("Handle phone: phyphox at %s gave no set-up: %s", base, exc)
        return
    names = [b.get("name", "") for b in config.get("buffers", [])]
    tname = next((n for n in names if n.endswith("_time")), None)
    axes = [next((n for n in names if n.endswith(k)), None) for k in ("X", "Y", "Z")]
    if tname is None or None in axes:
        log.warning("Handle phone: phyphox at %s has no x, y, z; open 'Acceleration (without g)'", base)
        await asyncio.sleep(PHYPHOX_LOOK_S)
        return
    log.info("Handle phone: phyphox at %s, experiment %r", base, config.get("localTitle"))
    with contextlib.suppress(Exception):
        await http.get(f"{base}/control?cmd=start", timeout=aiohttp.ClientTimeout(total=2))
    last, answered = -1.0, time.monotonic()
    session: Any = None  # phyphox gives another one once its data is cleared: it counts from 0 again
    measuring = True
    while time.monotonic() - answered < PHYPHOX_LOST_S:
        q = f"{tname}={last}&" + "&".join(f"{a}={last}%7C{tname}" for a in axes)
        try:
            async with http.get(f"{base}/get?{q}", timeout=aiohttp.ClientTimeout(total=2)) as r:
                data = await r.json(content_type=None)
            buf = data["buffer"]
            ts = buf[tname]["buffer"]
            xyz = tuple(buf[a]["buffer"] for a in axes)
        except Exception:
            await asyncio.sleep(0.5)
            continue
        answered = time.monotonic()
        state = data.get("status") or {}
        cleared = session is not None and state.get("session") not in (None, session)
        session = state.get("session", session)
        if cleared or (not measuring and state.get("measuring", True)):
            sensor.phyphox_restarted()
        measuring = bool(state.get("measuring", True))
        if cleared:
            last = -1.0
            continue
        if sensor.add_phyphox(ts, xyz):
            last = max(t for t in ts if t is not None)
        await asyncio.sleep(0.1)


def own_ip() -> str | None:
    """The Pi's address on the home network (no packet is sent)."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # TEST-NET: only picks the route
        return str(s.getsockname()[0])
    return None


def own_subnet() -> ipaddress.IPv4Network | None:
    ip = own_ip()
    return ipaddress.IPv4Network(f"{ip}/24", strict=False) if ip else None


def neighbours() -> list[str]:
    """The addresses the Pi already knows (its neighbour table): tried first."""
    with contextlib.suppress(Exception):
        out = subprocess.run(["ip", "neigh"], capture_output=True, text=True, timeout=5).stdout
        return [line.split()[0] for line in out.splitlines() if line and "FAILED" not in line]
    return []


# ---------------------------------------------------------------------------- https


def certificate(directory: Path, ip: str | None) -> tuple[Path, Path] | None:
    """A self-signed certificate for the handle page (browsers give the motion sensors only to
    https pages), made with openssl, again when the Pi's address changes. None if it can't be made."""
    directory.mkdir(parents=True, exist_ok=True)
    cert, key, made_for = directory / "cert.pem", directory / "key.pem", directory / "address"
    host = socket.gethostname()
    want = f"{ip or ''} {host}"
    if ip is None and cert.exists() and key.exists():
        # The network isn't there yet (the Pi has just started): most likely the same address comes back, and
        # another certificate means that the phone has to accept it again
        return cert, key
    if cert.exists() and key.exists() and made_for.exists() and made_for.read_text().strip() == want:
        return cert, key
    names = f"DNS:{host},DNS:{host}.local" + (f",IP:{ip}" if ip else "")
    try:
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
             "-keyout", str(key), "-out", str(cert), "-subj", "/CN=Oarlink",
             "-addext", f"subjectAltName={names}"],
            check=True, capture_output=True, timeout=60,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("No https for the handle page: could not make a certificate (%s)", exc)
        return None
    key.chmod(0o600)
    made_for.write_text(want + "\n")
    return cert, key

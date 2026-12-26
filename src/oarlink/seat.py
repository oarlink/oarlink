# SPDX-License-Identifier: GPL-3.0-only
"""Optional seat sensor: a Benewake TF-Luna lidar behind the rails, aimed at a target on the seat.

The lidar is on a USB-to-serial adapter (CH340 or similar) plugged into the Pi. It sends
about 100 readings a second (lidar to target, cm), which are timed here on arrival with
time.monotonic(), the clock the strokes are timed with (protocol.StrokeCurve.time). So seat
position lines up with the pulley's strokes and drive flag to within a few ms.

The coach setting seat_sensor: auto (the default) = a USB-to-serial adapter that sends TF-Luna
frames; off; or a port such as /dev/ttyUSB0. Plugged in or out at any time: it is looked for every
few seconds. To leave other serial devices alone, auto only tries the adapters a TF-Luna sits
behind (CH340/CH9102, CP210x, FTDI, PL2303, by USB vendor), so never the WaterRower S4 (a
Microchip device) and the like; a port is opened without raising DTR and RTS, which would restart
an Arduino-like board on it (Linux may still pulse DTR as it opens a port); and a port that sends
no TF-Luna frames is left alone until it is unplugged. (SmartRowBridge's auto tried every port in
/dev/serial/by-id; reported there as finding S9.) A port a rower's monitor is on (serial_ports.py)
is not opened at all.
Nothing else in the bridge depends on it; if it is missing or fails, the bridge carries on.

Each session's readings are saved beside its strokes as <id>.seat.csv (SeatWriter): one line
per reading, t (s from the session's first stroke, as the strokes file's t), cm, strength.
Readings from a few seconds before the first stroke are kept too (t negative).

Ported from SmartRowBridge's seat.py (GPL-3.0, commit 7053228); set with the coach setting seat_sensor.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from . import serial_ports

log = logging.getLogger(__name__)

BAUD = 115200
FRAME_HEAD = b"\x59\x59"
FRAME_LEN = 9
WEAK_SIGNAL = 100  # Benewake: strength below 100 = distance unreliable
SATURATED = 65535  # too much light: distance unreliable
BUFFER_READINGS = 90_000  # ~15 min at 100 readings/s: covers a session's first MIN_STROKES strokes
PROBE_S = 1.5  # how long a port is listened to before deciding it is not a TF-Luna
PROBE_FRAMES = 3  # good frames needed in that time
RETRY_S = 10.0  # look for the lidar again this often while it isn't there
# A USB connection that stalls (seen every 2 s on average with a Pi 3 and a 5 m active cable, 26 Dec
# 2026) stays silent without an error; opened again it goes on at once.
STALL_S = 0.05  # silence that means so: 5 readings missed...
STALL_READINGS = 6  # ...or this many, on a lidar set to send fewer a second
GONE_S = 3.0  # still silent after opening it again: the lidar itself is gone
STALL_LOG_S = 300.0  # how often the log says how many times it stalled
OWNER = "seat sensor"
LEAD_S = 5.0  # readings kept from before a session's first stroke
SEAT_KEEP = 100  # newest seat files kept (~3 MB per 30 min each)
# USB vendors of the USB-to-serial chips a TF-Luna is wired to: WCH (CH340, CH341, CH9102), Silicon
# Labs (CP210x), FTDI, Prolific (PL2303)
BRIDGE_VIDS = {0x1A86, 0x10C4, 0x0403, 0x067B}


class FrameParser:
    """TF-Luna's default 9-byte frame: 59 59 DistL DistH AmpL AmpH TempL TempH Checksum."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.bad_checksum = 0

    def feed(self, data: bytes) -> list[tuple[int, int]]:
        """(distance_cm, strength) for every complete frame in data (with what came before)."""
        self.buf += data
        out = []
        while True:
            i = self.buf.find(FRAME_HEAD)
            if i < 0:
                del self.buf[:-1]  # a trailing 0x59 may start the next header
                break
            if i:
                del self.buf[:i]
            if len(self.buf) < FRAME_LEN:
                break
            f = self.buf[:FRAME_LEN]
            if sum(f[:8]) & 0xFF != f[8]:
                self.bad_checksum += 1
                del self.buf[:1]
                continue
            out.append((f[2] | f[3] << 8, f[4] | f[5] << 8))
            del self.buf[:FRAME_LEN]
        return out


def good(cm: float, strength: int) -> bool:
    return WEAK_SIGNAL <= strength < SATURATED and cm > 0


def _open_serial(port: str):
    import serial  # pyserial, imported here so the bridge runs without it when the sensor is off

    ser = serial.Serial(None, BAUD, timeout=0.02)  # not opened yet: DTR and RTS set first
    ser.dtr = False
    ser.rts = False
    ser.port = port
    ser.open()
    return ser


def bridge_ports(comports: Callable[[], list] | None = None) -> list[str]:
    """The serial ports of USB-to-serial adapters (BRIDGE_VIDS): where a TF-Luna can be."""
    if comports is None:
        try:
            from serial.tools import list_ports
        except ImportError:  # no pyserial: no lidar either
            return []
        comports = list_ports.comports
    return sorted(str(p.device) for p in comports() if getattr(p, "vid", None) in BRIDGE_VIDS)


class SeatSensor:
    """Reads the lidar in its own thread. readings: (seq, monotonic time, cm, strength)."""

    def __init__(
        self,
        setting: str = "auto",
        opener: Callable = _open_serial,
        ports: Callable[[], list[str]] | None = None,
    ) -> None:
        self.setting = setting.strip() or "auto"
        self._open = opener
        self._ports = ports or bridge_ports
        self.readings: deque[tuple[int, float, int, int]] = deque(maxlen=BUFFER_READINGS)
        self.seq = 0  # readings so far (the last one's seq)
        self.port: str | None = None  # in use, while connected
        self.bad_checksum = 0
        self.stalls = 0  # times the port was opened again because it had gone silent
        self._ser: Any = None  # the open port, for the reading thread
        self._lock = threading.Lock()  # the reading thread appends while the bridge reads
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ignored: set[str] = set()  # ports found not to be a TF-Luna (until unplugged)
        self._lidars: set[str] = set()  # ports that sent a good reading: never ignored

    @property
    def connected(self) -> bool:
        return self.port is not None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="seat-sensor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def latest(self) -> tuple[int, float, int, int] | None:
        with self._lock:
            return self.readings[-1] if self.readings else None

    def since(self, seq: int, mono_from: float = float("-inf")) -> list[tuple[int, float, int, int]]:
        """Readings after seq (and not before mono_from), oldest first."""
        out = []
        with self._lock:
            for r in reversed(self.readings):  # newest first: stops at the first one already taken
                if r[0] <= seq or r[1] < mono_from:
                    break
                out.append(r)
        out.reverse()
        return out

    # --- the reading thread

    def _candidates(self) -> list[str]:
        if self.setting.lower() != "auto":
            return [self.setting]
        ports = self._ports()
        self._ignored &= set(ports)  # unplugged: look at it again if it comes back
        return [p for p in ports if p not in self._ignored]

    def _probe(self, port: str):
        """Open port and check it sends TF-Luna frames; returns (serial, parser) or None."""
        try:
            ser = self._open(port)
        except Exception as exc:
            log.debug("Seat sensor: can't open %s: %s", port, exc)
            return None
        parser = FrameParser()
        frames = 0
        end = time.monotonic() + PROBE_S
        try:
            while time.monotonic() < end and frames < PROBE_FRAMES:
                frames += len(parser.feed(ser.read(64)))
        except Exception:
            frames = 0
        if frames:
            self._lidars.add(port)
        if frames < PROBE_FRAMES:
            ser.close()
            return None
        return ser, parser

    def _run(self) -> None:
        warned = False
        while not self._stop.is_set():
            found = None
            for port in self._candidates():
                if not serial_ports.claim(port, OWNER):
                    continue  # the rower's: looked at again if it lets go
                found = self._probe(port)
                if found:
                    break
                serial_ports.release(port, OWNER)
                if self.setting.lower() == "auto" and port not in self._lidars:
                    self._ignored.add(port)
                    log.info("Seat sensor: %s is not a TF-Luna lidar; left alone", port)
            if not found:
                if self.setting.lower() != "auto" and not warned:
                    log.warning(
                        "Seat sensor: no TF-Luna readings on %s (looking again every %d s)",
                        self.setting,
                        RETRY_S,
                    )
                    warned = True
                self._stop.wait(RETRY_S)
                continue
            self._ser, parser = found
            self.port = port
            warned = False
            log.info("Seat sensor: TF-Luna lidar on %s", os.path.realpath(port))
            try:
                self._read(port, parser)
            except Exception as exc:
                log.warning("Seat sensor stopped (%s); looking for it again", exc)
            finally:
                self.port = None
                try:
                    self._ser.close()
                except Exception:
                    pass
                serial_ports.release(port, OWNER)
            self._stop.wait(1.0)

    def _read(self, port: str, parser: FrameParser) -> None:
        heard = opened = time.monotonic()  # the last reading; when the port was last opened
        usual = 0.0  # between two arrivals
        told, stalls = float("-inf"), 0
        while not self._stop.is_set():
            waiting = getattr(self._ser, "in_waiting", 0) or 0
            data = self._ser.read(max(1, waiting))
            now = time.monotonic()
            frames = parser.feed(data)
            if frames:
                with self._lock:
                    for cm, strength in frames:
                        self.seq += 1
                        self.readings.append((self.seq, now, cm, strength))
                if heard >= opened:  # not the silence of a stall
                    usual += (now - heard - usual) / 20
                heard = now
            elif not data and now - max(heard, opened) > max(STALL_S, STALL_READINGS * usual):
                if now - heard > GONE_S:
                    raise OSError("no readings any more")
                self._ser.close()
                self._ser = self._open(port)
                parser.buf.clear()  # half a reading from before
                opened = time.monotonic()
                self.stalls += 1
                stalls += 1
                if now - told > STALL_LOG_S:
                    log.info(
                        "Seat sensor: the USB connection stalled (%d since the last message); opened again, "
                        "it goes on. Often? Try a shorter cable or another USB port",
                        stalls,
                    )
                    told, stalls = now, 0
            self.bad_checksum = parser.bad_checksum


class Readings(Protocol):
    """A seat sensor as SeatWriter and the coach read it: the lidar here, or seat_pod's pod."""

    def since(self, seq: int, mono_from: float = ...) -> list: ...


class SeatWriter:
    """Saves the seat readings of the session being recorded to <session dir>/<id>.seat.csv,
    adding what came in since the last call (the bridge calls update() once a second)."""

    HEADER = "t,cm,strength\n"
    SUFFIX = ".seat.csv"
    KEEP = SEAT_KEEP

    @staticmethod
    def line(t: float, row: tuple) -> str:
        """One reading (seq, monotonic time, values...) as a line, t from the first stroke."""
        _, _, cm, strength = row
        return f"{t:.3f},{cm},{strength}\n"

    def __init__(self, directory: str, sensor: Readings) -> None:
        self.directory = Path(directory)
        self.sensor = sensor
        self._id: str | None = None
        self._t0 = 0.0
        self._seq = 0  # last reading written
        self._done: dict[str, int] = {}  # last reading written, per session (one may come back)
        self._created: set[str] = set()  # sessions whose file this writer made
        self._failed = False

    def path(self, session: str) -> Path:
        return self.directory / f"{session}{self.SUFFIX}"

    def update(self, current: tuple[str, float] | None) -> int:
        """current: (session id, monotonic time of its first stroke), or None. Returns rows written."""
        if current is None:
            if self._id is not None:
                self._done[self._id] = self._seq
            self._id = None
            return 0
        session, t0 = current
        if session != self._id:
            if self._id is not None:
                self._done[self._id] = self._seq
            self._id, self._t0, self._seq = session, t0, self._done.get(session, 0)
            if not self._seq:
                self._prune()
        rows = self.sensor.since(self._seq, self._t0 - LEAD_S)
        if not rows:
            return 0
        path = self.path(session)
        if session in self._created and not path.exists():
            # Its file was moved away (Discard): don't start a new one for it (code review, 14 Dec 2026)
            self._seq = rows[-1][0]
            return 0
        try:
            new = not path.exists()
            with open(path, "a", encoding="ascii") as f:
                if new:
                    f.write(self.HEADER)
                f.writelines(self.line(r[1] - self._t0, r) for r in rows)
            if new:
                os.chmod(path, 0o600)  # as the session files (recording.write_json)
                self._created.add(session)
        except OSError as exc:
            if not self._failed:
                log.warning("Could not save seat readings to %s: %s", path, exc)
            self._failed = True
            return 0
        self._failed = False
        self._seq = rows[-1][0]
        return len(rows)

    def _prune(self) -> None:
        files = sorted(self.directory.glob(f"*{self.SUFFIX}"))
        for old in files[: -self.KEEP]:
            old.unlink(missing_ok=True)

# SPDX-License-Identifier: GPL-3.0-only
"""The Concept2 PM5 Bluetooth interface: characteristics, messages and CSAFE frames.

Rewritten in Python after Open Rowing Monitor's app/peripherals/ble/pm5 (GPL-3.0), which
follows Concept2's "PM5 Bluetooth Smart Interface Definition" and "PM5 CSAFE Communication
Definition". Pure functions: no radio, so it is tested without hardware. Workouts (plans
and the tracker that rows through them) are in pm5_workout.py.

Differences from ORM, on purpose:
- 0x0039 "Workout Summary" sends the average pace in 0.1 s as specified (ORM sends seconds);
- CSAFE GET_DATETIME gives PM for 12:xx (ORM gives AM);
- the force curve is chunked so that a multiplexed chunk fits in 20 bytes too;
- direct or multiplexed is chosen per connection, from what that connection subscribed to;
- heart rate an app writes to 0x0041 is read with the Bluetooth status flags at byte 7, where the
  interface definition puts them (ORM reads byte 6, the high byte of the heart rate), and is used.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum

log = logging.getLogger(__name__)

MIN_STROKES = 30
END_AFTER_S = 120.0

DEFAULT_SERIAL = "431099999"  # as Open Rowing Monitor; nine digits like a real PM5
HARDWARE_REVISION = "634"
# The current PM5 firmware, so ErgData offers no update this PM5 cannot take (it offered
# 178.067 for 176.000, Pi test of 12 December 2026).
FIRMWARE_REVISION = "8200-000372-178.067"
LBS_PER_N = 0.224809

# Status rates the app can choose through 0x0034 (spec: 0 = 1 s, 1 = 500 ms, 2 = 250 ms, 3 = 100 ms).
SAMPLE_RATES_S = {0: 1.0, 1: 0.5, 2: 0.25, 3: 0.1}


def uuid(short: int) -> str:
    """Concept2's 128-bit UUIDs differ only in the second 16 bits."""
    return f"CE06{short:04X}-43E5-11E4-916C-0800200C9A66"


class Char(IntEnum):
    DISCOVERY_SERVICE = 0x0000
    INFO_SERVICE = 0x0010
    MODEL = 0x0011
    SERIAL = 0x0012
    HARDWARE = 0x0013
    FIRMWARE = 0x0014
    MANUFACTURER = 0x0015
    ERG_MACHINE_TYPE = 0x0016
    LL_DLE = 0x0018
    CONTROL_SERVICE = 0x0020
    CONTROL_RECEIVE = 0x0021
    CONTROL_TRANSMIT = 0x0022
    ROWING_SERVICE = 0x0030
    GENERAL_STATUS = 0x0031
    ADDITIONAL_STATUS = 0x0032
    ADDITIONAL_STATUS_2 = 0x0033
    SAMPLE_RATE = 0x0034
    STROKE_DATA = 0x0035
    ADDITIONAL_STROKE_DATA = 0x0036
    SPLIT_DATA = 0x0037
    ADDITIONAL_SPLIT_DATA = 0x0038
    WORKOUT_SUMMARY = 0x0039
    ADDITIONAL_WORKOUT_SUMMARY = 0x003A
    HEART_RATE_BELT = 0x003B
    ADDITIONAL_WORKOUT_SUMMARY_2 = 0x003C  # multiplexed only
    FORCE_CURVE = 0x003D
    ADDITIONAL_STATUS_3 = 0x003E
    LOGGED_WORKOUT = 0x003F
    FORCE_CURVE_DISTANCE = 0x0043  # firmware from March 2026; read only: Oarlink's own PM5 has none
    MULTIPLEXED = 0x0080


ROWING_NOTIFY = (
    Char.GENERAL_STATUS,
    Char.ADDITIONAL_STATUS,
    Char.ADDITIONAL_STATUS_2,
    Char.ADDITIONAL_STATUS_3,
    Char.STROKE_DATA,
    Char.ADDITIONAL_STROKE_DATA,
    Char.SPLIT_DATA,
    Char.ADDITIONAL_SPLIT_DATA,
    Char.WORKOUT_SUMMARY,
    Char.ADDITIONAL_WORKOUT_SUMMARY,
    Char.FORCE_CURVE,
    Char.LOGGED_WORKOUT,
    Char.MULTIPLEXED,
)

ERG_MODEL_D = 0  # Model D/E rower
WORKOUTTYPE_JUSTROW_NOSPLITS = 0
WORKOUTTYPE_JUSTROW_SPLITS = 1
WORKOUTTYPE_FIXEDTIME_INTERVAL = 6
WORKOUTTYPE_FIXEDDIST_INTERVAL = 7
WORKOUTTYPE_VARIABLE_INTERVAL = 8
WORKOUTTYPE_FIXEDCALS_INTERVAL = 12
INTERVALTYPE_TIME = 0
INTERVALTYPE_DIST = 1
INTERVALTYPE_REST = 2
INTERVALTYPE_CALORIE = 6
INTERVALTYPE_NONE = 255
DURATION_TIME = 0x00
DURATION_CALORIES = 0x40
DURATION_DISTANCE = 0x80


class WorkoutState(IntEnum):
    WAIT_TO_BEGIN = 0
    WORKOUT_ROW = 1
    INTERVAL_REST = 3
    INTERVAL_WORK_TIME = 4
    INTERVAL_WORK_DISTANCE = 5
    WORKOUT_END = 10


class RowingState(IntEnum):
    INACTIVE = 0
    ACTIVE = 1


class StrokeState(IntEnum):
    WAITING_FOR_MIN_SPEED = 0
    WAITING_TO_ACCELERATE = 1
    DRIVING = 2
    DWELLING_AFTER_DRIVE = 3
    RECOVERY = 4


class OperationalState(IntEnum):
    READY = 1
    WORKOUT = 2
    PAUSE = 6
    IDLE = 10


# ---------------------------------------------------------------------- encoding


def _n(value: float | None, scale: float, size: int) -> bytes:
    """A little-endian unsigned field: rounded, 0 when missing or not positive, clamped."""
    top = (1 << (8 * size)) - 1
    v = 0 if value is None or value <= 0 else min(round(value * scale), top)
    return v.to_bytes(size, "little")


def c2_date(when: dt.datetime) -> int:
    return when.month | when.day << 4 | (when.year - 2000) << 9


def c2_time(when: dt.datetime) -> int:
    return when.minute | when.hour << 8


def c2_date_bytes(when: dt.datetime) -> bytes:
    """CSAFE_PM_GET_DATETIME: hour (1-12), minute, PM flag, month, day, year (big-endian)."""
    return bytes(
        [when.hour % 12 or 12, when.minute, 1 if when.hour >= 12 else 0, when.month, when.day]
    ) + when.year.to_bytes(2, "big")


@dataclass(frozen=True)
class Message:
    """One notification, in the direct form and in the multiplexed form (with its id byte).
    Either may be None: 0x003C has no characteristic of its own."""

    char: Char
    direct: bytes | None
    mux: bytes | None


def _message(char: Char, direct: bytes | None, mux_body: bytes | None) -> Message:
    return Message(char, direct, None if mux_body is None else bytes([char & 0xFF]) + mux_body)


def force_curve(force_n: tuple[int, ...], multiplexed: bool) -> list[bytes]:
    """0x003D: the curve in lbs, over at most 15 notifications of at most 20 bytes, each
    starting with (chunks << 4 | values) and the chunk number."""
    if not force_n:
        return []
    per_chunk = 8 if multiplexed else 9  # 2 + 2 * values (+ 1 id byte) <= 20
    values = [min(round(f * LBS_PER_N), 0xFFFF) if f > 0 else 0 for f in force_n]
    chunks = [values[i : i + per_chunk] for i in range(0, len(values), per_chunk)][:15]
    out = []
    for number, chunk in enumerate(chunks):
        body = bytes([len(chunks) << 4 | len(chunk), number]) + b"".join(
            v.to_bytes(2, "little") for v in chunk
        )
        out.append(bytes([Char.FORCE_CURVE & 0xFF]) + body if multiplexed else body)
    return out


# ---------------------------------------------------------------------- heart rate

HR_BELT_BLUETOOTH = 0
HR_BELT_ANT = 1
HR_MIN_BPM, HR_MAX_BPM = 25, 250


def parse_heart_rate(data: bytes) -> int | None:
    """The heart rate an app writes to 0x0041 (from the strap paired with the phone), or None.

    Byte 0 says what kind of strap. Bluetooth: energy (1-2), RR interval (3-4), heart rate
    (5-6, little endian), the strap's status flags (7). ANT+: beat time (1-2), beat count (3),
    heart rate (4). A Bluetooth strap that reports it lost skin contact gives None, as does a
    value no heart beats at.
    """
    if not data:
        return None
    if data[0] == HR_BELT_BLUETOOTH and len(data) >= 7:
        bpm = int.from_bytes(data[5:7], "little")
        if len(data) >= 8:
            flags = data[7]
            if flags & 0x04 and not flags & 0x02:  # contact supported, but none
                return None
    elif data[0] == HR_BELT_ANT and len(data) >= 5:
        bpm = data[4]
    else:
        return None
    return bpm if HR_MIN_BPM <= bpm <= HR_MAX_BPM else None


# ---------------------------------------------------------------------- CSAFE

EXTENDED_START = 0xF0
STANDARD_START = 0xF1
STOP = 0xF2
STUFF = 0xF3
PROPRIETARY_WRAPPERS = {0x76, 0x77, 0x7E, 0x7F}  # SETPMCFG, SETPMDATA, GETPMCFG, GETPMDATA
STATE_READY = 0x01

PM_GET_DATETIME = 0x85
PM_GET_EXTENDED_HRBELT_INFO = 0x57
PM_SET_WORKOUTTYPE = 0x01
PM_SET_WORKOUTDURATION = 0x03
PM_SET_RESTDURATION = 0x04
PM_SET_SPLITDURATION = 0x05
PM_SET_SCREENSTATE = 0x13
PM_SET_INTERVALTYPE = 0x17
PM_SET_WORKOUTINTERVALCOUNT = 0x18
SCREEN_WORKOUT = 1
SCREEN_PREPARE_TO_ROW = 1
SCREEN_TERMINATE = 2


class CsafeError(ValueError):
    pass


@dataclass(frozen=True)
class CsafeCommand:
    command: int
    data: bytes = b""

    @property
    def short(self) -> bool:
        return self.command >= 0x80


@dataclass(frozen=True)
class CsafeFrame:
    extended: bool
    commands: tuple[CsafeCommand, ...]
    wrapper: int | None = None
    destination: int = 0
    source: int = 0


def unstuff(data: bytes) -> bytes:
    out = bytearray()
    escaped = False
    for byte in data:
        if escaped:
            out.append(0xF0 | (byte & 0x03))
            escaped = False
        elif byte == STUFF:
            escaped = True
        else:
            out.append(byte)
    return bytes(out)


def stuff(data: bytes) -> bytes:
    out = bytearray()
    for byte in data:
        if byte & 0xFC == 0xF0:
            out += bytes([STUFF, byte & 0x03])
        else:
            out.append(byte)
    return bytes(out)


def _checksum(data: bytes) -> int:
    x = 0
    for byte in data:
        x ^= byte
    return x


def _commands(content: bytes) -> list[CsafeCommand]:
    out = []
    i = 0
    while i < len(content):
        command = content[i]
        if command >= 0x80:
            out.append(CsafeCommand(command))
            i += 1
            continue
        if i + 1 >= len(content):
            raise CsafeError("command without length")
        length = content[i + 1]
        data = content[i + 2 : i + 2 + length]
        if len(data) != length:
            raise CsafeError("command data cut short")
        out.append(CsafeCommand(command, bytes(data)))
        i += 2 + length
    return out


def parse_frame(raw: bytes) -> CsafeFrame:
    """A whole frame, start flag to stop flag."""
    if len(raw) < 3 or raw[0] not in (EXTENDED_START, STANDARD_START) or raw[-1] != STOP:
        raise CsafeError("not a CSAFE frame")
    body = unstuff(raw[1:-1])
    extended = raw[0] == EXTENDED_START
    destination = source = 0
    if extended:
        if len(body) < 3:
            raise CsafeError("extended frame too short")
        destination, source, body = body[0], body[1], body[2:]
    if not body:
        raise CsafeError("empty frame")
    content, check = body[:-1], body[-1]
    if _checksum(content) != check:
        raise CsafeError("checksum does not match")
    wrapper = None
    if content and content[0] in PROPRIETARY_WRAPPERS:
        wrapper = content[0]
        if len(content) < 2:
            raise CsafeError("wrapper without length")
        content = content[2 : 2 + content[1]]
    return CsafeFrame(extended, tuple(_commands(content)), wrapper, destination, source)


def build_response(
    request: CsafeFrame, commands: list[CsafeCommand], toggle: int, state: int = STATE_READY
) -> bytes:
    """The answer frame: status byte, then each command (with its data, if any)."""
    payload = bytearray()
    for c in commands:
        payload.append(c.command)
        if c.data:
            payload += bytes([len(c.data)]) + c.data
    content = bytearray([(toggle & 1) << 7 | state])
    if request.wrapper is not None:
        content += bytes([request.wrapper, len(payload)])
    content += payload
    content.append(_checksum(bytes(content)))
    addresses = bytes([request.source, request.destination]) if request.extended else b""
    start = EXTENDED_START if request.extended else STANDARD_START
    return bytes([start]) + stuff(addresses + bytes(content)) + bytes([STOP])


class CsafeHandler:
    """Answers the app's CSAFE commands. Frames may come in pieces over several writes."""

    def __init__(
        self,
        wall_clock: Callable[[], dt.datetime] = dt.datetime.now,
        on_commands: Callable[[tuple[CsafeCommand, ...]], None] = lambda _c: None,
    ) -> None:
        """`on_commands` sees each frame's commands (to build a workout plan from)."""
        self.wall_clock = wall_clock
        self.on_commands = on_commands
        self._buffer = bytearray()
        self._toggle = 1

    def write(self, data: bytes) -> list[bytes]:
        """Feed one write; return the response frames that are complete."""
        out = []
        for byte in data:
            if byte in (EXTENDED_START, STANDARD_START):
                self._buffer = bytearray()
            self._buffer.append(byte)
            if byte == STOP:
                raw, self._buffer = bytes(self._buffer), bytearray()
                try:
                    out.append(self._answer(parse_frame(raw)))
                except CsafeError as exc:
                    log.debug("CSAFE frame ignored (%s): %s", exc, raw.hex())
        return out

    def _answer(self, frame: CsafeFrame) -> bytes:
        self._toggle ^= 1
        answers = []
        for c in frame.commands:
            if c.command == PM_GET_DATETIME:
                answers.append(CsafeCommand(c.command, c2_date_bytes(self.wall_clock())))
            elif c.command == PM_GET_EXTENDED_HRBELT_INFO:
                answers.append(CsafeCommand(c.command, bytes(7)))
            else:
                answers.append(CsafeCommand(c.command))
        log.debug(
            "CSAFE from the app: %s",
            " ".join(
                f"{c.command:02X}:{c.data.hex()}" if c.data else f"{c.command:02X}" for c in frame.commands
            ),
        )
        try:
            self.on_commands(frame.commands)
        except Exception:
            log.exception("Handling CSAFE commands failed")
        return build_response(frame, answers, self._toggle)

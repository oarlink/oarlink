# SPDX-License-Identifier: GPL-3.0-only
"""WaterRower S4 USB protocol: commands, message parsing and the memory map.

Written new from "Water Rower S4 & S5 USB Protocol", Issue 1.04 (provisional copy,
firmware 2.00 memory map). Not derived from PiRowFlo's S4 reader, whose base
(bfritscher/waterrower) has no licence.

The S4 is a USB CDC serial port. Every packet is ASCII ending in CR LF, at most 50 bytes,
and the PC should send no faster than one packet per 25 ms. The PC opens with "USB"; the
S4 answers "_WR_" and then sends stroke messages (SS, SE, Pxx) and PING by itself, and
answers memory reads (IRS/IRD/IRT) with IDS/IDD/IDT.

Some details are not in the specification and come from how the S4 behaves in practice,
as PiRowFlo reads it. They are marked [practice] below.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from ..metrics import Capabilities, Counter, Live, Sample, StrokeEvent, StrokePhase

BAUD_RATE = 19200  # auto-baud up to 115200; 19200 recommended for slow updates
MIN_SEND_INTERVAL_S = 0.025
MAX_PACKET = 50
# USB product string per the spec: "CDC RS-232: WR-S4.2" (manufacturer "Microchip Technology Inc.").
# The spec gives "WR-S5.0" for the S5, which speaks the same protocol. Its memory map is not in there
# ("unique to each version of code"), so the S4's is used. [Not tried: no S5 seen yet]
PRODUCT_MARKERS = ("WR-S4", "WR-S5")

# ---------------------------------------------------------------------------- commands (PC -> S4)


def command(text: str) -> bytes:
    data = text.encode("ascii") + b"\r\n"
    if len(data) > MAX_PACKET:
        raise ValueError(f"S4 packet longer than {MAX_PACKET} bytes: {text!r}")
    return data


START = command("USB")
EXIT = command("EXIT")
RESET = command("RESET")
MODEL_REQUEST = command("IV?")


class Size(int, Enum):
    SINGLE = 1
    DOUBLE = 2
    TRIPLE = 3


_READ = {Size.SINGLE: "IRS", Size.DOUBLE: "IRD", Size.TRIPLE: "IRT"}
_REPLY = {"IDS": Size.SINGLE, "IDD": Size.DOUBLE, "IDT": Size.TRIPLE}


def read_memory(address: int, size: Size) -> bytes:
    if not 0 <= address <= 0xFFF:
        raise ValueError(f"S4 address out of range: {address:#x}")
    return command(f"{_READ[size]}{address:03X}")


# ---------------------------------------------------------------------------- messages (S4 -> PC)


@dataclass(frozen=True)
class HardwareType:  # "_WR_": answer to USB
    pass


@dataclass(frozen=True)
class Ok:
    pass


@dataclass(frozen=True)
class Error:
    pass


@dataclass(frozen=True)
class Ping:  # once a second while not rowing
    pass


@dataclass(frozen=True)
class StrokeStart:  # SS: the S4 saw acceleration (also on minor paddle movement)
    pass


@dataclass(frozen=True)
class StrokeEnd:  # SE: deceleration, the recovery starts
    pass


@dataclass(frozen=True)
class Pulses:  # Pxx: pulses counted in the last 25 ms, 1-50 typically
    count: int


@dataclass(frozen=True)
class ModelInfo:  # IV + model + version high + version low
    model: int
    version_major: int
    version_minor: int


@dataclass(frozen=True)
class MemoryValue:
    address: int
    size: Size
    raw: str  # the ACH digits as sent: Y1 for single, Y2Y1 for double, Y3Y2Y1 for triple


@dataclass(frozen=True)
class Keypad:  # AKx in interactive mode; "R" for reset
    key: str


@dataclass(frozen=True)
class InteractiveRequest:  # AIS: the user asks for interactive mode
    pass


@dataclass(frozen=True)
class Unknown:
    text: str


Message = (
    HardwareType
    | Ok
    | Error
    | Ping
    | StrokeStart
    | StrokeEnd
    | Pulses
    | ModelInfo
    | MemoryValue
    | Keypad
    | InteractiveRequest
    | Unknown
)


def parse(line: bytes | str) -> Message:
    """One line from the S4, with or without its CR LF."""
    text = line.decode("ascii", "replace") if isinstance(line, bytes) else line
    text = text.strip()
    if text == "_WR_":
        return HardwareType()
    if text == "OK":
        return Ok()
    if text == "ERROR":
        return Error()
    if text == "PING":
        return Ping()
    if text == "SS":
        return StrokeStart()
    if text == "SE":
        return StrokeEnd()
    if text == "AIS":
        return InteractiveRequest()
    if text.startswith("AK") and len(text) == 3:
        return Keypad(text[2])
    if text.startswith("P") and len(text) >= 2 and _is_hex(text[1:]):
        return Pulses(int(text[1:], 16))
    if text.startswith("IV") and len(text) == 7 and text[2:].isdigit():
        return ModelInfo(int(text[2]), int(text[3:5]), int(text[5:7]))
    size = _REPLY.get(text[:3])
    if size is not None:
        body = text[3:]
        if len(body) == 3 + 2 * size and _is_hex(body):
            return MemoryValue(int(body[:3], 16), size, body[3:])
    return Unknown(text)


def _is_hex(s: str) -> bool:
    return bool(s) and all(c in "0123456789abcdefABCDEF" for c in s)


# ---------------------------------------------------------------------------- memory map (firmware 2.00)


def _hex(raw: str) -> int:
    return int(raw, 16)


def _decimal_digits(raw: str) -> int:
    # [practice] The display clock bytes hold decimal digits: "59" means 59 s, not 0x59.
    return int(raw, 10)


@dataclass(frozen=True)
class Field:
    name: str
    address: int
    size: Size
    decode: Callable[[str], int] = _hex


# The fields Oarlink polls, in the order it polls them.
DISTANCE = Field("distance_m", 0x055, Size.DOUBLE)  # ms_distance_low/hi: metres, 65535 max
DISTANCE_DEC = Field("distance_dm", 0x054, Size.SINGLE)  # 0.1 m, 0-9
STROKES = Field("strokes", 0x140, Size.DOUBLE)  # strokes_cnt_low/hi
TOTAL_KCAL = Field("total_kcal", 0x08A, Size.TRIPLE)  # total_kcal low/hi/up; [practice] in cal
WATTS = Field("watts", 0x088, Size.DOUBLE)  # kcal_watts_low/hi
SPEED_AVG = Field("speed_cm_s", 0x14A, Size.DOUBLE)  # m_s_low/hi_average: instant average, cm/s
STROKE_RATE = Field("stroke_rate", 0x1A9, Size.SINGLE)  # zone_sr_val
HEART_RATE = Field("heart_rate", 0x1A0, Size.SINGLE)  # zone_hr_val
CLOCK_SEC = Field("display_sec", 0x1E1, Size.SINGLE, _decimal_digits)
CLOCK_MIN = Field("display_min", 0x1E2, Size.SINGLE, _decimal_digits)
CLOCK_HR = Field("display_hr", 0x1E3, Size.SINGLE, _decimal_digits)
STROKE_AVERAGE = Field("stroke_average", 0x142, Size.SINGLE)  # 25 ms units, whole stroke
STROKE_PULL = Field("stroke_pull", 0x143, Size.SINGLE)  # 25 ms units, pull only

POLLED = (
    DISTANCE,
    STROKES,
    WATTS,
    SPEED_AVG,
    STROKE_RATE,
    HEART_RATE,
    TOTAL_KCAL,
    CLOCK_SEC,
    CLOCK_MIN,
    CLOCK_HR,
)
BY_ADDRESS = {f.address: f for f in (*POLLED, DISTANCE_DEC, STROKE_AVERAGE, STROKE_PULL)}


def poll_commands() -> list[bytes]:
    """One round of memory reads, to be sent at least 25 ms apart."""
    return [read_memory(f.address, f.size) for f in POLLED]


# ---------------------------------------------------------------------------- decoder

CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W}),
    heart_rate=True,
    stroke_phases=True,
    wraps={Counter.DISTANCE_M: 1 << 16, Counter.STROKES: 1 << 16, Counter.ELAPSED_S: 10 * 3600},
    # One poll round takes about 0.25 s.
    max_step={Counter.DISTANCE_M: 20, Counter.STROKES: 3, Counter.ELAPSED_S: 10, Counter.ENERGY_KCAL: 5},
)


POWER_AVG_STROKES = 4  # as PiRowFlo
POWER_RESTART_S = 6.0  # PiRowFlo's NO_STROKE_MS


class S4Decoder:
    """Turns S4 messages into Samples and StrokeEvents.

    SS and SE also come on minor paddle movement (spec, "Strokes"); the session manager
    only starts rowing on a rise of the stroke counter, so they cannot start a session.
    """

    def __init__(self) -> None:
        self.model: ModelInfo | None = None
        self.connected = False
        self.unknown = 0
        self.errors = 0
        self.pulses = 0
        self._clock: dict[str, int] = {}
        self._in_drive = False
        self._drive_peak = 0
        self._peaks: list[int] = []
        self._last_end: float | None = None

    def feed(self, line: bytes | str, time: float) -> list[Sample | StrokeEvent]:
        msg = parse(line)
        if isinstance(msg, HardwareType):
            self.connected = True
        elif isinstance(msg, ModelInfo):
            self.model = msg
        elif isinstance(msg, Error):
            self.errors += 1
        elif isinstance(msg, Unknown):
            self.unknown += 1
        elif isinstance(msg, Pulses):
            self.pulses += msg.count
        elif isinstance(msg, StrokeStart):
            self._in_drive, self._drive_peak = True, 0
            return [StrokeEvent(time, StrokePhase.DRIVE_START)]
        elif isinstance(msg, StrokeEnd):
            events: list[Sample | StrokeEvent] = [StrokeEvent(time, StrokePhase.RECOVERY_START)]
            power = self._stroke_power(time)
            if power is not None:
                events.append(Sample(time, live={Live.POWER_W: power}))
            return events
        elif isinstance(msg, MemoryValue):
            sample = self._memory(msg, time)
            return [sample] if sample is not None else []
        return []

    def _stroke_power(self, time: float) -> int | None:
        """The power of the strokes, as PiRowFlo shows it (wrtobleant.py avgInstaPowercalc): the
        peak of the S4's watts register in each drive, averaged over the last strokes. The raw
        register is 0 for most reads, so a session recorded 0 W (Pi test, 12 December 2026).
        A drive without a reading counts as no stroke; a pause starts the average afresh."""
        peak, self._in_drive, self._drive_peak = self._drive_peak, False, 0
        if self._last_end is not None and time - self._last_end > POWER_RESTART_S:
            self._peaks = []
        self._last_end = time
        if peak <= 0:
            return None
        self._peaks = [*self._peaks, peak][-POWER_AVG_STROKES:]
        return round(sum(self._peaks) / len(self._peaks))

    def _memory(self, msg: MemoryValue, time: float) -> Sample | None:
        field = BY_ADDRESS.get(msg.address)
        if field is None or field.size != msg.size:
            self.unknown += 1
            return None
        try:
            value = field.decode(msg.raw)
        except ValueError:
            self.errors += 1
            return None
        if field is DISTANCE:
            return Sample(time, counters={Counter.DISTANCE_M: value})
        if field is STROKES:
            return Sample(time, counters={Counter.STROKES: value})
        if field is TOTAL_KCAL:
            return Sample(time, counters={Counter.ENERGY_KCAL: value / 1000})
        if field is WATTS:
            # Only a moment's power, 0 for most of the stroke: kept as the drive's peak, and
            # sent per stroke (_stroke_power).
            if self._in_drive:
                self._drive_peak = max(self._drive_peak, value)
            return None
        if field is SPEED_AVG:
            pace = 500 * 100 / value if value > 0 else 0.0
            return Sample(time, live={Live.PACE_S_PER_500M: pace})
        if field is STROKE_RATE:
            return Sample(time, live={Live.STROKE_RATE_SPM: value})
        if field is HEART_RATE:
            return Sample(time, heart_rate_bpm=value or None)
        if field in (CLOCK_SEC, CLOCK_MIN, CLOCK_HR):
            self._clock[field.name] = value
            if field is CLOCK_HR and len(self._clock) == 3:
                elapsed = self._clock["display_hr"] * 3600 + self._clock["display_min"] * 60
                elapsed += self._clock["display_sec"]
                return Sample(time, counters={Counter.ELAPSED_S: elapsed})
        return None

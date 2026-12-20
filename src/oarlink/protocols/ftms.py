# SPDX-License-Identifier: GPL-3.0-only
"""Bluetooth Fitness Machine Service (FTMS 1.0) for a rower: both directions.

Input: `parse_rower_data` and `FtmsDecoder` read the Rower Data of an FTMS rower such as
the WaterRower ComModule. The parser is ported from PiRowFlo
(src/adapters/ftms/rowerdata.py, GPL-3.0).

Output: `encode_rower_data` builds Rower Data from `Metrics`, leaving out what the source
does not deliver, and splits it over several notifications ("More Data") when it does not
fit in one. `ControlPoint` answers the Fitness Machine Control Point and tells the caller
what to do (reset, start, stop). `encode_indoor_bike_data` offers the same rowing as an indoor bike,
for bike apps (Zwift and others) and bike activities: written from the FTMS 1.0 specification
(Open Rowing Monitor offers the same profile; none of its code is used). Rewritten after
SmartRowBridge's ftms.py (GPL-3.0), which acknowledged a reset without doing one.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from enum import Enum

from ..metrics import Average, Capabilities, Counter, Live, Metrics, Sample, SessionState

SERVICE_UUID_16 = 0x1826
FEATURE_UUID_16 = 0x2ACC
ROWER_DATA_UUID_16 = 0x2AD1
INDOOR_BIKE_DATA_UUID_16 = 0x2AD2
TRAINING_STATUS_UUID_16 = 0x2AD3
CONTROL_POINT_UUID_16 = 0x2AD9
MACHINE_STATUS_UUID_16 = 0x2ADA
# Required with the power and heart rate targets (FTMS 1.0, 4.14 and 4.15); the numbers and formats from
# Bluetooth SIG's assigned numbers and GATT Specification Supplement
SPEED_RANGE_UUID_16 = 0x2AD4
HEART_RATE_RANGE_UUID_16 = 0x2AD7
POWER_RANGE_UUID_16 = 0x2AD8
POWER_RANGE_W = (0, 1000, 1)  # minimum, maximum, increment
SPEED_RANGE = (100, 3000, 1)  # 1/100 km/h: 1 to 30 km/h (a 500 m pace of 30:00 to 1:00)
HEART_RATE_RANGE_BPM = (40, 220, 1)


def encode_power_range() -> bytes:
    return struct.pack("<hhH", *POWER_RANGE_W)


def encode_speed_range() -> bytes:
    return struct.pack("<HHH", *SPEED_RANGE)


def encode_heart_rate_range() -> bytes:
    return bytes(HEART_RATE_RANGE_BPM)


MACHINE_TYPE_ROWER = 1 << 4
MACHINE_TYPE_INDOOR_BIKE = 1 << 5
DEFAULT_ATT_PAYLOAD = 20  # ATT MTU 23 minus 3: what fits in one notification without MTU exchange

# ---------------------------------------------------------------------------- Rower Data

# Flag bit -> fields, in message order: (name, struct format; "3" = uint24).
# Bit 0 ("More Data") is inverted: stroke rate and stroke count are present when it is 0.
_FIELDS: list[tuple[int, list[tuple[str, str]]]] = [
    (0, [("stroke_rate", "B"), ("stroke_count", "H")]),
    (1, [("avg_stroke_rate", "B")]),
    (2, [("total_distance", "3")]),
    (3, [("pace", "H")]),
    (4, [("avg_pace", "H")]),
    (5, [("power", "h")]),
    (6, [("avg_power", "h")]),
    (7, [("resistance", "h")]),
    (8, [("total_energy", "H"), ("energy_per_hour", "H"), ("energy_per_minute", "B")]),
    (9, [("heart_rate", "B")]),
    (10, [("metabolic_equivalent", "B")]),
    (11, [("elapsed_time", "H")]),
    (12, [("remaining_time", "H")]),
]
_NOT_AVAILABLE = {"total_energy": 0xFFFF, "energy_per_hour": 0xFFFF, "energy_per_minute": 0xFF}
MORE_DATA = 1 << 0


def _size(fmt: str) -> int:
    return 3 if fmt == "3" else struct.calcsize("<" + fmt)


def parse_rower_data(data: bytes) -> dict[str, int]:
    """The fields present in one Rower Data message, in the units of the spec
    (stroke rate in 0.5/min, distance in m, pace in s/500 m, power in W, energy in kcal, time in s).

    Raises ValueError if the message is too short for even its first field. A message cut off
    after at least one complete field gives the fields before the cut: some senders fill a message
    beyond the 20 bytes a default BLE notification carries (the SmartRow app does). After PiRowFlo
    1b8779c (GPL-3.0, Dec 2026).
    """
    data = bytes(data)
    if len(data) < 2:
        raise ValueError(f"Rower Data too short: {len(data)} bytes")
    flags = struct.unpack_from("<H", data, 0)[0]
    offset = 2
    values: dict[str, int] = {}
    parsed = 0
    for bit, fields in _FIELDS:
        present = not flags & MORE_DATA if bit == 0 else flags & (1 << bit)
        if not present:
            continue
        for name, fmt in fields:
            size = _size(fmt)
            if offset + size > len(data):
                if not parsed:
                    raise ValueError(f"Rower Data too short for {name} (flags 0x{flags:04x})")
                return values  # cut off: the complete fields before the cut
            parsed += 1
            if fmt == "3":
                value = int.from_bytes(data[offset : offset + 3], "little")
            else:
                value = struct.unpack_from("<" + fmt, data, offset)[0]
            offset += size
            if _NOT_AVAILABLE.get(name) != value:
                values[name] = value
    return values


def is_rower(service_data: bytes | None) -> bool:
    """True if FTMS service data (flags, machine type) announces a rower, or says nothing.

    Not every rower sends service data, so missing or short service data is accepted.
    """
    sd = bytes(service_data or b"")
    if len(sd) < 3:
        return True
    return bool(struct.unpack_from("<H", sd, 1)[0] & MACHINE_TYPE_ROWER)


def advertising_service_data(machine_type: int = MACHINE_TYPE_ROWER) -> bytes:
    """FTMS service data for our own advertisement: machine available, of this type (rower)."""
    return bytes([0x01]) + struct.pack("<H", machine_type)


# Which parsed field feeds which part of a Sample, and how to convert it.
_COUNTERS = {
    "total_distance": (Counter.DISTANCE_M, 1.0),
    "stroke_count": (Counter.STROKES, 1.0),
    "elapsed_time": (Counter.ELAPSED_S, 1.0),
    "total_energy": (Counter.ENERGY_KCAL, 1.0),
}
_LIVE = {
    "stroke_rate": (Live.STROKE_RATE_SPM, 0.5),
    "pace": (Live.PACE_S_PER_500M, 1.0),
    "power": (Live.POWER_W, 1.0),
}
_AVERAGES = {
    "avg_power": (Average.AVG_POWER_W, 1.0),
    "avg_pace": (Average.AVG_PACE_S_PER_500M, 1.0),
}

INPUT_WRAPS = {Counter.ELAPSED_S: 1 << 16, Counter.STROKES: 1 << 16, Counter.DISTANCE_M: 1 << 24}
# Rowers send one to ten messages a second: 50 m, 5 strokes, 30 s or 20 kcal in one step is not rowing.
INPUT_MAX_STEP = {Counter.DISTANCE_M: 50, Counter.STROKES: 5, Counter.ELAPSED_S: 30, Counter.ENERGY_KCAL: 20}
# More than any rower rows. A ComModule once sent one message with 127 strokes/min and 1444 m
# between 476 and 487 m (PiRowFlo, ftmstobleant.py): such a message is wrong as a whole.
MAX_STROKE_RATE_SPM = 60


class FtmsDecoder:
    """Turns Rower Data notifications into Samples and learns what this rower delivers."""

    def __init__(self) -> None:
        self.seen: set[str] = set()
        self.errors = 0
        self.implausible = 0

    def feed(self, data: bytes, time: float) -> Sample | None:
        try:
            values = parse_rower_data(data)
        except ValueError:
            self.errors += 1
            return None
        if values.get("stroke_rate", 0) * 0.5 > MAX_STROKE_RATE_SPM:
            self.implausible += 1
            return None
        self.seen.update(values)
        if values.get("pace") == 0xFFFF:
            values["pace"] = 0  # the ComModule at rest: no pace, not 18 hours per 500 m
        counters = {c: v * f for name, (c, f) in _COUNTERS.items() if (v := values.get(name)) is not None}
        live = {k: v * f for name, (k, f) in _LIVE.items() if (v := values.get(name)) is not None}
        averages = {k: v * f for name, (k, f) in _AVERAGES.items() if (v := values.get(name)) is not None}
        hr = values.get("heart_rate") or None
        return Sample(time=time, counters=counters, live=live, averages=averages, heart_rate_bpm=hr)

    def capabilities(self) -> Capabilities:
        return Capabilities(
            counters=frozenset(c for name, (c, _) in _COUNTERS.items() if name in self.seen),
            live=frozenset(k for name, (k, _) in _LIVE.items() if name in self.seen),
            averages=frozenset(k for name, (k, _) in _AVERAGES.items() if name in self.seen),
            heart_rate="heart_rate" in self.seen,
            wraps=dict(INPUT_WRAPS),
            max_step=dict(INPUT_MAX_STEP),
        )


def _clamp(value: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, round(value)))


def _rower_fields(m: Metrics) -> list[tuple[int, bytes]]:
    """(flag bit, encoded field) for everything worth sending, in flag order. Bit 0 = stroke rate+count."""
    fields = [
        (
            0,
            struct.pack("<BH", _clamp((m.stroke_rate_spm or 0) * 2, 0, 0xFF), _clamp(m.strokes, 0, 0xFFFF)),
        ),
        (2, _clamp(m.distance_m, 0, 0xFFFFFF).to_bytes(3, "little")),
    ]
    if m.pace_s_per_500m is not None:
        fields.append((3, struct.pack("<H", _clamp(m.pace_s_per_500m, 0, 0xFFFF))))
    if m.avg_pace_s_per_500m is not None:
        fields.append((4, struct.pack("<H", _clamp(m.avg_pace_s_per_500m, 0, 0xFFFF))))
    if m.power_w is not None:
        fields.append((5, struct.pack("<h", _clamp(m.power_w, -0x8000, 0x7FFF))))
    if m.avg_power_w is not None:
        fields.append((6, struct.pack("<h", _clamp(m.avg_power_w, -0x8000, 0x7FFF))))
    if Counter.ENERGY_KCAL in m.capabilities.counters:
        fields.append((8, struct.pack("<HHB", _clamp(m.energy_kcal, 0, 0xFFFE), 0xFFFF, 0xFF)))
    if m.heart_rate_bpm is not None:
        fields.append((9, bytes([_clamp(m.heart_rate_bpm, 0, 0xFF)])))
    fields.append((11, struct.pack("<H", _clamp(m.elapsed_s, 0, 0xFFFF))))
    return fields


def encode_rower_data(m: Metrics, max_payload: int = DEFAULT_ATT_PAYLOAD) -> list[bytes]:
    """Rower Data notifications for one update, to be sent in this order.

    Everything fits in one notification unless the source delivers many fields and the
    link has the default MTU. Then the first notifications carry "More Data" and the last
    one carries the stroke rate and count, as FTMS 1.0 prescribes.
    """
    fields = _rower_fields(m)
    stroke, rest = fields[0], fields[1:]
    last: list[tuple[int, bytes]] = [stroke]
    size = 2 + len(stroke[1])
    overflow: list[tuple[int, bytes]] = []
    for f in rest:
        if not overflow and size + len(f[1]) <= max_payload:
            last.append(f)
            size += len(f[1])
        else:
            overflow.append(f)
    messages: list[bytes] = []
    while overflow:
        chunk: list[tuple[int, bytes]] = []
        size = 2
        while overflow and size + len(overflow[0][1]) <= max_payload:
            f = overflow.pop(0)
            chunk.append(f)
            size += len(f[1])
        if not chunk:
            raise ValueError(f"max_payload {max_payload} too small for one field")
        messages.append(_pack(MORE_DATA, chunk))
    messages.append(_pack(0, last))
    return messages


def _pack(base_flags: int, fields: list[tuple[int, bytes]]) -> bytes:
    flags = base_flags
    for bit, _ in fields:
        if bit:
            flags |= 1 << bit
    return struct.pack("<H", flags) + b"".join(data for _, data in fields)


# ---------------------------------------------------------------------------- Indoor Bike Data

# Flag bit -> field: 0 (inverted, "More Data") instantaneous speed, 0.01 km/h; 2 cadence, 0.5 rpm;
# 4 total distance, m (uint24); 6 power, W; 8 expended energy; 9 heart rate; 11 elapsed time, s.


def encode_indoor_bike_data(m: Metrics) -> bytes:
    """Indoor Bike Data for one update: the rowing as a bike. Speed is the rowing speed (from the
    pace), cadence the stroke rate, power and distance as rowed. At most 19 bytes: one notification
    on any link."""
    speed_kmh = 1800.0 / m.pace_s_per_500m if m.pace_s_per_500m else 0.0  # 500 m in pace s
    fields = [
        (0, struct.pack("<H", _clamp(speed_kmh * 100, 0, 0xFFFF))),
        (2, struct.pack("<H", _clamp((m.stroke_rate_spm or 0) * 2, 0, 0xFFFF))),
        (4, _clamp(m.distance_m, 0, 0xFFFFFF).to_bytes(3, "little")),
    ]
    if m.power_w is not None:
        fields.append((6, struct.pack("<h", _clamp(m.power_w, -0x8000, 0x7FFF))))
    if Counter.ENERGY_KCAL in m.capabilities.counters:
        fields.append((8, struct.pack("<HHB", _clamp(m.energy_kcal, 0, 0xFFFE), 0xFFFF, 0xFF)))
    if m.heart_rate_bpm is not None:
        fields.append((9, bytes([_clamp(m.heart_rate_bpm, 0, 0xFF)])))
    fields.append((11, struct.pack("<H", _clamp(m.elapsed_s, 0, 0xFFFF))))
    return _pack(0, fields)


def parse_indoor_bike_data(data: bytes) -> dict[str, int]:
    """The fields encode_indoor_bike_data writes (for tests and checks), raw units."""
    flags = struct.unpack_from("<H", data, 0)[0]
    pos, out = 2, {}
    layout = [
        (0, "speed", "H", True),
        (1, "avg_speed", "H", False),
        (2, "cadence", "H", False),
        (3, "avg_cadence", "H", False),
        (4, "total_distance", "3", False),
        (5, "resistance", "h", False),
        (6, "power", "h", False),
        (7, "avg_power", "h", False),
        (8, "total_energy", "HHB", False),
        (9, "heart_rate", "B", False),
        (10, "metabolic_equivalent", "B", False),
        (11, "elapsed_time", "H", False),
    ]
    for bit, name, fmt, inverted in layout:
        present = not (flags & (1 << bit)) if inverted else bool(flags & (1 << bit))
        if not present:
            continue
        if fmt == "3":
            out[name] = int.from_bytes(data[pos : pos + 3], "little")
            pos += 3
        else:
            out[name] = struct.unpack_from("<" + fmt, data, pos)[0]
            pos += struct.calcsize("<" + fmt)
    return out


# ---------------------------------------------------------------------------- Feature

_FEAT_CADENCE = 1 << 1
_FEAT_TOTAL_DISTANCE = 1 << 2
_FEAT_PACE = 1 << 5
_FEAT_EXPENDED_ENERGY = 1 << 9
_FEAT_HEART_RATE = 1 << 10
_FEAT_ELAPSED_TIME = 1 << 12
_FEAT_POWER = 1 << 14


# Target Setting Features (FTMS 1.0, Table 4.4): the targets Oarlink takes from an app and shows on the
# live page; the app follows them itself. The session goals ("Targeted ... Configuration": energy,
# distance, time, time in heart rate zones, cadence), and a target power and heart rate: the
# specification only says the server sets them (4.16.2.3, 4.16.2.6, 4.16.2.7); on a rower the rower
# holds them. Likewise a target speed, shown as a 500 m pace. Not taken: inclination and resistance
# (settings of the machine, nothing a rower can follow), and steps, strides, bike simulation, wheel
# circumference and spin down (other machines).
_TARGET_SPEED = 1 << 0
_TARGET_POWER = 1 << 3
_TARGET_HEART_RATE = 1 << 4
_TARGET_ENERGY = 1 << 5
_TARGET_DISTANCE = 1 << 8
_TARGET_TIME = 1 << 9
_TARGET_TWO_ZONES = 1 << 10
_TARGET_THREE_ZONES = 1 << 11
_TARGET_FIVE_ZONES = 1 << 12
_TARGET_CADENCE = 1 << 16
TARGET_FEATURES = (
    _TARGET_SPEED
    | _TARGET_POWER
    | _TARGET_HEART_RATE
    | _TARGET_ENERGY
    | _TARGET_DISTANCE
    | _TARGET_TIME
    | _TARGET_TWO_ZONES
    | _TARGET_THREE_ZONES
    | _TARGET_FIVE_ZONES
    | _TARGET_CADENCE
)


def encode_features(caps: Capabilities, heart_rate: bool, bike: bool = False) -> bytes:
    """Fitness Machine Feature: what we send, and the session targets we take (TARGET_FEATURES).
    A bike sends speed in place of pace."""
    bits = _FEAT_CADENCE | _FEAT_TOTAL_DISTANCE | _FEAT_ELAPSED_TIME
    if Live.PACE_S_PER_500M in caps.live and not bike:
        bits |= _FEAT_PACE
    if Live.POWER_W in caps.live:
        bits |= _FEAT_POWER
    if Counter.ENERGY_KCAL in caps.counters:
        bits |= _FEAT_EXPENDED_ENERGY
    if heart_rate:
        bits |= _FEAT_HEART_RATE
    return struct.pack("<II", bits, TARGET_FEATURES)


# ---------------------------------------------------------------------------- Control point


class Command(Enum):
    RESET = "reset"
    START = "start"
    STOP = "stop"
    PAUSE = "pause"


class Result(int, Enum):
    SUCCESS = 0x01
    NOT_SUPPORTED = 0x02
    INVALID_PARAMETER = 0x03
    FAILED = 0x04
    CONTROL_NOT_PERMITTED = 0x05


_REQUEST_CONTROL = 0x00
_RESET = 0x01
_START_RESUME = 0x07
_STOP_PAUSE = 0x08
_RESPONSE = 0x80

# The session targets (FTMS 1.0, Table 4.15): op code -> (name, parameter length, Fitness Machine Status
# op code that reports the change, Table 4.26). Their parameters are kept as sent.
_SET_SPEED, _SET_POWER, _SET_HEART_RATE = 0x02, 0x05, 0x06
_SET_ENERGY, _SET_DISTANCE, _SET_TIME = 0x09, 0x0C, 0x0D
_SET_TWO_ZONES, _SET_THREE_ZONES, _SET_FIVE_ZONES, _SET_CADENCE = 0x0E, 0x0F, 0x10, 0x14
TARGET_OPS: dict[int, tuple[str, int, int]] = {
    _SET_SPEED: ("speed", 2, 0x05),
    _SET_POWER: ("power", 2, 0x08),
    _SET_HEART_RATE: ("heart rate", 1, 0x09),
    _SET_ENERGY: ("energy", 2, 0x0A),
    _SET_DISTANCE: ("distance", 3, 0x0D),
    _SET_TIME: ("time", 2, 0x0E),
    _SET_TWO_ZONES: ("time in 2 heart rate zones", 4, 0x0F),
    _SET_THREE_ZONES: ("time in 3 heart rate zones", 6, 0x10),
    _SET_FIVE_ZONES: ("time in 5 heart rate zones", 10, 0x11),
    _SET_CADENCE: ("cadence", 2, 0x15),
}
# What the other op codes ask, for the log when Oarlink does not do it
OP_NAMES = {
    0x03: "set target inclination",
    0x04: "set target resistance",
    0x0A: "set targeted number of steps",
    0x0B: "set targeted number of strides",
    0x11: "set indoor bike simulation",
    0x12: "set wheel circumference",
    0x13: "spin down",
}


def target_value(name: str, param: bytes) -> float | tuple[int, ...]:
    """A session target's value from its parameter: kcal, m, s, s per zone, or strokes per minute."""
    if name == "distance":
        return int.from_bytes(param[:3], "little")
    if name.startswith("time in"):
        return tuple(int(v) for v in struct.unpack(f"<{len(param) // 2}H", param))
    if name == "power":
        return int.from_bytes(param[:2], "little", signed=True)
    if name == "heart rate":
        return param[0]
    if name == "speed":
        return int.from_bytes(param[:2], "little")  # 1/100 km/h, kept as sent
    raw = int.from_bytes(param[:2], "little")
    return raw / 2 if name == "cadence" else raw


def describe_target(name: str, value: float | tuple[int, ...]) -> str:
    """'distance 2000 m', for the log and the page."""
    if isinstance(value, tuple):
        return f"{name}: " + ", ".join(f"{v // 60}:{v % 60:02d}" for v in value)
    if name == "distance":
        return f"distance {value:g} m"
    if name == "time":
        v = int(value)
        return f"time {v // 60}:{v % 60:02d}"
    if name == "energy":
        return f"energy {value:g} kcal"
    if name == "power":
        return f"power {value:g} W"
    if name == "speed":  # 1/100 km/h, as a 500 m pace
        pace = round(500 / (float(value) / 100 / 3.6))
        return f"pace {pace // 60}:{pace % 60:02d}/500m"
    if name == "heart rate":
        return f"heart rate {value:g}/min"
    return f"stroke rate {value:g}/min"


@dataclass
class ControlPoint:
    """Fitness Machine Control Point for one connection.

    FTMS wants "request control" before anything else. Several apps skip it, so by
    default that is not enforced; `require_control=True` makes it strict.
    """

    require_control: bool = False
    has_control: bool = False
    # The session targets set (name -> value), and what the last request did, for the caller: a
    # changed target (its Fitness Machine Status message) or the name of a request not carried out
    targets: dict[str, float | tuple[int, ...]] = field(default_factory=dict)
    changed: tuple[str, bytes] | None = None
    refused: str | None = None
    refused_logged: set[str] = field(default_factory=set)  # (for the caller's log)

    def handle(self, request: bytes) -> tuple[bytes | None, Command | None]:
        """(response to indicate, command for the session). No response for an empty write."""
        self.changed = self.refused = None
        if not request:
            return None, None
        op = request[0]
        if op == _REQUEST_CONTROL:
            self.has_control = True
            return self._response(op, Result.SUCCESS), None
        if self.require_control and not self.has_control:
            return self._response(op, Result.CONTROL_NOT_PERMITTED), None
        if op == _RESET:
            self.targets.clear()  # a reset clears the session's targets too
            return self._response(op, Result.SUCCESS), Command.RESET
        if op in TARGET_OPS:
            name, size, status_op = TARGET_OPS[op]
            value = request[1:]
            if len(value) != size:
                return self._response(op, Result.INVALID_PARAMETER), None
            target = target_value(name, value)
            limits = {"speed": SPEED_RANGE, "power": POWER_RANGE_W, "heart rate": HEART_RATE_RANGE_BPM}.get(
                name
            )
            if limits and not (isinstance(target, int) and limits[0] <= target <= limits[1]):
                return self._response(op, Result.INVALID_PARAMETER), None
            self.targets[name] = target
            self.changed = (name, bytes([status_op]) + value)
            return self._response(op, Result.SUCCESS), None
        if op == _START_RESUME:
            return self._response(op, Result.SUCCESS), Command.START
        if op == _STOP_PAUSE:
            param = request[1] if len(request) > 1 else 0x01
            if param == 0x01:
                return self._response(op, Result.SUCCESS), Command.STOP
            if param == 0x02:
                return self._response(op, Result.SUCCESS), Command.PAUSE
            return self._response(op, Result.INVALID_PARAMETER), None
        self.refused = OP_NAMES.get(op, f"op code 0x{op:02X}")
        return self._response(op, Result.NOT_SUPPORTED), None

    @staticmethod
    def _response(op: int, result: Result) -> bytes:
        return bytes([_RESPONSE, op, result])


# ---------------------------------------------------------------------------- Status

_TRAINING_IDLE = 0x01
_TRAINING_MANUAL = 0x0D  # "Manual Mode (Quick Start)"


def encode_training_status(state: SessionState) -> bytes:
    """Training Status: flags (no string) + status."""
    return bytes([0x00, _TRAINING_MANUAL if state is SessionState.ROWING else _TRAINING_IDLE])


def machine_status_reset() -> bytes:
    return bytes([0x01])


def machine_status_stopped(paused: bool = False) -> bytes:
    return bytes([0x02, 0x02 if paused else 0x01])


def machine_status_started() -> bytes:
    return bytes([0x04])

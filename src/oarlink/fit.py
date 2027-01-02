# SPDX-License-Identifier: GPL-3.0-only
"""A FIT activity file for one saved session: what intervals.icu and Strava receive.

Written new, after the FIT protocol (Garmin's FIT SDK documentation); the message and field
numbers were checked against the profile in Garmin's own garmin-fit-sdk, which the tests
use to read the files back. SmartRowBridge (fitfile.py, GPL-3.0) used the fit-tool library
for the same messages; this needs no library.

Contents, as SmartRowBridge's:
- file_id, and the Rowing Data Standard's developer data id and field descriptions;
- one record per stroke: time, distance, speed, power, stroke rate (cadence and cadence256),
  strokes as total_cycles, heart rate, metres per stroke; and as the standard's developer
  fields (RECORD_FIELDS) the drive length, the stroke's work, its average and peak force, where
  the peak lands and the force curve, each when the source measures it;
- laps: with the coach, each effort it found and the rowing between them (activity.laps), so
  the efforts show up as laps in intervals.icu and Strava; without it one lap;
- the session (indoor rowing, totals and averages; recording strategy: one record per stroke);
  the activity.

With a temperature sensor beside the rower (an ANT+ Garmin Tempe), the room's temperature in each
record and the session's average and maximum.

With a Bluetooth heart rate strap that sends them (a Polar H10 does), the beat-to-beat intervals
as hrv messages, for HRV in intervals.icu and the like.

Drive and recovery times (StrokeDriveTime, StrokeRecoveryTime) come from the session's
stroke_times: the pulley's drive flag with the coach's catch lag (recording.Recorder, after
SmartRowBridge 727622d), so only for a SmartRow. Not the raw flag, which comes on only once the
handle is loaded and leaves out the start of the drive (about 0.35 s at 17 spm). The coach times
strokes more closely with the seat sensor; the session record doesn't keep that.
"""

from __future__ import annotations

import re
import struct
import time as _time
from collections.abc import Sequence
from typing import Any

from . import activity
from .coach import drive_end, on_samples, peak_position
from .devices_view import plain_name

FIT_EPOCH = 631065600  # 1989-12-31T00:00:00Z in Unix time
PROFILE_VERSION = 21223  # 21.223, the profile the field numbers were checked against
PROTOCOL_VERSION = 0x20  # 2.0
MANUFACTURER_DEVELOPMENT = 255
MANUFACTURER_CONCEPT2 = 40
MANUFACTURER_WATERROWER = 118
_CONCEPT2 = re.compile(r"concept ?2|\bpm[345]\b|\bpm\b", re.I)
_WATERROWER = re.compile(r"waterrower|smartrow", re.I)


def manufacturer_for(source: str) -> int:
    """The rower's maker for file_id, from the source's name (record["source"]), as PiRowFlo does
    since 1f8e73c (20 Dec 2026): Garmin Connect and others then show the real rower. A SmartRow
    pulley sits on a WaterRower; a flywheel sensor names its ORM profile. Development otherwise."""
    if _CONCEPT2.search(source or ""):
        return MANUFACTURER_CONCEPT2
    if _WATERROWER.search(source or ""):
        return MANUFACTURER_WATERROWER
    return MANUFACTURER_DEVELOPMENT


PRODUCT = 0x5243  # "RC"

# Base types
ENUM, SINT8, UINT8, UINT16, UINT32, UINT32Z, STRING, BYTE = 0x00, 0x01, 0x02, 0x84, 0x86, 0x8C, 0x07, 0x0D
_FORMAT = {ENUM: "B", SINT8: "b", UINT8: "B", UINT16: "H", UINT32: "I", UINT32Z: "I"}
_INVALID = {ENUM: 0xFF, SINT8: 0x7F, UINT8: 0xFF, UINT16: 0xFFFF, UINT32: 0xFFFFFFFF, UINT32Z: 0}

# Global message numbers
FILE_ID, SESSION, LAP, RECORD, EVENT, ACTIVITY, HRV = 0, 18, 19, 20, 21, 34, 78
HRV_PER_MESSAGE = 5  # beat-to-beat intervals per hrv message, as Garmin's devices write them
FIELD_DESCRIPTION, DEVELOPER_DATA_ID = 206, 207

# Enum values
FILE_ACTIVITY = 4
SPORT_ROWING, SUB_SPORT_INDOOR_ROWING = 15, 14
EVENT_TIMER, EVENT_SESSION, EVENT_LAP, EVENT_ACTIVITY = 0, 8, 9, 26
EVENT_TYPE_START, EVENT_TYPE_STOP, EVENT_TYPE_STOP_ALL = 0, 1, 4
LAP_TRIGGER_SESSION_END = 7
SESSION_TRIGGER_ACTIVITY_END = 0
ACTIVITY_MANUAL = 0
LAP_TRIGGER_MANUAL = 0
INTENSITY_ACTIVE, INTENSITY_WARMUP, INTENSITY_COOLDOWN, INTENSITY_RECOVERY, INTENSITY_INTERVAL = 0, 2, 3, 4, 5

# Per-stroke rowing data as developer fields, as the Rowing Data Standard lays them out (Rowing Industry
# Trade Association, github.com/Rowing-Industry-Trade-Association/rowing-data-standard, 1.0): its
# application id, protocol version and field ids, so a reader that knows the standard (intervals.icu
# among them) gets the rowing detail. (number, name, base type, scale, units, array size), as
# SmartRowBridge's fitfile.py writes them. The SmartRow samples force at fixed distances along the
# handle's travel, so the curve's abscissa is handle distance (type 2), its spacing the drive length
# over the samples between catch and finish.
FORCE_POINTS = 24
RECORD_FIELDS = [
    (0, "DriveLength", UINT16, 1, "mm", 1),
    (1, "StrokeDriveTime", UINT16, 1, "ms", 1),
    (3, "StrokeRecoveryTime", UINT16, 1, "ms", 1),
    (6, "AverageDriveForce", UINT16, 10, "N", 1),
    (7, "PeakDriveForce", UINT16, 10, "N", 1),
    (17, "PeakForcePositionNorm", UINT16, 100, "%", 1),  # of the drive
    (19, "StrokeWork", UINT16, 1, "J", 1),  # the whole stroke cycle
    (90, "InstrokeAbscissaType", UINT8, 1, "", 1),
    (91, "InstrokeSampleInterval", UINT16, 1, "mm", 1),
    (92, "InstrokePointCount", UINT8, 1, "", 1),
    (60, "HandleForceCurve", UINT16, 10, "N", FORCE_POINTS),
    (97, "TimestampMs", UINT16, 1, "ms", 1),  # past the record's own second
]
SESSION_FIELDS = [(10, "RecordingStrategy", UINT8, 1, "", 1)]
STROKE_BOUNDARY = 1  # RecordingStrategy: one record per stroke
ABSCISSA_HANDLE_DISTANCE = 2
STANDARD_APPLICATION_ID = bytes.fromhex("89e861586d475c989d467d29437f27b9")  # uuid5(DNS, "rowingdata")
STANDARD_PROTOCOL_VERSION = 1

# (field number, base type, scale[, array or string size]) per message and field name
FIELDS: dict[int, dict[str, tuple[int, ...]]] = {
    DEVELOPER_DATA_ID: {
        "application_id": (1, BYTE, 1, 16),
        "developer_data_index": (3, UINT8, 1),
        "application_version": (4, UINT32, 1),
    },
    FIELD_DESCRIPTION: {
        "developer_data_index": (0, UINT8, 1),
        "field_definition_number": (1, UINT8, 1),
        "fit_base_type_id": (2, UINT8, 1),
        "field_name": (3, STRING, 1, 32),
        "array": (4, UINT8, 1),
        "scale": (6, UINT8, 1),
        "units": (8, STRING, 1, 16),
    },
    # A planned workout (workout_file.py): the next session Claude's report suggests, ready to row
    26: {
        "sport": (4, ENUM, 1),
        "num_valid_steps": (6, UINT16, 1),
        "wkt_name": (8, STRING, 1, 32),
        "sub_sport": (11, ENUM, 1),
    },
    27: {
        "message_index": (254, UINT16, 1),
        "wkt_step_name": (0, STRING, 1, 32),
        "duration_type": (1, ENUM, 1),
        "duration_value": (2, UINT32, 1),
        "target_type": (3, ENUM, 1),
        "target_value": (4, UINT32, 1),
        "custom_target_value_low": (5, UINT32, 1),
        "custom_target_value_high": (6, UINT32, 1),
        "intensity": (7, ENUM, 1),
        "secondary_target_type": (19, ENUM, 1),
        "secondary_custom_target_value_low": (21, UINT32, 1),
        "secondary_custom_target_value_high": (22, UINT32, 1),
    },
    FILE_ID: {
        "type": (0, ENUM, 1),
        "manufacturer": (1, UINT16, 1),
        "product": (2, UINT16, 1),
        "serial_number": (3, UINT32Z, 1),
        "time_created": (4, UINT32, 1),
    },
    EVENT: {"timestamp": (253, UINT32, 1), "event": (0, ENUM, 1), "event_type": (1, ENUM, 1)},
    HRV: {"time": (0, UINT16, 1000, HRV_PER_MESSAGE)},  # beat-to-beat intervals, s
    RECORD: {
        "timestamp": (253, UINT32, 1),
        "heart_rate": (3, UINT8, 1),
        "cadence": (4, UINT8, 1),
        "temperature": (13, SINT8, 1),
        "distance": (5, UINT32, 100),
        "speed": (6, UINT16, 1000),
        "power": (7, UINT16, 1),
        "total_cycles": (19, UINT32, 1),
        "cadence256": (52, UINT16, 256),
        "cycle_length16": (87, UINT16, 100),
    },
    LAP: {
        "timestamp": (253, UINT32, 1),
        "message_index": (254, UINT16, 1),
        "event": (0, ENUM, 1),
        "event_type": (1, ENUM, 1),
        "start_time": (2, UINT32, 1),
        "total_elapsed_time": (7, UINT32, 1000),
        "total_timer_time": (8, UINT32, 1000),
        "total_distance": (9, UINT32, 100),
        "total_cycles": (10, UINT32, 1),
        "total_calories": (11, UINT16, 1),
        "avg_speed": (13, UINT16, 1000),
        "max_speed": (14, UINT16, 1000),
        "avg_heart_rate": (15, UINT8, 1),
        "max_heart_rate": (16, UINT8, 1),
        "avg_cadence": (17, UINT8, 1),
        "max_cadence": (18, UINT8, 1),
        "avg_power": (19, UINT16, 1),
        "max_power": (20, UINT16, 1),
        "intensity": (23, ENUM, 1),
        "lap_trigger": (24, ENUM, 1),
        "sport": (25, ENUM, 1),
        "sub_sport": (39, ENUM, 1),
    },
    SESSION: {
        "timestamp": (253, UINT32, 1),
        "message_index": (254, UINT16, 1),
        "event": (0, ENUM, 1),
        "event_type": (1, ENUM, 1),
        "start_time": (2, UINT32, 1),
        "sport": (5, ENUM, 1),
        "sub_sport": (6, ENUM, 1),
        "total_elapsed_time": (7, UINT32, 1000),
        "total_timer_time": (8, UINT32, 1000),
        "total_distance": (9, UINT32, 100),
        "total_cycles": (10, UINT32, 1),
        "total_calories": (11, UINT16, 1),
        "avg_speed": (14, UINT16, 1000),
        "max_speed": (15, UINT16, 1000),
        "avg_heart_rate": (16, UINT8, 1),
        "max_heart_rate": (17, UINT8, 1),
        "avg_cadence": (18, UINT8, 1),
        "max_cadence": (19, UINT8, 1),
        "avg_power": (20, UINT16, 1),
        "max_power": (21, UINT16, 1),
        "avg_temperature": (57, SINT8, 1),
        "max_temperature": (58, SINT8, 1),
        "first_lap_index": (25, UINT16, 1),
        "num_laps": (26, UINT16, 1),
        "trigger": (28, ENUM, 1),
    },
    ACTIVITY: {
        "timestamp": (253, UINT32, 1),
        "total_timer_time": (0, UINT32, 1000),
        "num_sessions": (1, UINT16, 1),
        "type": (2, ENUM, 1),
        "event": (3, ENUM, 1),
        "event_type": (4, ENUM, 1),
        "local_timestamp": (5, UINT32, 1),
    },
}

_CRC_TABLE = (
    0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
    0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
)  # fmt: skip


def crc(data: bytes, value: int = 0) -> int:
    """FIT's CRC-16, four bits at a time."""
    for byte in data:
        tmp = _CRC_TABLE[value & 0xF]
        value = (value >> 4) & 0x0FFF
        value = value ^ tmp ^ _CRC_TABLE[byte & 0xF]
        tmp = _CRC_TABLE[value & 0xF]
        value = (value >> 4) & 0x0FFF
        value = value ^ tmp ^ _CRC_TABLE[(byte >> 4) & 0xF]
    return value


def fit_time(unix: float) -> int:
    return round(unix) - FIT_EPOCH


def _encode(spec: tuple[int, ...], value: Any) -> bytes:
    """A field's bytes: value x scale, kept inside the type's range (its invalid value means "no
    data"); arrays padded with the invalid value, strings with zeros."""
    _num, base, scale, count = (*spec, 1)[:4]
    if base == STRING:
        text = str(value).encode()[: count - 1]
        return text + bytes(count - len(text))
    if base == BYTE:
        data = bytes(value)[:count]
        return data + b"\xff" * (count - len(data))
    fmt = "<" + _FORMAT[base]
    invalid = _INVALID[base]
    top = invalid - 1 if invalid else 0xFFFFFFFE
    values = list(value) if isinstance(value, list | tuple) else [value]
    out = bytearray()
    for i in range(count):
        v = values[i] if i < len(values) else None
        if v is None:
            out += struct.pack(fmt, invalid)
        else:
            out += struct.pack(fmt, max(1 if base == UINT32Z else 0, min(round(float(v) * scale), top)))
    return bytes(out)


def _size(spec: tuple[int, ...]) -> int:
    _num, base, _scale, count = (*spec, 1)[:4]
    return count if base in (STRING, BYTE) else struct.calcsize(_FORMAT[base]) * count


class FitWriter:
    """Messages in, a FIT file out. A message's fields that are None are left out; a new
    combination of fields gets its own definition (local message types 0-15, reused).
    Developer fields (of developer data index 0) are described once with developer_field(),
    then given to add() as dev={number: value}."""

    def __init__(self) -> None:
        self._data = bytearray()
        self._locals: dict[tuple[int, tuple[str, ...], tuple[int, ...]], int] = {}
        self._dev: dict[int, tuple[int, ...]] = {}

    def developer_field(self, num: int, name: str, base: int, scale: int, units: str, count: int = 1) -> None:
        self._dev[num] = (num, base, scale, count)
        self.add(
            FIELD_DESCRIPTION,
            developer_data_index=0,
            field_definition_number=num,
            fit_base_type_id=base,
            field_name=name,
            array=count if count > 1 else None,
            scale=scale,
            units=units,
        )

    def add(self, message: int, dev: dict[int, Any] | None = None, **values: Any) -> None:
        spec = FIELDS[message]
        present = tuple(name for name, value in values.items() if value is not None)
        unknown = set(present) - set(spec)
        if unknown:
            raise ValueError(f"message {message}: unknown fields {sorted(unknown)}")
        dev = dev or {}
        dev_present = tuple(num for num, value in dev.items() if value is not None)
        key = (message, present, dev_present)
        local = self._locals.get(key)
        if local is None:
            local = len(self._locals) % 16
            for old, n in list(self._locals.items()):
                if n == local:
                    del self._locals[old]  # the local type is taken over by the new definition
            self._locals[key] = local
            self._define(local, message, present, dev_present)
        record = bytearray([local])
        for name in present:
            record += _encode(spec[name], values[name])
        for num in dev_present:
            record += _encode(self._dev[num], dev[num])
        self._data += record

    def _define(self, local: int, message: int, present: Sequence[str], dev_present: Sequence[int]) -> None:
        spec = FIELDS[message]
        head = 0x40 | local | (0x20 if dev_present else 0)
        out = bytearray([head, 0, 0]) + struct.pack("<HB", message, len(present))
        for name in present:
            out += bytes([spec[name][0], _size(spec[name]), spec[name][1]])
        if dev_present:
            out.append(len(dev_present))
            for num in dev_present:
                out += bytes([num, _size(self._dev[num]), 0])
        self._data += out

    def to_bytes(self) -> bytes:
        header = struct.pack("<BBHI4s", 14, PROTOCOL_VERSION, PROFILE_VERSION, len(self._data), b".FIT")
        header += struct.pack("<H", crc(header))
        body = header + bytes(self._data)
        return body + struct.pack("<H", crc(body))


def _temperature_at(temps: list[list[float]], t: float) -> float | None:
    """The room's temperature at t: the last sample at or before it (the first before any)."""
    if not temps:
        return None
    before = [c for s, c in temps if s <= t]
    return before[-1] if before else temps[0][1]


def _speed(row: dict[str, Any], prev: dict[str, Any] | None) -> float | None:
    """m/s: from the pace if there is one, else from the power (Concept2: W = 2.8 v^3),
    else from the distance since the last stroke."""
    pace = row.get("pace_s")
    if pace:
        return 500.0 / float(pace)
    power = row.get("power_w")
    if power:
        return float((power / 2.8) ** (1 / 3))
    if prev is not None and row["t"] > prev["t"]:
        return max(0.0, float(row["distance_m"] - prev["distance_m"]) / float(row["t"] - prev["t"]))
    return None


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def strokes(record: dict[str, Any]) -> list[dict[str, Any]]:
    """A saved session's strokes as dicts (its columns, power and rate 0 when not measured,
    force_n when the source sent a force curve, on the pulley's samples: coach.on_samples), as
    activity.py and tcxfile.py take them."""
    forces = record.get("force_curves") or {}
    spacing = record.get("force_curve_cm") or {}
    times = record.get("stroke_times") or {}
    relative = bool(record.get("force_relative"))
    out = []
    for n, r in enumerate(record["rows"]):
        row = dict(zip(record["columns"], r, strict=True))
        row["power_w"] = row.get("power_w") or 0
        row["spm"] = row.get("spm") or 0
        if str(n) in forces:
            row["force_n"] = on_samples(forces[str(n)], row.get("length_cm"), spacing.get(str(n)))
            if relative:
                row["force_relative"] = True
        if str(n) in times:
            row["drive_s"], row["recovery_s"] = times[str(n)]
        out.append(row)
    return out


def whole_strokes(record: dict[str, Any]) -> list[dict[str, Any]]:
    """strokes(), with every figure of one row from one and the same stroke, as the standard asks (2.2).

    A SmartRow counts a stroke at its catch and gives the power, rate and length of a stroke after its
    finish. So a row, made when the count goes up, has those of the stroke that has just ended, while
    the force curve and the drive's times that come next belong to the new one: they go one row on.
    The power is the pulley's from finish to finish (23 Dec 2026, 394 strokes in four rows: work over
    the time between finishes within 2 %, between the catches around the stroke 4 %), as are the
    drive's times (a V3 pulley's comes a stroke late: protocols/smartrow.py puts that right as it comes
    in); the distance per stroke here is taken over that same time, not between the counts."""
    rows = strokes(record)
    if plain_name(str(record.get("source") or "")).lower() != "smartrow":
        return rows
    own = ("force_n", "drive_s", "recovery_s")
    for n in range(len(rows) - 1, -1, -1):
        for key in own:
            rows[n].pop(key, None)
            if n and key in rows[n - 1]:
                rows[n][key] = rows[n - 1][key]
        if rows[n].get("pace_s") and rows[n]["spm"]:
            rows[n]["cycle_m"] = 500.0 / rows[n]["pace_s"] * 60.0 / rows[n]["spm"]
    return rows


def _stroke_fields(stroke: dict[str, Any]) -> dict[int, Any]:
    """The stroke's rowing detail as the standard's developer fields; a value not measured is left
    out (the standard: omit, never a placeholder). (SmartRowBridge's _stroke_fields.)"""
    values: dict[int, Any] = {}
    length_mm = (stroke.get("length_cm") or 0) * 10
    if length_mm:
        values[0] = length_mm
    if stroke.get("drive_s") and stroke.get("recovery_s"):
        values[1], values[3] = round(stroke["drive_s"] * 1000), round(stroke["recovery_s"] * 1000)
    if stroke.get("power_w") and stroke.get("spm"):
        values[19] = stroke["power_w"] * min(60.0 / stroke["spm"], 10.0)
    if stroke.get("force_n"):
        force = list(stroke["force_n"])[:FORCE_POINTS]
        force += [0] * (FORCE_POINTS - len(force))
        count = drive_end(force) + 1
        curve = force[:count]
        values[17] = peak_position(force)
        if stroke.get("force_relative"):  # no unit: the standard's forces are in newton
            return values
        values.update({6: sum(curve) / count, 7: max(curve)})
        # The curve only with its axis (the standard: always together): the handle positions, catch
        # to finish evenly spaced, need the stroke's length.
        if length_mm and count > 1:
            curve += [0] * (FORCE_POINTS - count)  # InstrokePointCount says how many are the curve
            values.update({90: ABSCISSA_HANDLE_DISTANCE, 91: length_mm / (count - 1), 92: count, 60: curve})
    return values


def _lap_stats(inside: list[dict[str, Any]]) -> dict[str, Any]:
    powers = [s["power_w"] for s in inside if s["power_w"]]
    rates = [s["spm"] for s in inside if s["spm"]]
    hrs = [s["heart_rate"] for s in inside if s.get("heart_rate")]
    return {
        "avg_power": _avg(powers),
        "max_power": max(powers) if powers else None,
        "avg_cadence": _avg(rates),
        "max_cadence": max(rates) if rates else None,
        "avg_heart_rate": _avg(hrs),
        "max_heart_rate": max(hrs) if hrs else None,
    }


def build(record: dict[str, Any]) -> bytes:
    """The FIT file for a saved session (recording.py)."""
    rows = whole_strokes(record)
    if not rows:
        raise ValueError("no strokes in this session")
    t0 = float(record["started_at"])
    t_end = max(float(record.get("ended_at") or 0), t0 + rows[-1]["t"])
    totals = record["totals"]
    w = FitWriter()
    w.add(
        FILE_ID,
        type=FILE_ACTIVITY,
        manufacturer=manufacturer_for(str(record.get("source") or "")),
        product=PRODUCT,
        serial_number=int(t0) & 0xFFFFFFFF or 1,
        time_created=fit_time(t0),
    )
    w.add(
        DEVELOPER_DATA_ID,
        application_id=STANDARD_APPLICATION_ID,
        developer_data_index=0,
        application_version=STANDARD_PROTOCOL_VERSION,
    )
    for num, name, base, scale, units, count in RECORD_FIELDS + SESSION_FIELDS:
        w.developer_field(num, name, base, scale, units, count)
    w.add(EVENT, timestamp=fit_time(t0), event=EVENT_TIMER, event_type=EVENT_TYPE_START)
    speeds, prev = [], None
    temps = record.get("temperature_c") or []  # [t, degrees C] of the room
    for row in rows:
        speed = _speed(row, prev)
        if speed is not None:
            speeds.append(speed)
        step = row.get("cycle_m") or (row["distance_m"] - prev["distance_m"] if prev is not None else 0)
        at_ms = round((t0 + row["t"]) * 1000)  # whole seconds, never rounded up, and the rest beside it
        w.add(
            RECORD,
            dev={**_stroke_fields(row), 97: at_ms % 1000},
            timestamp=fit_time(at_ms // 1000),
            distance=row["distance_m"],
            speed=speed,
            power=row["power_w"] or None,
            cadence=row["spm"] or None,
            cadence256=row["spm"] or None,  # the rate to a fraction (the standard: always with cadence)
            total_cycles=row["strokes"],
            heart_rate=row.get("heart_rate") or None,
            cycle_length16=step if step > 0 else None,  # metres per stroke
            temperature=_temperature_at(temps, row["t"]),
        )
        prev = row
    # HRV: the beat-to-beat intervals of a Bluetooth strap, in order from the first stroke (readers
    # such as intervals.icu add them up from the start for DFA alpha 1 and the like)
    rr = record.get("rr_s") or []  # (after the records)
    for i in range(0, len(rr), HRV_PER_MESSAGE):
        w.add(HRV, time=rr[i : i + HRV_PER_MESSAGE])
    w.add(EVENT, timestamp=fit_time(t_end), event=EVENT_TIMER, event_type=EVENT_TYPE_STOP_ALL)

    # Laps: the coach's efforts and the rowing between them (one lap without the coach).
    coach = record.get("coach") or {}
    lap_list = activity.laps(coach, rows)
    lap_list[-1]["end"] = max(lap_list[-1]["end"], t_end - t0)
    prev_d = 0.0
    for n, (lap, inside) in enumerate(zip(lap_list, activity.lap_strokes(lap_list, rows), strict=True)):
        last = n == len(lap_list) - 1
        end_d = float(inside[-1]["distance_m"]) if inside else prev_d
        seconds = lap["end"] - lap["start"]
        w.add(
            LAP,
            timestamp=fit_time(t0 + lap["end"]),
            message_index=n,
            event=EVENT_LAP,
            event_type=EVENT_TYPE_STOP,
            start_time=fit_time(t0 + lap["start"]),
            total_elapsed_time=seconds,
            total_timer_time=seconds,
            total_distance=end_d - prev_d,  # laps add up to the session's distance
            total_cycles=len(inside),
            total_calories=activity.calories(activity.stroke_work_j(inside), seconds)
            if coach
            else totals.get("kcal"),
            avg_speed=(end_d - prev_d) / seconds if seconds > 0 else None,
            # Efforts: interval; the rowing before the first: warm-up; after the last: cool-down;
            # in between: recovery. Without the coach: active.
            intensity=INTENSITY_ACTIVE
            if not coach
            else INTENSITY_INTERVAL
            if lap["interval"]
            else INTENSITY_WARMUP
            if n == 0
            else INTENSITY_COOLDOWN
            if last
            else INTENSITY_RECOVERY,
            lap_trigger=LAP_TRIGGER_SESSION_END if last else LAP_TRIGGER_MANUAL,
            sport=SPORT_ROWING,
            sub_sport=SUB_SPORT_INDOOR_ROWING,
            **_lap_stats(inside),
        )
        prev_d = end_d

    elapsed = t_end - t0
    w.add(
        SESSION,
        dev={10: STROKE_BOUNDARY},
        timestamp=fit_time(t_end),
        message_index=0,
        event=EVENT_SESSION,
        event_type=EVENT_TYPE_STOP,
        sport=SPORT_ROWING,
        sub_sport=SUB_SPORT_INDOOR_ROWING,
        first_lap_index=0,
        num_laps=len(lap_list),
        trigger=SESSION_TRIGGER_ACTIVITY_END,
        start_time=fit_time(t0),
        total_elapsed_time=elapsed,
        total_timer_time=elapsed,
        total_distance=totals["distance_m"],
        total_cycles=totals["strokes"],
        total_calories=totals.get("kcal") or None,
        avg_speed=totals["distance_m"] / elapsed if elapsed > 0 else None,
        max_speed=max(speeds) if speeds else None,
        **_lap_stats(rows),
        avg_temperature=totals.get("avg_temperature_c"),
        max_temperature=totals.get("max_temperature_c"),
    )
    w.add(
        ACTIVITY,
        timestamp=fit_time(t_end),
        total_timer_time=elapsed,
        num_sessions=1,
        type=ACTIVITY_MANUAL,
        event=EVENT_ACTIVITY,
        event_type=EVENT_TYPE_STOP,
        local_timestamp=fit_time(t_end) + _time.localtime(t_end).tm_gmtoff,
    )
    return w.to_bytes()


# ---------------------------------------------------------------------- reading

_READ_FORMAT = {
    0: "B", 1: "b", 2: "B", 3: "h", 4: "H", 5: "i", 6: "I", 8: "f", 9: "d",
    10: "B", 11: "H", 12: "I", 13: "B", 14: "q", 15: "Q", 16: "Q",
}  # fmt: skip
_READ_INVALID = {
    0: 0xFF, 1: 0x7F, 2: 0xFF, 3: 0x7FFF, 4: 0xFFFF, 5: 0x7FFFFFFF, 6: 0xFFFFFFFF,
    10: 0, 11: 0, 12: 0, 13: 0xFF, 14: 0x7FFFFFFFFFFFFFFF, 15: 0xFFFFFFFFFFFFFFFF, 16: 0,
}  # fmt: skip


class FitError(ValueError):
    pass


def _value(raw: bytes, base: int, big: bool) -> Any:
    if base == STRING:
        text = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
        return text or None
    fmt = _READ_FORMAT.get(base)
    if fmt is None:
        return None
    size = struct.calcsize(fmt)
    if not size or len(raw) % size or not raw:
        return None
    values: list[Any] = [v[0] for v in struct.iter_unpack((">" if big else "<") + fmt, raw)]
    invalid = _READ_INVALID.get(base)
    values = [None if v == invalid or v != v else v for v in values]  # (v != v: NaN)
    if len(values) == 1:
        return values[0]
    return values if any(v is not None for v in values) else None


def read_messages(data: bytes) -> list[tuple[int, dict[int, Any]]]:
    """The messages of a FIT file, in order: (global message number, {field number: value}), raw
    (not scaled), a field that is invalid as None, arrays as lists. Developer fields are skipped.
    Raises FitError if it isn't a FIT file. Only what reading a workout file needs; the checksums
    are not checked (a damaged file fails on its structure, or gives steps that are then shown)."""
    if len(data) < 12 or data[8:12] != b".FIT":
        raise FitError("not a FIT file")
    header = data[0]
    size = struct.unpack_from("<I", data, 4)[0]
    end = min(len(data), header + size)
    pos = header
    defs: dict[int, tuple[int, bool, list[tuple[int, int, int]], int]] = {}
    out: list[tuple[int, dict[int, Any]]] = []
    try:
        while pos < end:
            head = data[pos]
            pos += 1
            if head & 0x80:  # compressed timestamp header: a data message
                local = (head >> 5) & 0x03
            elif head & 0x40:  # a definition
                local = head & 0x0F
                big = data[pos + 1] == 1
                number = struct.unpack_from(">H" if big else "<H", data, pos + 2)[0]
                count = data[pos + 4]
                pos += 5
                fields = [
                    (data[pos + 3 * i], data[pos + 3 * i + 1], data[pos + 3 * i + 2] & 0x1F)
                    for i in range(count)
                ]
                pos += 3 * count
                dev_size = 0
                if head & 0x20:
                    dev_count = data[pos]
                    dev_size = sum(data[pos + 1 + 3 * i + 1] for i in range(dev_count))
                    pos += 1 + 3 * dev_count
                defs[local] = (number, big, fields, dev_size)
                continue
            else:
                local = head & 0x0F
            if local not in defs:
                raise FitError("a message without its definition")
            number, big, fields, dev_size = defs[local]
            values: dict[int, Any] = {}
            for num, field_size, base in fields:
                values[num] = _value(data[pos : pos + field_size], base, big)
                pos += field_size
            pos += dev_size
            if pos > end:
                raise FitError("cut short")
            out.append((number, values))
    except (IndexError, struct.error) as exc:
        raise FitError(f"damaged ({exc})") from exc
    return out

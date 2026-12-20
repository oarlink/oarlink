# SPDX-License-Identifier: GPL-3.0-only
"""Bluetooth Heart Rate Service: the Heart Rate Measurement characteristic (0x2A37)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

SERVICE_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"

_HR_UINT16 = 0x01
_CONTACT_SUPPORTED = 0x04
_CONTACT_DETECTED = 0x02
_ENERGY = 0x08
_RR = 0x10


@dataclass(frozen=True)
class Measurement:
    bpm: int
    contact: bool | None  # None: the sensor cannot tell
    rr_s: tuple[float, ...] = ()  # beat-to-beat intervals in seconds (1/1024 s resolution)


BODY_SENSOR_LOCATION_UUID_16 = 0x2A38
SERVICE_UUID_16 = 0x180D
MEASUREMENT_UUID_16 = 0x2A37
LOCATION_OTHER = 0x00  # Body Sensor Location: Oarlink passes on a heart rate, it wears none itself


def encode(bpm: int) -> bytes:
    """A Heart Rate Measurement with the heart rate (8 bits up to 255 bpm) and, as a strap on the
    skin sends it, sensor contact supported and detected (apps may drop readings without it)."""
    contact = _CONTACT_SUPPORTED | _CONTACT_DETECTED
    if bpm <= 0xFF:
        return bytes([contact, bpm])
    return struct.pack("<BH", contact | _HR_UINT16, min(bpm, 0xFFFF))


def parse(data: bytes) -> Measurement:
    """Raises ValueError for a message shorter than its flags announce."""
    if len(data) < 2:
        raise ValueError("Heart Rate Measurement too short")
    flags = data[0]
    offset = 1
    if flags & _HR_UINT16:
        if len(data) < 3:
            raise ValueError("Heart Rate Measurement too short for a 16-bit value")
        bpm = struct.unpack_from("<H", data, 1)[0]
        offset = 3
    else:
        bpm = data[1]
        offset = 2
    contact = bool(flags & _CONTACT_DETECTED) if flags & _CONTACT_SUPPORTED else None
    if flags & _ENERGY:
        offset += 2
    rr: list[float] = []
    if flags & _RR:
        while offset + 2 <= len(data):
            rr.append(struct.unpack_from("<H", data, offset)[0] / 1024)
            offset += 2
    return Measurement(bpm, contact, tuple(rr))


def usable(m: Measurement) -> bool:
    """A reading worth showing: a pulse, and contact unless the sensor cannot tell."""
    return m.bpm > 0 and m.contact is not False

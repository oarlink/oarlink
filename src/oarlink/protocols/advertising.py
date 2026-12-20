# SPDX-License-Identifier: GPL-3.0-only
"""Legacy (31-byte) advertising payloads. After SmartRowBridge's advertising.py (GPL-3.0)."""

from __future__ import annotations

import struct

from . import ftms

MAX_AD_LEN = 31

_FLAGS = 0x01
_COMPLETE_16_BIT_UUIDS = 0x03
_SHORTENED_NAME = 0x08
_COMPLETE_NAME = 0x09
_SERVICE_DATA_16 = 0x16
HEART_RATE_SERVICE_16 = 0x180D


def ad(ad_type: int, data: bytes) -> bytes:
    return bytes([len(data) + 1, ad_type]) + data


GENERAL_DISCOVERABLE = ad(_FLAGS, bytes([0x06]))  # LE General Discoverable, BR/EDR not supported


def with_name(adv: bytes, name: str) -> tuple[bytes, bytes]:
    """Fit as much of the name as possible into adv; the full name goes in the scan response."""
    name_bytes = name.encode("utf-8")
    room = MAX_AD_LEN - len(adv) - 2
    if room > 0:
        short = name_bytes[:room]
        adv += ad(_COMPLETE_NAME if short == name_bytes else _SHORTENED_NAME, short)
    return adv, ad(_COMPLETE_NAME, name_bytes[: MAX_AD_LEN - 2])


def fitness_bike(name: str) -> tuple[bytes, bytes]:
    """(advertising data, scan response) of an FTMS indoor bike."""
    adv = (
        GENERAL_DISCOVERABLE
        + ad(_COMPLETE_16_BIT_UUIDS, struct.pack("<H", ftms.SERVICE_UUID_16))
        + ad(
            _SERVICE_DATA_16,
            struct.pack("<H", ftms.SERVICE_UUID_16)
            + ftms.advertising_service_data(ftms.MACHINE_TYPE_INDOOR_BIKE),
        )
    )
    return with_name(adv, name)


def fitness_rower(name: str, heart_rate: bool = False) -> tuple[bytes, bytes]:
    """(advertising data, scan response) of an FTMS rower; with heart_rate also a heart rate
    sensor, so apps that list those (CityRow Go) offer the rower as one."""
    uuids = (ftms.SERVICE_UUID_16, HEART_RATE_SERVICE_16) if heart_rate else (ftms.SERVICE_UUID_16,)
    adv = (
        GENERAL_DISCOVERABLE
        + ad(_COMPLETE_16_BIT_UUIDS, struct.pack(f"<{len(uuids)}H", *uuids))
        + ad(_SERVICE_DATA_16, struct.pack("<H", ftms.SERVICE_UUID_16) + ftms.advertising_service_data())
    )
    return with_name(adv, name)

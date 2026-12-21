# SPDX-License-Identifier: GPL-3.0-only
"""Between the SmartRow pulley (the source, on the central radio) and its copy for the
SmartRow app (on the dongle). The Quiske seat pod and its copy for the Quiske app use the same
bridge (seat_pod.py, outputs/pod_copy.py).

After SmartRowBridge (gatt_spec.py and the bypass in bridge.py, GPL-3.0): the pulley's GATT
table is described once, at the first connection, and the copy is built from it. The
pulley's notifications go to the copy untouched; the app's writes go to the pulley
untouched. While the app is attached it drives the pulley (init, polls, KEYLOCK answers)
and Oarlink only listens; when it lets go, Oarlink drives the pulley again.

No Bluetooth library is imported here, so both sides and the tests can use it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import raw_capture

log = logging.getLogger(__name__)

_BASE_UUID_SUFFIX = "-0000-1000-8000-00805f9b34fb"


@dataclass(frozen=True)
class CharSpec:
    uuid: str
    handle: int  # the pulley's handle, as BlueZ reports it
    properties: frozenset[str]  # bleak names: "read", "write", "write-without-response", "notify", ...
    value: bytes = b""  # read once, for readable characteristics


@dataclass(frozen=True)
class ServiceSpec:
    uuid: str
    characteristics: tuple[CharSpec, ...] = ()


@dataclass(frozen=True)
class PulleySnapshot:
    address: str
    name: str
    manufacturer_data: dict[int, bytes] = field(default_factory=dict)
    services: tuple[ServiceSpec, ...] = ()

    def char(self, handle: int) -> CharSpec | None:
        for service in self.services:
            for char in service.characteristics:
                if char.handle == handle:
                    return char
        return None


def short_uuid(uuid: str) -> int | None:
    """The 16-bit form of a Bluetooth-base UUID ("00001234-0000-1000-...": 0x1234), else None.
    BlueZ reports the long form; the pulley declares 16-bit UUIDs, and the copy must too."""
    uuid = uuid.lower()
    if len(uuid) == 36 and uuid.startswith("0000") and uuid.endswith(_BASE_UUID_SUFFIX):
        return int(uuid[4:8], 16)
    return None


Listener = Callable[[PulleySnapshot], None]


class PulleyBridge:
    """The meeting point of the SmartRow source and the copy; both sides plug in here."""

    def __init__(self) -> None:
        self.snapshot: PulleySnapshot | None = None
        self._listeners: list[Listener] = []
        # Set by the copy: a raw notification from the pulley, by pulley handle.
        self.to_app: Callable[[int, bytes], None] | None = None
        # Set by the source: a write from the app, by pulley handle.
        self.to_pulley: Callable[[int, bytes], None] | None = None
        # Set by the copy: True while the SmartRow app is attached (subscribed or writing).
        self.app_attached: Callable[[], bool] = lambda: False
        # Set by the source, if it wants to know: an app connected to the copy (it may attach
        # soon), and the app attached (True) or let go (False).
        self.on_app_connected: Callable[[], None] | None = None
        self.on_attach: Callable[[bool], None] | None = None
        self.forwarded = 0
        self.written = 0

    def on_snapshot(self, listener: Listener) -> None:
        self._listeners.append(listener)
        if self.snapshot is not None:
            listener(self.snapshot)

    def pulley_described(self, snapshot: PulleySnapshot) -> None:
        """The source, at the first connection: the pulley's GATT table."""
        if self.snapshot is not None:
            return  # the copy keeps the layout it was built with
        self.snapshot = snapshot
        for listener in self._listeners:
            try:
                listener(snapshot)
            except Exception:
                log.exception("Building the pulley copy failed")

    def from_pulley(self, handle: int, data: bytes) -> None:
        if self.to_app is not None:
            self.to_app(handle, data)
            self.forwarded += 1

    def from_app(self, handle: int, data: bytes) -> None:
        raw_capture.PULLEY_WRITES.add_write(handle, bytes(data))  # open point 8: kept beside the session
        if self.to_pulley is not None:
            self.to_pulley(handle, data)
            self.written += 1


def snapshot_to_json(snapshot: PulleySnapshot) -> dict[str, Any]:
    """A snapshot as JSON, to keep a device's layout across restarts (the seat pod's copy is
    offered before the pod is connected)."""
    return {
        "address": snapshot.address,
        "name": snapshot.name,
        "manufacturer_data": {str(k): v.hex() for k, v in snapshot.manufacturer_data.items()},
        "services": [
            {
                "uuid": s.uuid,
                "characteristics": [
                    {
                        "uuid": c.uuid,
                        "handle": c.handle,
                        "properties": sorted(c.properties),
                        "value": c.value.hex(),
                    }
                    for c in s.characteristics
                ],
            }
            for s in snapshot.services
        ],
    }


def snapshot_from_json(data: dict[str, Any]) -> PulleySnapshot:
    return PulleySnapshot(
        address=str(data["address"]),
        name=str(data.get("name") or ""),
        manufacturer_data={
            int(k): bytes.fromhex(v) for k, v in (data.get("manufacturer_data") or {}).items()
        },
        services=tuple(
            ServiceSpec(
                str(s["uuid"]),
                tuple(
                    CharSpec(
                        str(c["uuid"]),
                        int(c["handle"]),
                        frozenset(c["properties"]),
                        bytes.fromhex(c["value"]),
                    )
                    for c in s["characteristics"]
                ),
            )
            for s in data["services"]
        ),
    )


async def describe_services(client: Any, skip: set[str]) -> tuple[ServiceSpec, ...]:
    """A connected device's GATT table (a bleak client), in handle order, with the readable
    values read once."""
    services = []
    for service in sorted(client.services, key=lambda s: s.handle):
        if service.uuid.lower() in skip:
            continue
        chars = []
        for char in sorted(service.characteristics, key=lambda c: c.handle):
            props = frozenset(char.properties)
            value = b""
            if "read" in props:
                try:
                    value = bytes(await client.read_gatt_char(char))
                except Exception as exc:
                    log.warning("Could not read %s: %s", char.uuid, exc)
            chars.append(CharSpec(char.uuid.lower(), char.handle, props, value))
        services.append(ServiceSpec(service.uuid.lower(), tuple(chars)))
    return tuple(services)

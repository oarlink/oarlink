# SPDX-License-Identifier: GPL-3.0-only
"""Cycling Power (CPS) and Cycling Speed and Cadence (CSC): personas on the apps' radio.

For watches that take neither FTMS nor ANT+ FE-C (protocols/cycling.py). After Open Rowing
Monitor's CpsPeripheral.js and CscPeripheral.js (GPL-3.0), rewritten: with the dongle each
is a device of its own, beside the FTMS rower and the PM5; without it one of them can be
what the one advertisement offers (outputs.one_radio_profile).
"""

from __future__ import annotations

import asyncio
import logging
import struct
from typing import TYPE_CHECKING

from bumble.core import UUID
from bumble.device import Connection
from bumble.gatt import Characteristic, CharacteristicValue, Service
from bumble.profiles.gap import GenericAccessService

from ..metrics import Metrics
from ..protocols import advertising, cycling

if TYPE_CHECKING:
    from .ble import BleOutput

log = logging.getLogger(__name__)

CPS_ADDRESS = "F2:C0:57:00:00:13"  # random static, next to the PM5
CSC_ADDRESS = "F2:C0:57:00:00:14"
CPS_LABEL = "Cycling power (CPS)"
CSC_LABEL = "Speed and cadence (CSC)"
PUBLISH_INTERVAL_S = 1.0
PAYLOADS_LOGGED = 3  # the first messages to each app go in the log, then one in PAYLOADS_EVERY
PAYLOADS_EVERY = 50

_READ = Characteristic.Properties.READ
_NOTIFY = Characteristic.Properties.NOTIFY


def _uuid(n: int) -> UUID:
    return UUID.from_16_bits(n)


def advertisement(name: str, service: int, appearance: int) -> tuple[bytes, bytes]:
    adv = (
        advertising.GENERAL_DISCOVERABLE
        + advertising.ad(0x03, struct.pack("<H", service))  # complete list of 16-bit UUIDs
        + advertising.ad(0x19, struct.pack("<H", appearance))
    )
    return advertising.with_name(adv, name)


class CyclingPersona:
    single = False
    part = False  # a service of the bike (bike_ble.py): no name or Device Information of its own

    def __init__(
        self,
        cps: bool,
        name: str = "Oarlink",
        address: str | None = None,
        wheel_mm: int = cycling.WHEEL_MM,
        interval_s: float = PUBLISH_INTERVAL_S,
    ) -> None:
        self.cps = cps
        self.label = CPS_LABEL if cps else CSC_LABEL
        self.priority = 3 if cps else 4  # after the copy, the FTMS rower and the PM5
        self.name = f"{name} {'CPS' if cps else 'CSC'}"
        self.address = address or (CPS_ADDRESS if cps else CSC_ADDRESS)
        self.interval_s = interval_s
        self.revolutions = cycling.Revolutions(wheel_m=wheel_mm / 1000)
        self.updates_sent = 0
        self.own_gap = False
        self.services: list[Service] = []
        self.host: BleOutput | None = None
        self._latest: Metrics | None = None
        self._payloads_logged: dict[int, int] = {}  # connection handle -> messages sent
        self._measurement: Characteristic[bytes] = Characteristic(
            _uuid(cycling.CPS_MEASUREMENT if cps else cycling.CSC_MEASUREMENT),
            _NOTIFY,
            Characteristic.READABLE,
            b"",
        )
        self._control_point: Characteristic[bytes] = Characteristic(
            _uuid(cycling.CPS_CONTROL_POINT if cps else cycling.SC_CONTROL_POINT),
            Characteristic.Properties.WRITE | Characteristic.Properties.INDICATE,
            Characteristic.WRITEABLE,
            CharacteristicValue(write=self._on_control_point),
        )

    # ------------------------------------------------------------------ persona

    def advertisement(self) -> tuple[bytes, bytes]:
        if self.cps:
            return advertisement(self.name, cycling.CPS_SERVICE, cycling.APPEARANCE_CPS)
        return advertisement(self.name, cycling.CSC_SERVICE, cycling.APPEARANCE_CSC)

    def attach(self, host: BleOutput) -> None:
        self.host = host
        feature = Characteristic(
            _uuid(cycling.CPS_FEATURE if self.cps else cycling.CSC_FEATURE),
            _READ,
            Characteristic.READABLE,
            cycling.CPS_FEATURES if self.cps else cycling.CSC_FEATURES,
        )
        location = Characteristic(
            _uuid(cycling.SENSOR_LOCATION),
            _READ,
            Characteristic.READABLE,
            bytes([cycling.SENSOR_LOCATION_OTHER]),
        )
        service = _uuid(cycling.CPS_SERVICE if self.cps else cycling.CSC_SERVICE)
        # Device Information as Open Rowing Monitor offers it beside CPS and CSC (CpsPeripheral.js),
        # whose sensors pair with Garmin watches; a Garmin dropped Oarlink's without it (Pi test,
        # 12 December 2026) [Speculatie: the cause is not known yet].
        info = Service(
            _uuid(0x180A),
            [
                Characteristic(_uuid(0x2A24), _READ, Characteristic.READABLE, self.name.encode()),
                Characteristic(
                    _uuid(0x2A25), _READ, Characteristic.READABLE, self.address.replace(":", "").encode()
                ),
                Characteristic(_uuid(0x2A28), _READ, Characteristic.READABLE, b"1.0"),
                Characteristic(_uuid(0x2A29), _READ, Characteristic.READABLE, b"Oarlink"),
            ],
        )
        self.services = [Service(service, [self._measurement, feature, location, self._control_point])]
        if not self.part:
            self.services.append(info)
        self.own_gap = host.sets and not self.part  # with sets: its own device name; else the device's
        if self.own_gap:
            self.services.insert(0, GenericAccessService(self.name))

    def connected(self, connection: Connection) -> None:
        self._payloads_logged.pop(connection.handle, None)

    def disconnected(self, connection: Connection) -> None:
        self._payloads_logged.pop(connection.handle, None)

    def _on_control_point(self, connection: Connection, value: bytes) -> None:
        response = cycling.control_point_response(bytes(value), self.cps)
        log.info("%s: %s asks %s, not supported", self.label, connection.peer_address, bytes(value).hex())
        host = self.host
        if host is not None and host.device is not None:
            host.spawn(host.device.indicate_subscriber(connection, self._control_point, response))

    # ------------------------------------------------------------------ data

    def update(self, metrics: Metrics) -> None:
        self._latest = metrics
        self.revolutions.update(metrics)

    def measurement(self) -> bytes:
        if self.cps:
            return cycling.cps_measurement(self._latest, self.revolutions)
        return cycling.csc_measurement(self.revolutions)

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval_s)
            host = self.host
            if self._latest is None or host is None or host.device is None:
                continue
            message = self.measurement()
            for connection in host.connections(self):
                # The first few messages to each app, then one in PAYLOADS_EVERY: to check what a
                # watch or Zwift gets (13 Dec: Zwift showed 65 rpm where the Garmin showed 30)
                n = self._payloads_logged[connection.handle] = (
                    self._payloads_logged.get(connection.handle, 0) + 1
                )
                if n <= PAYLOADS_LOGGED or n % PAYLOADS_EVERY == 0:
                    m = self._latest
                    log.info(
                        "%s to %s (#%d): %s (crank %d at %.3f s, %s spm; wheel %d)",
                        self.label,
                        connection.peer_address,
                        n,
                        message.hex(),
                        self.revolutions.crank,
                        self.revolutions.crank_time,
                        m.stroke_rate_spm,
                        self.revolutions.wheel,
                    )
                try:
                    await host.device.notify_subscriber(connection, self._measurement, message)
                    self.updates_sent += 1
                except Exception as exc:
                    log.warning("%s to %s failed: %s", self.label, connection.peer_address, exc)

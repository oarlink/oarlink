# SPDX-License-Identifier: GPL-3.0-only
"""The heart rate Oarlink has (a strap by ANT+ or Bluetooth, the rower), as a heart rate sensor of
its own: "<name> HR", with its own address, offering only the standard Heart Rate service (0x180D).

Why a device of its own: on 20 Dec 2026 CityRow Go listed "Oarlink" only among the rowers, not
among the heart rate sensors, although the FTMS rower offers the Heart Rate service too (since
a658b00); it puts each device in one list. A separate device appears among the sensors.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from bumble.core import UUID
from bumble.device import Connection
from bumble.gatt import Characteristic, Service
from bumble.profiles.gap import GenericAccessService

from ..metrics import Metrics
from ..protocols import heartrate
from .cycling_ble import advertisement

if TYPE_CHECKING:
    from .ble import BleOutput

log = logging.getLogger(__name__)

DEFAULT_ADDRESS = "F2:C0:57:00:00:17"  # random static, after the pod's copy
APPEARANCE_HEART_RATE_BELT = 833  # Heart Rate Sensor: Heart Rate Belt
LABEL = "heart rate sensor"
PUBLISH_INTERVAL_S = 1.0


def _uuid(n: int) -> UUID:
    return UUID.from_16_bits(n)


class HeartRatePersona:
    label = LABEL
    priority = 6  # last: on one dongle it takes what is left after the rowing apps' devices
    single = False
    part = False

    def __init__(
        self, name: str = "Oarlink", address: str = DEFAULT_ADDRESS, interval_s: float = PUBLISH_INTERVAL_S
    ) -> None:
        self.name = f"{name} HR"
        self.address = address
        self.interval_s = interval_s
        self.own_gap = False
        self.services: list[Service] = []
        self.host: BleOutput | None = None
        self.updates_sent = 0
        self._bpm: int | None = None
        self._told: dict[int, bool] = {}  # per connection: whether it subscribes, as last logged
        self._measurement: Characteristic[bytes] = Characteristic(
            _uuid(heartrate.MEASUREMENT_UUID_16),
            Characteristic.Properties.NOTIFY,
            Characteristic.READABLE,
            b"",
        )

    def advertisement(self) -> tuple[bytes, bytes]:
        return advertisement(self.name, heartrate.SERVICE_UUID_16, APPEARANCE_HEART_RATE_BELT)

    def attach(self, host: BleOutput) -> None:
        self.host = host
        location = Characteristic(
            _uuid(heartrate.BODY_SENSOR_LOCATION_UUID_16),
            Characteristic.Properties.READ,
            Characteristic.READABLE,
            bytes([heartrate.LOCATION_OTHER]),
        )
        self.services = [Service(_uuid(heartrate.SERVICE_UUID_16), [self._measurement, location])]
        self.own_gap = host.sets
        if self.own_gap:
            self.services.insert(0, GenericAccessService(self.name))

    def connected(self, connection: Connection) -> None:
        log.info("%s: %s takes the heart rate", self.label, connection.peer_address)

    def disconnected(self, connection: Connection) -> None:
        self._told.pop(connection.handle, None)

    def update(self, metrics: Metrics) -> None:
        self._bpm = metrics.heart_rate_bpm or None

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval_s)
            host = self.host
            if self._bpm is None or host is None or host.device is None:
                continue
            message = heartrate.encode(self._bpm)
            for connection in host.connections(self):
                subscribed = bool(host.subscribed(connection, self._measurement))
                if self._told.get(connection.handle) != subscribed:
                    self._told[connection.handle] = subscribed
                    log.info(
                        "%s: %s %s the heart rate (%d bpm now; %d sent so far)",
                        self.label,
                        connection.peer_address,
                        "subscribes to" if subscribed else "does not subscribe to",
                        self._bpm,
                        self.updates_sent,
                    )
                if not subscribed:
                    continue
                try:
                    await host.device.notify_subscriber(connection, self._measurement, message)
                    self.updates_sent += 1
                except Exception as exc:
                    log.warning("%s to %s failed: %s", self.label, connection.peer_address, exc)

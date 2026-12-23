# SPDX-License-Identifier: GPL-3.0-only
"""The FTMS rower for fitness apps: a persona on the apps' radio (ble.py).

After SmartRowBridge's peripheral.py (GPL-3.0), with what its review found:

- a reset through the control point is carried out (the session resets its totals), not
  only acknowledged, and Fitness Machine Status tells the apps;
- Training Status follows the session (idle / rowing);
- Rower Data leaves out what the source does not deliver, and is split over several
  notifications when a connection's MTU is too small for one;
- each connection has its own control point state;
- with more apps, only the first one's reset counts (AppOrder).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from bumble.core import UUID
from bumble.device import Connection
from bumble.gatt import Characteristic, CharacteristicValue, Service
from bumble.profiles.gap import GenericAccessService

from ..metrics import Capabilities, Metrics, SessionState
from ..protocols import advertising, ftms, heartrate
from ..protocols.ftms import Command, ControlPoint

if TYPE_CHECKING:
    from .ble import BleOutput

log = logging.getLogger(__name__)

DEFAULT_NAME = "Oarlink"
DEFAULT_ADDRESS = "F2:C0:57:00:00:10"  # random static
BIKE_ADDRESS = "F2:C0:57:00:00:15"  # next to CPS and CSC
PUBLISH_INTERVAL_S = 1.0

CommandHandler = Callable[[Command], None]


def _uuid(n: int) -> UUID:
    return UUID.from_16_bits(n)


class AppOrder:
    """The FTMS apps in the order they came, over the rower and the bike: only the first one's reset
    counts (23 Dec 2026, David). A reset ends the session, so an app opened halfway, that starts with
    one, would cut the row in two and set the first app's numbers to 0."""

    def __init__(self) -> None:
        self._apps: list[Any] = []

    def add(self, connection: Any) -> None:
        if not any(c is connection for c in self._apps):
            self._apps.append(connection)

    def remove(self, connection: Any) -> None:
        self._apps = [c for c in self._apps if c is not connection]

    def first(self, connection: Any) -> bool:
        return bool(self._apps) and self._apps[0] is connection


class FtmsPersona:
    label = "FTMS rower"
    priority = 1
    single = False
    data_uuid = ftms.ROWER_DATA_UUID_16
    bike = False
    part = False  # a service of the bike (bike_ble.py): no name of its own

    def __init__(
        self,
        name: str = DEFAULT_NAME,
        address: str = DEFAULT_ADDRESS,
        on_command: CommandHandler = lambda _: None,
        capabilities: Callable[[], Capabilities] = Capabilities,
        interval_s: float = PUBLISH_INTERVAL_S,
        apps: AppOrder | None = None,
    ) -> None:
        self.name = name
        self.apps = apps or AppOrder()  # shared by the rower and the bike
        self.address = address
        self.on_command = on_command
        self.capabilities = capabilities
        self.interval_s = interval_s
        self.updates_sent = 0
        self.own_gap = False
        self.services: list[Service] = []
        self.host: BleOutput | None = None
        self._latest: Metrics | None = None
        self._state: SessionState | None = None
        self._control: dict[int, ControlPoint] = {}
        # Session targets an app set (ftms.TARGET_OPS): name -> (value, the Metrics when it was set),
        # for the page; the app keeps track of them itself, Oarlink's session goes on as before
        self.targets: dict[str, tuple[float | tuple[int, ...], Metrics | None]] = {}

        self._rower_data: Characteristic[bytes] = Characteristic(
            _uuid(self.data_uuid), Characteristic.Properties.NOTIFY, Characteristic.READABLE, b""
        )
        self._training_status: Characteristic[bytes] = Characteristic(
            _uuid(ftms.TRAINING_STATUS_UUID_16),
            Characteristic.Properties.READ | Characteristic.Properties.NOTIFY,
            Characteristic.READABLE,
            CharacteristicValue(
                read=lambda _c: ftms.encode_training_status(self._state or SessionState.WAITING)
            ),
        )
        self._control_point: Characteristic[bytes] = Characteristic(
            _uuid(ftms.CONTROL_POINT_UUID_16),
            Characteristic.Properties.WRITE | Characteristic.Properties.INDICATE,
            Characteristic.WRITEABLE,
            CharacteristicValue(write=self._on_control_point),
        )
        self._machine_status: Characteristic[bytes] = Characteristic(
            _uuid(ftms.MACHINE_STATUS_UUID_16), Characteristic.Properties.NOTIFY, Characteristic.READABLE, b""
        )
        self._power_range: Characteristic[bytes] = Characteristic(
            _uuid(ftms.POWER_RANGE_UUID_16),
            Characteristic.Properties.READ,
            Characteristic.READABLE,
            ftms.encode_power_range(),
        )
        self._speed_range: Characteristic[bytes] = Characteristic(
            _uuid(ftms.SPEED_RANGE_UUID_16),
            Characteristic.Properties.READ,
            Characteristic.READABLE,
            ftms.encode_speed_range(),
        )
        self._heart_rate_range: Characteristic[bytes] = Characteristic(
            _uuid(ftms.HEART_RATE_RANGE_UUID_16),
            Characteristic.Properties.READ,
            Characteristic.READABLE,
            ftms.encode_heart_rate_range(),
        )
        # The heart rate Oarlink has (a strap, ANT+, the rower), as a standard heart rate sensor: apps
        # that take heart rate only from a sensor of its own (CityRow Go, 19 Dec 2026) get it too
        self._hr_measurement: Characteristic[bytes] = Characteristic(
            _uuid(heartrate.MEASUREMENT_UUID_16),
            Characteristic.Properties.NOTIFY,
            Characteristic.READABLE,
            b"",
        )
        self._feature: Characteristic[bytes] = Characteristic(
            _uuid(ftms.FEATURE_UUID_16),
            Characteristic.Properties.READ,
            Characteristic.READABLE,
            CharacteristicValue(read=lambda _c: self._features()),
        )

    def _features(self) -> bytes:
        latest = self._latest
        return ftms.encode_features(
            self.capabilities(),
            heart_rate=latest is not None and latest.heart_rate_bpm is not None,
            bike=self.bike,
        )

    def _messages(self, m: Metrics, payload: int) -> list[bytes]:
        return ftms.encode_rower_data(m, max_payload=payload)

    # ------------------------------------------------------------------ persona

    def advertisement(self) -> tuple[bytes, bytes]:
        return advertising.fitness_rower(self.name, heart_rate=True)

    def attach(self, host: BleOutput) -> None:
        self.host = host
        self.services = [
            Service(
                _uuid(ftms.SERVICE_UUID_16),
                [
                    self._feature,
                    self._rower_data,
                    self._training_status,
                    self._control_point,
                    self._machine_status,
                    self._speed_range,
                    self._power_range,
                    self._heart_rate_range,
                ],
            )
        ]
        if not self.bike and not self.part:
            self.services.append(
                Service(
                    _uuid(heartrate.SERVICE_UUID_16),
                    [
                        self._hr_measurement,
                        Characteristic(
                            _uuid(heartrate.BODY_SENSOR_LOCATION_UUID_16),
                            Characteristic.Properties.READ,
                            Characteristic.READABLE,
                            bytes([heartrate.LOCATION_OTHER]),
                        ),
                    ],
                )
            )
        self.own_gap = host.sets and not self.part  # with sets: its own device name; else the device's
        if self.own_gap:
            self.services.insert(0, GenericAccessService(self.name))

    def connected(self, connection: Connection) -> None:
        self._control[connection.handle] = ControlPoint()
        if not self.bike:  # a watch that only reads the bike doesn't count
            self.apps.add(connection)

    def disconnected(self, connection: Connection) -> None:
        self._control.pop(connection.handle, None)
        self.apps.remove(connection)

    def _spawn(self, coro: Any) -> None:
        if self.host is not None:
            self.host.spawn(coro)

    # ------------------------------------------------------------------ control point

    def _on_control_point(self, connection: Connection, value: bytes) -> None:
        cp = self._control.setdefault(connection.handle, ControlPoint())
        response, command = cp.handle(bytes(value))
        self.apps.add(connection)
        first = self.apps.first(connection)
        if command is Command.RESET and not first:
            log.info(
                "App %s asks: reset; not done, another app was here first and goes on",
                connection.peer_address,
            )
        elif command is not None:
            log.info("App %s asks: %s", connection.peer_address, command.value)
            if command is Command.RESET:
                self.targets.clear()
            try:
                self.on_command(command)
            except Exception:
                log.exception("Handling %s failed", command.value)
        if cp.refused and cp.refused not in cp.refused_logged:  # once per request per app (Zwift repeats)
            cp.refused_logged.add(cp.refused)
            log.info(
                "App %s asks the %s to %s; not supported (a rower read by Oarlink cannot do that)",
                connection.peer_address,
                self.label,
                cp.refused,
            )
        device = self.host.device if self.host else None
        if cp.changed is not None:
            name, status_message = cp.changed
            target = cp.targets[name]
            self.targets[name] = (target, self._latest)
            log.info("App %s sets a target: %s", connection.peer_address, ftms.describe_target(name, target))
            if device is not None:
                self._spawn(device.notify_subscribers(self._machine_status, status_message))
        if response is not None and device is not None:
            self._spawn(device.indicate_subscriber(connection, self._control_point, response))
        status = (
            {
                Command.RESET: ftms.machine_status_reset(),
                Command.STOP: ftms.machine_status_stopped(paused=False),
                Command.PAUSE: ftms.machine_status_stopped(paused=True),
                Command.START: ftms.machine_status_started(),
            }.get(command)
            if command is not None
            else None
        )
        if status is not None and device is not None:
            if first:
                self._spawn(device.notify_subscribers(self._machine_status, status))
            else:  # the answer to its own request: the first app must not take it for its own session
                self._spawn(device.notify_subscriber(connection, self._machine_status, status))

    def targets_text(self) -> list[str]:
        """The targets an app set, with what is left of them: 'distance 2000 m: 1260 m to go'."""
        now = self._latest
        out = []
        for name, (value, at) in self.targets.items():
            text = ftms.describe_target(name, value)
            if now is not None and at is not None and not isinstance(value, tuple):
                done = {
                    "distance": now.distance_m - at.distance_m,
                    "time": now.elapsed_s - at.elapsed_s,
                    "energy": now.energy_kcal - at.energy_kcal,
                }.get(name)
                if done is not None:
                    left = max(0.0, float(value) - done)
                    if name == "time":
                        text += f": {int(left) // 60}:{int(left) % 60:02d} to go"
                    else:
                        text += f": {left:.0f} {'m' if name == 'distance' else 'kcal'} to go"
            out.append(text)
        return out

    # ------------------------------------------------------------------ data

    def update(self, metrics: Metrics) -> None:
        self._latest = metrics
        if metrics.state is not self._state:
            self._state = metrics.state
            device = self.host.device if self.host else None
            if device is not None:
                self._spawn(
                    device.notify_subscribers(
                        self._training_status, ftms.encode_training_status(metrics.state)
                    )
                )

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval_s)
            m = self._latest
            host = self.host
            if m is None or host is None or host.device is None:
                continue
            for connection in host.connections(self):
                payload = getattr(connection, "att_mtu", 23) - 3
                try:
                    for message in self._messages(m, payload):
                        await host.device.notify_subscriber(connection, self._rower_data, message)
                    if m.heart_rate_bpm and not self.bike and not self.part:
                        await host.device.notify_subscriber(
                            connection, self._hr_measurement, heartrate.encode(m.heart_rate_bpm)
                        )
                    self.updates_sent += 1
                except Exception as exc:
                    log.warning("%s data to %s failed: %s", self.label, connection.peer_address, exc)


class FtmsBikePersona(FtmsPersona):
    """The same rowing as an FTMS indoor bike, for bike apps and bike activities on a watch: speed
    from the pace, cadence = stroke rate, power and distance as rowed. Its own device, "<name> Bike";
    reset and start through the control point as the rower."""

    label = "FTMS bike"
    priority = 5  # after the copy, the FTMS rower, the PM5, CPS and CSC
    data_uuid = ftms.INDOOR_BIKE_DATA_UUID_16
    bike = True

    def __init__(self, name: str = DEFAULT_NAME, **kw: Any) -> None:
        kw.setdefault("address", BIKE_ADDRESS)
        super().__init__(name=f"{name} Bike", **kw)

    def advertisement(self) -> tuple[bytes, bytes]:
        return advertising.fitness_bike(self.name)

    def _messages(self, m: Metrics, payload: int) -> list[bytes]:
        return [ftms.encode_indoor_bike_data(m)]

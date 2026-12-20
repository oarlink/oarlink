# SPDX-License-Identifier: GPL-3.0-only
"""The bike: one device, "<name> Bike", with the cycling services the settings turn on.

FTMS indoor bike (ftms_ble.FtmsBikePersona) for bike apps such as Zwift, Cycling Power (CPS)
and Cycling Speed and Cadence (CSC) for watches without rowing (cycling_ble.py), all on one
address, as a smart trainer offers them.

Why one device (Pi test of 16 December 2026): as three devices on one dongle, a Garmin Fenix
paired with CPS and with CSC, and dropped both from its sensors. Bumble hands every device on a
radio the radio's own identity address when pairing (bumble/smp.py), and keeps one key per
watch and radio, so the second pairing overwrote the first and the watch held two sensors
claiming one identity. One device has one identity and one key. Zwift also showed "Oarlink
Bike" and "Oarlink CSC" side by side for cadence, which was confusing.

[Niet geverifieerd: whether every app and watch takes a device with all three; smart trainers
offer FTMS and CPS together, and an app takes the service it knows.]
"""

from __future__ import annotations

import asyncio
import struct
from typing import TYPE_CHECKING, Any, cast

from bumble.core import UUID
from bumble.device import Connection
from bumble.gatt import Characteristic, Service
from bumble.profiles.gap import GenericAccessService

from ..metrics import Metrics
from ..protocols import advertising, cycling, ftms
from .cycling_ble import CyclingPersona
from .ftms_ble import BIKE_ADDRESS, FtmsBikePersona

if TYPE_CHECKING:
    from .ble import BleOutput

BIKE_LABEL = "Bike"

_READ = Characteristic.Properties.READ


def _uuid(n: int) -> UUID:
    return UUID.from_16_bits(n)


class _PartHost:
    """The radio as a part sees it: its connections are the bike's."""

    def __init__(self, host: BleOutput, owner: BikePersona) -> None:
        self._host = host
        self._owner = owner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._host, name)

    def connections(self, persona: Any = None) -> list[Connection]:
        return self._host.connections(self._owner if persona is not None else None)


class BikePersona:
    label = BIKE_LABEL
    priority = 3  # after the copy, the FTMS rower and the PM5
    single = False

    def __init__(
        self,
        name: str = "Oarlink",
        ftms_bike: FtmsBikePersona | None = None,
        cps: CyclingPersona | None = None,
        csc: CyclingPersona | None = None,
        address: str = BIKE_ADDRESS,
    ) -> None:
        self.parts: list[Any] = [p for p in (ftms_bike, cps, csc) if p is not None]
        if not self.parts:
            raise ValueError("The bike needs FTMS, CPS or CSC")
        for part in self.parts:
            part.part = True
            part.address = address
        self.ftms = ftms_bike
        self.label = f"{BIKE_LABEL} ({', '.join(self.offers)})"
        self.name = f"{name} Bike"
        self.address = address
        self.own_gap = False
        self.services: list[Service] = []
        self.host: BleOutput | None = None

    @property
    def offers(self) -> list[str]:
        """What the bike offers, for the log and the page: ['FTMS', 'CPS', 'CSC']."""
        return ["FTMS" if isinstance(p, FtmsBikePersona) else "CPS" if p.cps else "CSC" for p in self.parts]

    # ------------------------------------------------------------------ persona

    def advertisement(self) -> tuple[bytes, bytes]:
        uuids = [
            ftms.SERVICE_UUID_16
            if isinstance(p, FtmsBikePersona)
            else cycling.CPS_SERVICE
            if p.cps
            else cycling.CSC_SERVICE
            for p in self.parts
        ]
        adv = advertising.GENERAL_DISCOVERABLE + advertising.ad(0x03, struct.pack(f"<{len(uuids)}H", *uuids))
        if self.ftms is not None:
            adv += advertising.ad(
                0x16,
                struct.pack("<H", ftms.SERVICE_UUID_16)
                + ftms.advertising_service_data(ftms.MACHINE_TYPE_INDOOR_BIKE),
            )
        else:
            appearance = cycling.APPEARANCE_CPS if self.parts[0].cps else cycling.APPEARANCE_CSC
            adv += advertising.ad(0x19, struct.pack("<H", appearance))
        return advertising.with_name(adv, self.name)

    def attach(self, host: BleOutput) -> None:
        self.host = host
        view = cast("BleOutput", _PartHost(host, self))
        for part in self.parts:
            part.attach(view)
        # Device Information as Open Rowing Monitor offers it beside CPS and CSC; a Garmin dropped
        # Oarlink's CPS without it (12 December 2026).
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
        self.services = [s for part in self.parts for s in part.services] + [info]
        self.own_gap = host.sets  # with sets: its own device name; else the device's
        if self.own_gap:
            self.services.insert(0, GenericAccessService(self.name))

    def connected(self, connection: Connection) -> None:
        for part in self.parts:
            part.connected(connection)

    def disconnected(self, connection: Connection) -> None:
        for part in self.parts:
            part.disconnected(connection)

    def targets_text(self) -> list[str]:
        return self.ftms.targets_text() if self.ftms is not None else []

    # ------------------------------------------------------------------ data

    def update(self, metrics: Metrics) -> None:
        for part in self.parts:
            part.update(metrics)

    async def run(self) -> None:
        await asyncio.gather(*(part.run() for part in self.parts))

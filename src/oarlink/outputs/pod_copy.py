# SPDX-License-Identifier: GPL-3.0-only
"""The copy of the Quiske seat pod, for the Quiske app (Bumble, on a dongle).

The pod takes one connection at a time. With the copy, Oarlink holds that connection and the
Quiske app connects to the copy instead: the pod's GATT table is copied (seat_pod.py describes it
once and keeps it in a file, so the copy is there before the pod is connected), the app's writes
go to the pod untouched and the pod's notifications to the app untouched, as with the SmartRow
pulley's copy (pulley_copy.py). While the app is attached it drives the pod and Oarlink only
reads along; when it lets go, Oarlink drives the pod again.

The Quiske app asks for the pod at each session: pick "<pod's name> Oarlink" there, not the pod.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from ..protocols import advertising
from ..pulley import PulleyBridge, PulleySnapshot
from .pulley_copy import PulleyCopy

if TYPE_CHECKING:
    from .ble import BleOutput

log = logging.getLogger(__name__)

DEFAULT_ADDRESS = "F2:C0:57:00:00:16"  # random static, after the bike
SERVICE = "326a9000-85cb-9195-d9dd-464cfbbae75a"  # MetaWear (seat_pod.SERVICE)
_COMPLETE_128_BIT_UUIDS = 0x07


def copy_name(snapshot: PulleySnapshot) -> str:
    """The pod's name with " Oarlink": in the app's list it must differ from the pod itself."""
    return f"{(snapshot.name or 'MetaWear').strip()} Oarlink"


def advertisement(name: str, manufacturer_data: dict[int, bytes]) -> tuple[bytes, bytes]:
    """(advertising data, scan response): the MetaWear service as the app looks for it, as much of
    the name as fits, and in the scan response the full name and the pod's manufacturer data."""
    service = bytes.fromhex(SERVICE.replace("-", ""))[::-1]  # little endian on the air
    adv = advertising.GENERAL_DISCOVERABLE + advertising.ad(_COMPLETE_128_BIT_UUIDS, service)
    adv, scan_rsp = advertising.with_name(adv, name)
    for company_id, payload in manufacturer_data.items():
        entry = advertising.ad(0xFF, company_id.to_bytes(2, "little") + payload)
        if len(scan_rsp) + len(entry) <= advertising.MAX_AD_LEN:
            scan_rsp += entry
    return adv, scan_rsp


class PodCopy(PulleyCopy):
    label = "copy of the seat pod"
    priority = 4  # after the rowing apps' devices: on one dongle it takes what is left
    single = True
    app = "Quiske app"
    original = "seat pod"

    def __init__(
        self, bridge: PulleyBridge, snapshot: PulleySnapshot, address: str = DEFAULT_ADDRESS
    ) -> None:
        super().__init__(bridge, snapshot, address)
        self.name = copy_name(snapshot)

    def advertisement(self) -> tuple[bytes, bytes]:
        return advertisement(self.name, self.snapshot.manufacturer_data)


def offer(host: BleOutput, bridge: PulleyBridge, address: str = DEFAULT_ADDRESS) -> None:
    """Add the copy to this radio as soon as the pod's layout is known."""

    async def add(snapshot: PulleySnapshot) -> None:
        await host.ready.wait()
        if not host.sets:
            log.warning("This radio has no extended advertising: no copy of the seat pod for the Quiske app")
            return
        if await host.add_persona(PodCopy(bridge, snapshot, address)):
            log.info("The Quiske app can use the copy of the seat pod: pick %r there", copy_name(snapshot))

    listener: Callable[[PulleySnapshot], None] = lambda snapshot: host.spawn(add(snapshot))  # noqa: E731
    bridge.on_snapshot(listener)

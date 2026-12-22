# SPDX-License-Identifier: GPL-3.0-only
"""Bluetooth links that an Oarlink that was killed left behind in BlueZ.

BlueZ keeps a connection after the program that made it has ended. The device then advertises no
more (or refuses a second connection), so the next Oarlink does not find it: measured on the Pi on
22 December 2026 with the seat pod, and seen that morning with a Polar H10 after a restart. A normal
stop lets every link go (ble_link.py, smartrow_ble.py); this is for the other endings, a crash or a
kill. Only devices Oarlink itself has used are let go, so another program's links stay.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from ..waiting import within

log = logging.getLogger(__name__)

DEVICE = "org.bluez.Device1"
TIMEOUT_S = 10.0


def left_behind(objects: dict[str, dict[str, Any]], addresses: set[str]) -> list[tuple[str, str]]:
    """(D-Bus path, address) of the connected devices among BlueZ's objects that are ours."""
    out = []
    for path, interfaces in objects.items():
        device = interfaces.get(DEVICE) or {}

        def value(key: str, props: dict[str, Any] = device) -> Any:
            v = props.get(key)
            return getattr(v, "value", v)  # a D-Bus Variant, or plain in the tests

        address = str(value("Address") or "").upper()
        if value("Connected") and address in addresses:
            out.append((path, address))
    return out


async def release(addresses: set[str]) -> int:
    """Disconnect them; how many. Never stops Oarlink from starting."""
    if not addresses or sys.platform != "linux":
        return 0
    try:
        return await within(_release(addresses), TIMEOUT_S)
    except Exception as exc:
        log.warning("Could not check for Bluetooth links left behind: %s", exc or type(exc).__name__)
        return 0


async def _release(addresses: set[str]) -> int:
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus

    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        reply = await bus.call(
            Message(
                destination="org.bluez",
                path="/",
                interface="org.freedesktop.DBus.ObjectManager",
                member="GetManagedObjects",
            )
        )
        if reply is None or reply.message_type is MessageType.ERROR:
            return 0  # no BlueZ running
        links = left_behind(reply.body[0], addresses)
        for path, address in links:
            await bus.call(Message(destination="org.bluez", path=path, interface=DEVICE, member="Disconnect"))
            log.info("Let go of %s, still connected from before this start", address)
        return len(links)
    finally:
        bus.disconnect()

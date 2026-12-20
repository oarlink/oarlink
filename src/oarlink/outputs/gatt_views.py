# SPDX-License-Identifier: GPL-3.0-only
"""Per-device views of the one GATT database on the dongle.

From SmartRowBridge's gatt_views.py (GPL-3.0). Bumble keeps one attribute database per
controller, so every virtual device (the FTMS rower, the pulley copy) would show every
service. A fitness app could then subscribe to the copy and be taken for the SmartRow
app (SmartRowBridge review finding 1). Here every connection sees only the services of
the device it connected to; the connection's own address (Connection.self_address) says
which advertising set it came in on.

How: while an ATT request from a bearer is handled (a context variable carries the
bearer into the tasks the request starts), the server's `attributes` is a filtered view
and `get_attribute` refuses hidden handles, so discovery, reads, writes and subscriptions
all see only the device's own services. Notifications follow subscriptions, so they need
nothing extra.
"""

from __future__ import annotations

import contextvars
from collections.abc import Callable
from typing import Any

from bumble import gatt_server

_bearer: contextvars.ContextVar[Any] = contextvars.ContextVar("oarlink_gatt_bearer", default=None)

Hidden = Callable[[Any], set[int]]  # bearer -> handles it may not see


def connection_of(bearer: Any) -> Any:
    """The Connection behind an ATT bearer (itself, or an EATT channel's connection)."""
    return bearer if hasattr(bearer, "self_address") else getattr(bearer, "connection", None)


class ViewServer(gatt_server.Server):
    oarlink_hidden: Hidden | None = None

    @property
    def attributes(self) -> Any:
        full = self.__dict__["attributes"]
        bearer = _bearer.get()
        if bearer is None or self.oarlink_hidden is None:
            return full
        hidden = self.oarlink_hidden(bearer)
        return [a for a in full if a.handle not in hidden] if hidden else full

    @attributes.setter
    def attributes(self, value: Any) -> None:
        self.__dict__["attributes"] = value

    def get_attribute(self, handle: int) -> Any:
        bearer = _bearer.get()
        if bearer is not None and self.oarlink_hidden is not None and handle in self.oarlink_hidden(bearer):
            return None
        return super().get_attribute(handle)

    def on_gatt_pdu(self, bearer: Any, att_pdu: Any) -> None:
        token = _bearer.set(bearer)  # tasks the handler starts inherit it
        try:
            super().on_gatt_pdu(bearer, att_pdu)
        finally:
            _bearer.reset(token)


def install(server: gatt_server.Server, hidden: Hidden) -> None:
    """Turn the device's server into a ViewServer that hides `hidden(bearer)` handles."""
    server.__class__ = ViewServer
    server.oarlink_hidden = hidden  # type: ignore[attr-defined]


def handles(service: Any) -> set[int]:
    """Every attribute handle in a service (its declaration to its group end)."""
    return set(range(service.handle, service.end_group_handle + 1))

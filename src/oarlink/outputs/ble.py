# SPDX-License-Identifier: GPL-3.0-only
"""The radio for the apps (Bumble, the peripheral role) and the devices it offers.

After SmartRowBridge's peripheral.py (GPL-3.0). One Bumble device on one radio offers
one or more virtual devices ("personas"): the FTMS rower for fitness apps, the PM5 for
Concept2 apps, and with a SmartRow as the source the copy of the pulley for the SmartRow
app.

With extended advertising (the dongle), each persona is its own advertising set with its
own address, and each connection sees only the services of the persona it connected to
(gatt_views.py), so an app never sees, or is taken for, another persona. Without it (the
Pi's built-in radio), one legacy advertisement offers one persona only: the setting
outputs.one_radio_profile picks FTMS or PM5 (decision of 11 December 2026).

An enabled advertising set takes a place in the radio's few connections too
(SmartRowBridge, 4 December 2026), so the sets are budgeted in order of priority: the copy
first (one SmartRow app), then the FTMS rower, then the PM5.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any, Protocol

from bumble import hci
from bumble.device import (
    AdvertisingEventProperties,
    AdvertisingParameters,
    AdvertisingSet,
    Connection,
    Device,
)
from bumble.gatt import GATT_GENERIC_ACCESS_SERVICE, Service
from bumble.pairing import PairingConfig, PairingDelegate
from bumble.transport import open_transport

from ..metrics import Metrics
from ..waiting import within
from . import gatt_views

log = logging.getLogger(__name__)

ADVERTISING_INTERVAL_MS = 100  # Bumble's default (1 s) makes phones slow to find it
POWER_ON_S = 15.0  # a radio that hasn't answered its reset by then won't (21 Dec 2026)
MAX_CONNECTIONS = 3  # the UB500 holds about three (SmartRowBridge, 4 Dec 2026)
# the radio itself while it has no device to offer yet (random static, after the heart rate sensor)
WAITING_ADDRESS = "F2:C0:57:00:00:18"


class Persona(Protocol):
    """One virtual device. attach() builds `services`; with sets these include its own
    Generic Access service (own_gap), so an app reads the persona's name, not the device's
    default one (named after the first persona, and then hidden)."""

    label: str
    name: str
    address: str
    priority: int  # lower goes first when advertising sets compete for connections
    single: bool  # one app at a time: stop advertising while one is connected
    own_gap: bool
    services: list[Service]

    def advertisement(self) -> tuple[bytes, bytes]: ...

    def attach(self, host: BleOutput) -> None: ...

    def connected(self, connection: Connection) -> None: ...

    def disconnected(self, connection: Connection) -> None: ...

    def update(self, metrics: Metrics) -> None: ...

    async def run(self) -> None: ...


def _targets(persona: Any) -> list[str]:
    """Session targets an app set on this persona (FTMS), as text for the page."""
    texts = getattr(persona, "targets_text", None)
    return texts() if callable(texts) else []


class BleOutput:
    name = "ble"

    def __init__(
        self,
        personas: list[Persona],
        transport: str | None = None,
        hci_source: Any = None,
        hci_sink: Any = None,
        max_connections: int = MAX_CONNECTIONS,
        use_sets: bool | None = None,
        keys_file: str | None = None,
        on_lost: Callable[[], None] | None = None,
    ) -> None:
        """`personas` are offered from the start; add_persona adds one later (the copy).
        With one legacy advertisement only the first persona is offered. `use_sets` None:
        sets when the radio has extended advertising (tests force it either way).
        None at all: the radio waits for the copies, which come once their original is found.
        `on_lost`: called once when the radio stops answering (the dongle reset or unplugged)."""
        if transport is None and hci_source is None:
            raise ValueError("BleOutput needs a transport or an HCI source and sink")
        self.transport_spec = transport
        self.max_connections = max_connections
        self.use_sets = use_sets
        self.keys_file = keys_file
        self.ready = asyncio.Event()  # set once the radio is on and `sets` is known
        self.personas: list[Persona] = []
        self.device: Device | None = None
        self.sets = False  # extended advertising sets rather than one legacy advertisement
        self._initial = personas
        self._hci = (hci_source, hci_sink)
        self._transport: Any = None
        self._sets_of: dict[int, AdvertisingSet] = {}  # id(persona) -> its set
        self._hidden_logged: list[str] = []  # personas last logged as without a place
        self._tasks: set[asyncio.Task[Any]] = set()
        self._default_gap: Service | None = None
        self.on_lost = on_lost
        self.lost = False
        self._stopping = False

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        source, sink = self._hci
        if self.transport_spec is not None:
            self._transport = await open_transport(self.transport_spec)
            source, sink = self._transport.source, self._transport.sink
            guard_hci_socket(source)
        if isinstance(getattr(source, "terminated", None), asyncio.Future):
            self.spawn(self._watch(source.terminated))
        first = self._initial[0] if self._initial else None
        name, address = (first.name, first.address) if first else ("Oarlink", WAITING_ADDRESS)
        self.device = Device.with_hci(name, hci.Address(address), source, sink)
        if self.keys_file:
            # Bonds kept across restarts (SmartRowBridge b407af2): watches such as a Garmin pair
            # with their sensors, and with keys in memory only a restart left the watch holding a
            # key Oarlink had forgotten. Read at power_on; the file appears on the first bond.
            self.device.config.keystore = f"JsonKeyStore:{self.keys_file}"
        # Pair without handing out an identity key: Bumble would give every device on this radio
        # the dongle's own public address as its identity, and a watch that paired then looked
        # for that address and never found the device again (Garmin Fenix with Oarlink Bike,
        # 16 December 2026: paired, lost after 13 s, "searching" since). Without it, the
        # address each device advertises with (random static) is its identity.
        self.device.pairing_config_factory = _pairing_config
        self.device.on("connection", self._on_connection)
        try:
            # 21 Dec 2026: the Pi's built-in radio (on its UART) gave no answer to the reset that
            # starts it, and Bumble waits for that without end: the radio and all of Oarlink hung
            # for 10 minutes, until someone stopped it. Now it fails, and the page says so.
            await within(self.device.power_on(), POWER_ON_S)
        except TimeoutError:
            if self._transport is not None:
                with contextlib.suppress(Exception):
                    await self._transport.close()
            raise RuntimeError(
                f"the radio {self.transport_spec or ''} did not answer when switched on; "
                "restart the Pi if this stays"
            ) from None
        can = bool(self.device.supports_le_extended_advertising)
        self.sets = can if self.use_sets is None else self.use_sets and can
        if self.sets:
            gatt_views.install(self.device.gatt_server, self._hidden)
            self._default_gap = next(
                (s for s in self.device.gatt_server.services if s.uuid == GATT_GENERIC_ACCESS_SERVICE), None
            )
            for persona in self._initial:
                await self.add_persona(persona)
        elif first is not None:
            if len(self._initial) > 1:
                log.warning("This radio has no extended advertising: only %s is offered", first.label)
            await self._add(first)
        self.ready.set()
        await self._update_advertising()

    async def _watch(self, terminated: asyncio.Future[Any]) -> None:
        await asyncio.shield(terminated)  # stop() cancels this task, not Bumble's future
        if self._stopping:
            return
        self.lost = True
        log.error("The radio for the apps (%s) stopped answering", self.transport_spec or "test radio")
        if self.on_lost is not None:
            self.on_lost()

    async def stop(self) -> None:
        self._stopping = True
        for task in list(self._tasks):
            task.cancel()
        if self._transport is not None:
            await self._transport.close()
            self._transport = None

    async def add_persona(self, persona: Persona) -> bool:
        """Offer one more device; False when the radio cannot (no sets left, or legacy)."""
        device = self.device
        if device is None or not self.sets:
            return False
        adv, scan_rsp = persona.advertisement()
        try:
            adv_set = await device.create_advertising_set(
                advertising_parameters=_set_parameters(),
                random_address=hci.Address(persona.address),
                advertising_data=adv,
                scan_response_data=scan_rsp,
                auto_start=False,
            )
        except Exception as exc:
            log.warning("No advertising set for %s: %s", persona.label, exc)
            return False
        self._sets_of[id(persona)] = adv_set
        await self._add(persona)
        log.info("%s %r advertising at %s", persona.label, persona.name, persona.address)
        await self._update_advertising()
        return True

    async def _add(self, persona: Persona) -> None:
        assert self.device is not None
        persona.attach(self)  # builds its services, knowing whether sets are in use
        self.device.add_services(persona.services)
        self.personas.append(persona)
        self.personas.sort(key=lambda p: p.priority)
        self.spawn(persona.run())
        if not self.sets:
            log.info("%s %r advertising at %s", persona.label, persona.name, persona.address)

    def spawn(self, coro: Any) -> None:
        """Run a coroutine in the background, keeping a reference until it is done."""
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------ connections

    def persona_of(self, connection: Any) -> Persona | None:
        if not self.sets:
            return self.personas[0] if self.personas else None
        own = str(getattr(connection, "self_address", "")).upper()
        return next((p for p in self.personas if own.startswith(p.address.upper())), None)

    def connections(self, persona: Persona | None = None) -> list[Connection]:
        """The apps' connections, all or those of one persona."""
        # not the radio's own links to a source, when the sources share this radio (ble_backend)
        every = [c for c in (self.device.connections.values() if self.device else []) if not _ours(c)]
        if persona is None:
            return every
        return [c for c in every if self.persona_of(c) is persona]

    def _hidden(self, bearer: Any) -> set[int]:
        """The handles a connection may not see: the other personas' services."""
        mine = self.persona_of(gatt_views.connection_of(bearer))
        hidden: set[int] = set()
        for persona in self.personas:
            if persona is not mine:
                for service in persona.services:
                    hidden |= gatt_views.handles(service)
        if mine is not None and mine.own_gap and self._default_gap is not None:
            hidden |= gatt_views.handles(self._default_gap)
        return hidden

    def _on_connection(self, connection: Connection) -> None:
        if _ours(connection):
            return  # a source this radio reads (ble_backend), not an app
        persona = self.persona_of(connection)
        label = persona.label if persona else "unknown device"
        log.info(
            "App connected to the %s: %s (%d connection(s))",
            label,
            connection.peer_address,
            len(self.connections()),
        )
        if persona is not None:
            persona.connected(connection)

        def on_disconnection(reason: int) -> None:
            log.info(
                "App disconnected from the %s: %s (reason 0x%02X)", label, connection.peer_address, reason
            )
            if persona is not None:
                persona.disconnected(connection)
            self.spawn(self._update_advertising())

        connection.on("disconnection", on_disconnection)
        # Watches pair with their sensors; whether that works shows here (Garmin, Pi test of
        # 12 December 2026).
        connection.on(
            "pairing_start", lambda: log.info("%s: %s starts pairing", label, connection.peer_address)
        )
        connection.on("pairing", lambda _keys: log.info("%s: paired with %s", label, connection.peer_address))
        connection.on(
            "pairing_failure",
            lambda reason: log.warning(
                "%s: pairing with %s failed (%s)", label, connection.peer_address, reason
            ),
        )
        self.spawn(self._update_advertising())

    async def _update_advertising(self) -> None:
        device = self.device
        if device is None:
            return
        await asyncio.sleep(0.2)  # let the controller settle after a (dis)connection
        if self.sets:
            await self._update_sets()
            return
        want = bool(self.personas) and len(self.connections()) < self.max_connections
        try:
            if want and not device.is_advertising:
                adv, scan_rsp = self.personas[0].advertisement()
                await device.start_advertising(
                    advertising_data=adv,
                    scan_response_data=scan_rsp,
                    advertising_interval_min=ADVERTISING_INTERVAL_MS,
                    advertising_interval_max=ADVERTISING_INTERVAL_MS,
                )
            elif not want and device.is_advertising:
                await device.stop_advertising()
        except Exception as exc:
            log.warning("Advertising update failed: %s", exc)

    async def _update_sets(self) -> None:
        """Each persona advertises while it may take a connection, in order of priority; those
        without an app first, so a second app for one persona never keeps another persona
        hidden (13 Dec: the Garmin on CPS left no place for the bike, so Zwift never saw it)."""
        room = self.max_connections - len(self.connections())
        wanted: list[tuple[Persona, Any, bool]] = []
        with_sets = [p for p in self.personas if id(p) in self._sets_of]
        first = [p for p in with_sets if not self.connections(p)]
        later = [p for p in with_sets if self.connections(p) and not p.single]
        hidden = []
        for persona in first + later:
            want = room > 0
            if want:
                room -= 1
            elif persona in first:
                hidden.append(persona.label)
            wanted.append((persona, self._sets_of[id(persona)], want))
        wanted += [(p, self._sets_of[id(p)], False) for p in with_sets if p not in first + later]
        if hidden and hidden != self._hidden_logged:
            log.warning(
                "No place to advertise %s: the dongle holds %d connections. A second dongle takes "
                "the cycling profiles; or turn off profiles you don't use",
                ", ".join(hidden),
                self.max_connections,
            )
        self._hidden_logged = hidden
        # Stops before starts: an enabled set holds a place, so starting one before another
        # is stopped asks the dongle for one place too many (CONNECTION_LIMIT_EXCEEDED, Pi
        # test of 12 December 2026).
        for start in (False, True):
            for persona, adv_set, want in wanted:
                if want != start or want == adv_set.enabled:
                    continue
                try:
                    await (adv_set.start() if want else adv_set.stop())
                except Exception as exc:
                    log.warning("Advertising update for %s failed: %s", persona.label, exc)

    # ------------------------------------------------------------------ data

    def update(self, metrics: Metrics) -> None:
        for persona in self.personas:
            persona.update(metrics)

    def _state(self, persona: Persona) -> str:
        """What the page shows for a device: connected, advertising, no place (the dongle is
        full), or waiting (not offered yet, or a radio without sets offers another)."""
        if self.connections(persona):
            return "connected"
        adv_set = self._sets_of.get(id(persona))
        if adv_set is not None and adv_set.enabled:
            return "advertising"
        if persona.label in self._hidden_logged:
            return "no place"
        return "waiting"

    def status(self) -> dict[str, Any]:
        radio = (self.transport_spec or "").replace("hci-socket:", "hci")
        return {
            "sets": self.sets,
            "radio": radio,
            "places": self.max_connections,
            "in_use": len(self.connections()) if self.device is not None else 0,
            "devices": [
                {
                    "label": p.label,
                    "name": p.name,
                    "address": p.address,
                    "apps": len(self.connections(p)),
                    "radio": radio,
                    "state": self._state(p),
                    **({"targets": targets} if (targets := _targets(p)) else {}),
                }
                for p in self.personas
            ],
        }

    def subscribed(self, connection: Connection, characteristic: Any) -> bool:
        """Whether this connection asked for notifications or indications of it."""
        if self.device is None:
            return False
        cccd = self.device.gatt_server.subscribers.get(connection, {}).get(characteristic.handle)
        return cccd is not None and len(cccd) == 2 and bool(cccd[0] & 0x03)


def _ours(connection: Any) -> bool:
    """A link this radio made itself, as central, to read a source."""
    return getattr(connection, "role", None) == hci.Role.CENTRAL


def guard_hci_socket(source: Any) -> None:
    """Bumble's hci-socket source (0.0.236 to 0.0.238) reads in a loop callback that catches only
    BlockingIOError. When the dongle goes (15 Dec 2026: "command tx timeout", then a USB reset that
    brought it back as another hciN) the read fails with BrokenPipeError or ENODEV: asyncio logs it,
    the transport is never marked lost, and the apps radio stays dead until a restart. Read through
    a wrapper that ends the transport on such an error. Other sources are left alone."""
    recv = getattr(source, "recv_until_would_block", None)
    sock = getattr(source, "socket", None)
    if recv is None or sock is None or not hasattr(source, "on_transport_lost"):
        return
    loop = asyncio.get_running_loop()
    fd = sock.fileno()

    def read() -> None:
        try:
            recv()
        except OSError as exc:  # BlockingIOError is caught inside recv
            log.warning("The apps radio's socket failed: %s", exc)
            loop.remove_reader(fd)
            source.on_transport_lost()

    loop.remove_reader(fd)
    loop.add_reader(fd, read)


def _pairing_config(_connection: Connection) -> PairingConfig:
    """Bumble's default pairing, but only the encryption key is handed out (see start())."""
    enc = PairingDelegate.KeyDistribution.DISTRIBUTE_ENCRYPTION_KEY
    return PairingConfig(
        delegate=PairingDelegate(local_initiator_key_distribution=enc, local_responder_key_distribution=enc)
    )


def _set_parameters() -> AdvertisingParameters:
    """Legacy PDUs in an extended set: every phone can see them."""
    return AdvertisingParameters(
        advertising_event_properties=AdvertisingEventProperties(
            is_connectable=True, is_scannable=True, is_legacy=True
        ),
        primary_advertising_interval_min=ADVERTISING_INTERVAL_MS,
        primary_advertising_interval_max=ADVERTISING_INTERVAL_MS,
    )

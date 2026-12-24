# SPDX-License-Identifier: GPL-3.0-only
"""Rowers with a Bluetooth protocol of their own, after qdomyos-zwift (GPL-3.0).

Each module describes one maker's protocol: how its rower is recognised (name, service), which
characteristics to write and to listen to, what to send at the start and to keep it talking, and
how its messages become Oarlink's Samples. sources/brand_ble.py connects to them all the same
way. The ports follow qdomyos-zwift's src/devices/<maker>rower (cagnulein/qdomyos-zwift, commit
1c7c3bf, 20 Dec 2026), except cardiofit.py, which follows Rudero's description. None has been tried by
Oarlink on a real rower yet.

What these rowers do not send, Oarlink works out as qdomyos-zwift does: distance from speed over
time, and power from pace with Concept2's relation (watts = 2.8 / (pace per 500 m / 500)^3).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..metrics import Capabilities, Counter, Live, Sample, StrokeEvent

Message = Sample | StrokeEvent


def uuid16(short: int) -> str:
    return f"0000{short:04x}-0000-1000-8000-00805f9b34fb"


def power_from_pace(pace_s_per_500m: float) -> float:
    """Concept2's relation between pace and power on an erg."""
    if pace_s_per_500m <= 0:
        return 0.0
    return 2.8 / (pace_s_per_500m / 500) ** 3


def pace_from_speed(speed_m_s: float) -> float:
    return 500 / speed_m_s if speed_m_s > 0 else 0.0


@dataclass
class Odometer:
    """Distance from speed over time, for rowers that don't send it."""

    distance_m: float = 0.0
    last: float | None = None

    def add(self, speed_m_s: float, time: float) -> float:
        if self.last is not None and 0 < time - self.last < 5:
            self.distance_m += max(speed_m_s, 0.0) * (time - self.last)
        self.last = time
        return self.distance_m


@dataclass
class Elapsed:
    """Rowing time, for rowers that don't send it: time while the rower moves."""

    seconds: float = 0.0
    last: float | None = None

    def add(self, moving: bool, time: float) -> float:
        if moving and self.last is not None and 0 < time - self.last < 5:
            self.seconds += time - self.last
        self.last = time
        return self.seconds


@dataclass
class StrokeCounter:
    """Strokes from the stroke rate over time, for rowers that don't count them."""

    strokes: float = 0.0
    last: float | None = None

    def add(self, rate_spm: float, time: float) -> float:
        if self.last is not None and 0 < time - self.last < 5:
            self.strokes += max(rate_spm, 0.0) * (time - self.last) / 60
        self.last = time
        return float(int(self.strokes))


@dataclass
class Energy:
    """kcal from power over time, as Open Rowing Monitor counts them: (4 x work + 350 x seconds) / 4200."""

    kcal: float = 0.0
    last: float | None = None

    def add(self, power_w: float, moving: bool, time: float) -> float:
        if moving and self.last is not None and 0 < time - self.last < 5:
            dt = time - self.last
            self.kcal += (4 * max(power_w, 0.0) * dt + 350 * dt) / 4200
        self.last = time
        return self.kcal


@dataclass(frozen=True)
class Found:
    """What the connected rower turned out to have."""

    name: str  # its advertised name, upper case
    service: str
    write: str | None


class Decoder:
    """Turns one rower's notifications into Samples; subclasses fill in feed()."""

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        raise NotImplementedError

    def poll(self) -> list[bytes]:
        """What to write at each poll (nothing by default)."""
        return []

    def due(self, now: float) -> list[bytes]:
        """Messages the decoder wants sent by now, outside the poll (an answer to a challenge)."""
        return []

    def start(self, found: Found) -> list[bytes] | None:
        """The start-up messages, when they depend on the rower (its name, its service or write
        characteristic); None: the protocol's own."""
        return None


@dataclass(frozen=True)
class Protocol:
    """One maker's Bluetooth protocol."""

    id: str  # the source.kind that chooses it: "domyos"
    label: str  # "Domyos rower"
    names: tuple[str, ...]  # starts of the advertised name (upper case)
    service: str
    write: str | None
    notify: tuple[str, ...]
    decoder: Callable[[], Decoder]
    capabilities: Capabilities
    init: tuple[bytes, ...] = ()
    poll_s: float = 0.0  # 0: no polling
    init_gap_s: float = 0.05  # between start-up messages
    # Writes the rower confirms, as qdomyos-zwift sends them; False: rather without, where the rower
    # offers both. A rower that offers one of the two gets that one.
    write_response: bool = True
    # False: only when chosen in Settings (the name is shared with bikes or treadmills, as "FS-")
    auto: bool = True
    services_in_adv: tuple[str, ...] = ()  # also recognised by one of these in the advertisement
    not_names: tuple[str, ...] = ()
    name_check: Callable[[str], bool] | None = None  # for names that don't start the same way
    write_alt: str | None = None  # used when `write` is missing
    service_alt: tuple[str, ...] = ()  # other services the same protocol comes on
    extra: dict[str, object] = field(default_factory=dict)

    def matches(self, name: str, service_uuids: list[str]) -> bool:
        upper = name.upper()
        if self.name_check is not None and self.name_check(upper):
            return True
        if self.names and upper.startswith(self.names) and not upper.startswith(self.not_names or ("\0",)):
            return True
        wanted = {u.lower() for u in self.services_in_adv}
        return bool(wanted & {u.lower() for u in service_uuids})


BASIC = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W}),
    heart_rate=True,
)


def registry() -> list[Protocol]:
    """Every protocol, in the order they are tried."""
    from . import (
        cardiofit,
        domyos,
        echelon,
        fitplus,
        fitshow,
        iconsole,
        pafers,
        proform,
        sportsplus,
        sportstech,
    )

    return [
        domyos.PROTOCOL,
        echelon.PROTOCOL,
        sportstech.PROTOCOL,
        sportsplus.PROTOCOL,
        fitplus.PROTOCOL,
        proform.PROTOCOL,
        fitshow.PROTOCOL,
        pafers.PROTOCOL,
        iconsole.PROTOCOL,
        proform.SPORT_RL,
        proform.ROWER_750R,
        proform.PFRW48120,
        cardiofit.PROTOCOL,
    ]


def by_id(protocol_id: str) -> Protocol:
    for protocol in registry():
        if protocol.id == protocol_id:
            return protocol
    raise KeyError(protocol_id)

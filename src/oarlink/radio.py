# SPDX-License-Identifier: GPL-3.0-only
"""Find the Bluetooth radios and hand them between BlueZ and Bumble.

hciN numbers are not stable across boots (the USB dongle can enumerate before the Pi's
UART radio), so roles are bound by bus: the built-in radio is the central (bleak/BlueZ,
to the rower), a USB dongle the peripheral (Bumble, to the apps). An explicit adapter
name or MAC overrides that. Ported from SmartRowBridge's adapters.py (GPL-3.0).

Bumble needs the adapter down in the kernel (an HCI user channel); `release` brings it
down, `give_back` up again so BlueZ can use it after Oarlink stops. Both need
CAP_NET_ADMIN.
"""

from __future__ import annotations

import logging
import re
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

SYSFS = Path("/sys/class/bluetooth")
_HCI_RE = re.compile(r"^hci(\d+)$")

_BTPROTO_HCI = 1
_HCIDEVUP = 0x400448C9  # _IOW('H', 201, int)
_HCIDEVDOWN = 0x400448CA  # _IOW('H', 202, int)
_HCIGETDEVINFO = 0x800448D3  # _IOR('H', 211, int)
_HCI_DEV_INFO_SIZE = 92  # sizeof(struct hci_dev_info)
_BDADDR_OFFSET = 10  # after dev_id (u16) and name[8]
_FLAGS_OFFSET = 16
_HCI_UP = 1 << 0
_EALREADY = 114


# Dongles known to work for the apps (Bluetooth 5, extended advertising): the TP-Link UB500
# (Realtek RTL8761B; vendor:product as TP-Link sells it, and as Realtek's own)
KNOWN_GOOD_USB = {"2357:0604", "0bda:8771"}


@dataclass(frozen=True)
class Adapter:
    name: str
    index: int
    mac: str | None
    usb: bool
    usb_id: str = ""  # vendor:product of a USB dongle, from sysfs


def index_of(adapter: str) -> int:
    match = _HCI_RE.match(adapter)
    if not match:
        raise ValueError(f"not an adapter name: {adapter}")
    return int(match.group(1))


def _dev_info(index: int) -> bytearray:
    import fcntl  # Linux only; imported here so the rest of the module loads anywhere

    buf = bytearray(_HCI_DEV_INFO_SIZE)
    buf[0:2] = index.to_bytes(2, "little")
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, _BTPROTO_HCI) as sock:
        fcntl.ioctl(sock.fileno(), _HCIGETDEVINFO, buf)
    return buf


def is_up(index: int) -> bool:
    try:
        flags = int.from_bytes(_dev_info(index)[_FLAGS_OFFSET : _FLAGS_OFFSET + 4], "little")
    except OSError:
        return False
    return bool(flags & _HCI_UP)


def read_mac(index: int) -> str | None:
    """The controller's BD address, from the kernel (independent of bluetoothd)."""
    try:
        raw = _dev_info(index)[_BDADDR_OFFSET : _BDADDR_OFFSET + 6]
    except OSError as exc:
        log.warning("Could not read the MAC of hci%d: %s", index, exc)
        return None
    return ":".join(f"{b:02X}" for b in reversed(raw)) if any(raw) else None


def list_adapters(sysfs: Path = SYSFS) -> list[Adapter]:
    adapters: list[Adapter] = []
    if not sysfs.exists():
        return adapters
    for entry in sorted(sysfs.iterdir()):
        match = _HCI_RE.match(entry.name)
        if match:
            index = int(match.group(1))
            device = (entry / "device").resolve()
            usb = "/usb" in str(device)
            adapters.append(Adapter(entry.name, index, read_mac(index), usb, _usb_id(device) if usb else ""))
    return adapters


def _usb_id(device: Path) -> str:
    """vendor:product of the USB device the adapter's interface belongs to ("" if unreadable)."""
    for d in (device, *device.parents):
        try:
            return f"{(d / 'idVendor').read_text().strip()}:{(d / 'idProduct').read_text().strip()}".lower()
        except OSError:
            continue
    return ""


def pick(role: str, adapters: list[Adapter], name: str | None, mac: str | None, want_usb: bool) -> Adapter:
    if name:
        for a in adapters:
            if a.name == name:
                return a
        raise RuntimeError(f"{role}: adapter {name} not present")
    if mac:
        for a in adapters:
            if a.mac and a.mac.upper() == mac.upper():
                return a
        raise RuntimeError(f"{role}: no adapter with MAC {mac} (found {[a.mac for a in adapters]})")
    candidates = [a for a in adapters if a.usb == want_usb]
    if not candidates:
        raise RuntimeError(f"{role}: no {'USB dongle' if want_usb else 'built-in radio'} found")
    return candidates[0]


def resolve(
    adapters: list[Adapter],
    central: str | None = None,
    peripheral: str | None = None,
    central_mac: str | None = None,
    peripheral_mac: str | None = None,
) -> tuple[Adapter, Adapter]:
    """(central, peripheral). Never the same chip for both."""
    c = pick("central", adapters, central, central_mac, want_usb=False)
    p = pick("peripheral", adapters, peripheral, peripheral_mac, want_usb=True)
    if c.name == p.name:
        raise RuntimeError(f"central and peripheral both resolved to {c.name}")
    log.info("Central -> %s (%s), peripheral -> %s (%s)", c.name, c.mac, p.name, p.mac)
    return c, p


def _ioctl(request: int, index: int) -> None:
    import fcntl

    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, _BTPROTO_HCI) as sock:
        fcntl.ioctl(sock.fileno(), request, index)


BUILT_IN_SETTLE_S = 3.0


def release(adapter: Adapter, tries: int = 3, wait_s: float = 1.0) -> bool:
    """Take the adapter from BlueZ, for Bumble. The kernel keeps a loaded firmware. A dongle that
    doesn't answer (13 Dec 2026: "Connection timed out" right after a test used it) is tried again;
    if it still won't, Oarlink carries on without it rather than stopping. True if taken."""
    for attempt in range(1, tries + 1):
        try:
            _ioctl(_HCIDEVDOWN, adapter.index)
        except OSError as exc:
            if attempt == tries:
                log.error(
                    "Could not take %s from BlueZ (%s): its apps stay off until a restart", adapter.name, exc
                )
                return False
            log.warning("Taking %s from BlueZ failed (%s); trying again", adapter.name, exc)
            time.sleep(wait_s)
            continue
        log.info("Took %s from BlueZ", adapter.name)
        if not adapter.usb:
            # The Pi's built-in radio sits on a UART: taken at once, it gave no answer to Bumble's
            # reset (21 Dec 2026, first one-radio proof); 3 s later it worked (second proof)
            time.sleep(BUILT_IN_SETTLE_S)
        return True
    return False


def give_back(adapter: Adapter) -> None:
    """Hand the adapter back to BlueZ."""
    try:
        _ioctl(_HCIDEVUP, adapter.index)
    except OSError as exc:
        if exc.errno != _EALREADY:
            log.warning("Could not bring %s up again: %s", adapter.name, exc)
            return
    log.info("Gave %s back to BlueZ", adapter.name)


# What the radios hold, from the radio test of 21 Dec 2026 (spikes/radiotest in the history repo):
# a UB500 refuses a fourth connectable advertising set ("connection limit exceeded"), so three
# devices for apps per dongle is the chip's limit; the built-in radio has no extended advertising,
# so on its own it offers one. As the radio for sources, the built-in radio read 6 devices and a
# dongle 3 without loss (no more were tried).
APP_PLACES_DONGLE = 3
APP_PLACES_BUILT_IN = 1
SOURCES_TESTED = {False: 6, True: 3}  # usb -> devices read without loss in the test
SOURCES_TESTED_SHARED = 1  # read by the apps' radio beside an app (the test's both-roles part)
SOURCE_ROLES = ("rower", "strap", "seat_pod")


@dataclass
class Plan:
    """Which radio does what. No central: no Bluetooth rower or strap. No peripheral: no FTMS.
    second: a second dongle for the apps, which takes the cycling profiles (CPS, CSC, bike) so the
    first keeps its places for the rowing apps; None: everything on the peripheral.
    sources: a radio of its own for a source (rower, strap, seat_pod); the others use the central.
    shared: no central, so the apps' radio reads the sources too, through Bumble (ble_backend)."""

    central: Adapter | None
    peripheral: Adapter | None
    second: Adapter | None = None
    sources: dict[str, Adapter] = field(default_factory=dict)
    shared: bool = False

    @property
    def peripherals(self) -> list[Adapter]:
        return [a for a in (self.peripheral, self.second) if a is not None]

    @property
    def one_radio(self) -> bool:
        return self.central is None and self.peripheral is not None

    def source(self, role: str) -> Adapter | None:
        """The radio that reads this source."""
        own = self.sources.get(role) or self.central
        return own or (self.peripheral if self.shared else None)

    @property
    def source_radios(self) -> list[Adapter]:
        """Every radio that reads sources (BlueZ), once each."""
        out: list[Adapter] = []
        for a in [self.central, *(self.source(r) for r in SOURCE_ROLES)]:
            if a is not None and all(a.name != b.name for b in out):
                out.append(a)
        return out


def _find(adapters: list[Adapter], spec: str) -> Adapter:
    if spec.lower() == "built-in":
        for a in adapters:
            if not a.usb:
                return a
    for a in adapters:
        if spec in (a.name, (a.mac or "").upper()) or (a.mac and a.mac.upper() == spec.upper()):
            return a
    raise RuntimeError(f"no Bluetooth adapter {spec} (found {', '.join(a.name for a in adapters) or 'none'})")


def _by_mac(adapters: list[Adapter]) -> list[Adapter]:
    """Dongles in a fixed order: known good ones first, then by MAC, which stays when the hciN
    numbers move after a reboot."""
    return sorted(
        adapters,
        key=lambda a: (a.usb_id not in KNOWN_GOOD_USB, a.mac is None, (a.mac or "").upper(), a.index),
    )


def plan(
    adapters: list[Adapter],
    central: str = "",
    peripheral: str = "",
    second: str = "auto",
    sources: dict[str, str] | None = None,
) -> Plan:
    """Two radios: the built-in one for the rower and strap, the dongle for the apps.
    One radio: it serves the apps (FTMS), and the rower must be an S4 on USB.
    `central` / `peripheral` (hciN or MAC) override the choice by bus.
    `second`: a second dongle for the apps (the cycling profiles): "auto" another USB dongle if
    there is one (the first by MAC), "off" none, or an hciN or MAC.
    `sources`: a radio of its own for the rower, strap or seat pod (hciN, MAC or "built-in"). A
    dongle named here stays with BlueZ for its sources and is never given to the apps."""
    own = {
        role: _find(adapters, spec) for role, spec in (sources or {}).items() if role in SOURCE_ROLES and spec
    }
    reading = {a.name for a in own.values()}
    c: Adapter | None
    p: Adapter | None
    if central or peripheral:
        c = _find(adapters, central) if central else None
        p = _find(adapters, peripheral) if peripheral else None
        if c is not None and p is not None and c.name == p.name:
            raise RuntimeError(f"central and peripheral are both {c.name}")
        if p is not None and p.name in reading:
            raise RuntimeError(f"{p.name} reads a source, so it cannot serve the apps")
    else:
        built_in = [a for a in adapters if not a.usb]
        dongles = _by_mac([a for a in adapters if a.usb])
        free = [a for a in dongles if a.name not in reading]
        c = built_in[0] if built_in and dongles else None
        if free:
            p = free[0]
        elif built_in and not dongles:
            p = built_in[0]
        else:
            p = None  # every dongle reads sources: no radio left for the apps
            if c is None and built_in:
                c = built_in[0]
    # a source on the central needs no entry of its own
    own = {role: a for role, a in own.items() if c is None or a.name != c.name}
    if p is not None and p.name in {a.name for a in own.values()}:
        raise RuntimeError(f"{p.name} reads a source, so it cannot serve the apps")
    shared = c is None and p is not None
    if p is None or second == "off":
        return Plan(c, p, sources=own, shared=shared)
    taken = {a.name for a in (c, p) if a is not None} | reading
    if second and second != "auto":
        s = _find(adapters, second)
        if s.name in taken:
            raise RuntimeError(f"the second peripheral {s.name} already has another role")
        return Plan(c, p, s, sources=own, shared=shared)
    spare = _by_mac([a for a in adapters if a.usb and a.name not in taken])
    return Plan(c, p, spare[0] if spare else None, sources=own, shared=shared)

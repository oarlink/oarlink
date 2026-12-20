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
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Plan:
    """Which radio does what. No central: no Bluetooth rower or strap. No peripheral: no FTMS.
    second: a second dongle for the apps, which takes the cycling profiles (CPS, CSC, bike) so the
    first keeps its places for the rowing apps; None: everything on the peripheral."""

    central: Adapter | None
    peripheral: Adapter | None
    second: Adapter | None = None

    @property
    def peripherals(self) -> list[Adapter]:
        return [a for a in (self.peripheral, self.second) if a is not None]

    @property
    def one_radio(self) -> bool:
        return self.central is None and self.peripheral is not None


def _find(adapters: list[Adapter], spec: str) -> Adapter:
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


def plan(adapters: list[Adapter], central: str = "", peripheral: str = "", second: str = "auto") -> Plan:
    """Two radios: the built-in one for the rower and strap, the dongle for the apps.
    One radio: it serves the apps (FTMS), and the rower must be an S4 on USB.
    `central` / `peripheral` (hciN or MAC) override the choice by bus.
    `second`: a second dongle for the apps (the cycling profiles): "auto" another USB dongle if
    there is one (the first by MAC), "off" none, or an hciN or MAC."""
    c: Adapter | None
    p: Adapter | None
    if central or peripheral:
        c = _find(adapters, central) if central else None
        p = _find(adapters, peripheral) if peripheral else None
        if c is not None and p is not None and c.name == p.name:
            raise RuntimeError(f"central and peripheral are both {c.name}")
    else:
        built_in = [a for a in adapters if not a.usb]
        dongles = _by_mac([a for a in adapters if a.usb])
        c = built_in[0] if built_in and dongles else None
        p = dongles[0] if dongles else built_in[0] if built_in else None
    if p is None or second == "off":
        return Plan(c, p)
    taken = {a.name for a in (c, p) if a is not None}
    if second and second != "auto":
        s = _find(adapters, second)
        if s.name in taken:
            raise RuntimeError(f"the second peripheral {s.name} already has another role")
        return Plan(c, p, s)
    spare = _by_mac([a for a in adapters if a.usb and a.name not in taken])
    return Plan(c, p, spare[0] if spare else None)

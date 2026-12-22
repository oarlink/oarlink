# SPDX-License-Identifier: GPL-3.0-only
"""The devices Oarlink has used, per role (rower, strap, seat pod): "My devices" on the Devices page.

A device is known by its address when that address stays the same (a public address, or a random
static one such as the SmartRow pulley's), and by its name when it changes: phones and tablets
(the SmartRow app passing the rower on, an app sending heart rate) use resolvable private
addresses that change every few minutes, so an address kept for them is never found again
(PiRowFlo ff73636, 20 Dec 2026). Two devices with the same name can then not be told apart.

Kept in a small JSON file beside the sessions, written only when something changes. The file of
the straps used before (heart-rate-straps.json, {"straps": {address: name}}) is taken over.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ROLES = ("rower", "strap", "seat_pod")
FILE = "known-devices.json"
OLD_STRAPS_FILE = "heart-rate-straps.json"


def rotates(address: str, address_type: str | None = None) -> bool:
    """Whether this address changes over time. The two top bits of a random address say which
    kind it is: 11 static (stays), 01 resolvable private (changes), 00 non-resolvable (changes).
    Without the address type, only 01 is taken as changing: a public address can start with any
    bits, and 01 is where phones and tablets are."""
    try:
        top = int(address.split(":")[0], 16) >> 6
    except (ValueError, IndexError):
        return False
    if address_type == "public":
        return False
    if address_type == "random":
        return top in (0b00, 0b01)
    return top == 0b01


def address_type(device: Any) -> str | None:
    """ "public" or "random" when the Bluetooth stack says so (BlueZ through bleak), else None."""
    details = getattr(device, "details", None)
    props = details.get("props", {}) if isinstance(details, dict) else {}
    kind = props.get("AddressType") if isinstance(props, dict) else None
    return kind if kind in ("public", "random") else None


class KnownDevices:
    def __init__(self, path: Path | None, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self.devices: dict[str, list[dict[str, Any]]] = {role: [] for role in ROLES}
        self._load()

    # ------------------------------------------------------------------ file

    def _load(self) -> None:
        if self.path is None:
            return
        data: dict[str, Any] = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = self._old_straps()
        except (OSError, ValueError) as exc:
            log.warning("The devices used before could not be read (%s); starting afresh", exc)
        if not isinstance(data, dict):
            return
        if isinstance(data.get("straps"), dict):  # the old file of the straps alone
            data = {"strap": [{"address": a, "name": n, "by": "address"} for a, n in data["straps"].items()]}
        for role in ROLES:
            for e in data.get(role) or []:
                if isinstance(e, dict) and (e.get("address") or e.get("name")):
                    self.devices[role].append(
                        {
                            "address": str(e.get("address") or "").upper(),
                            "name": str(e.get("name") or ""),
                            "by": "name" if e.get("by") == "name" else "address",
                            "last": float(e.get("last") or 0),
                        }
                    )

    def _old_straps(self) -> dict[str, Any]:
        old = self.path.with_name(OLD_STRAPS_FILE) if self.path is not None else None
        if old is None or old == self.path:
            return {}
        try:
            data = json.loads(old.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.devices, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("The devices used could not be kept: %s", exc)

    # ------------------------------------------------------------------ use

    def addresses(self) -> set[str]:
        """The fixed addresses of all the devices Oarlink has used."""
        return {
            str(e["address"]).upper()
            for entries in self.devices.values()
            for e in entries
            if e["by"] == "address" and e["address"]
        }

    def entries(self, role: str) -> list[dict[str, Any]]:
        return list(self.devices.get(role, []))

    def find(self, role: str, address: str, name: str | None) -> dict[str, Any] | None:
        address = (address or "").upper()
        for e in self.devices.get(role, []):
            if e["by"] == "address" and e["address"] and e["address"] == address:
                return e
            if e["by"] == "name" and name and e["name"] == name:
                return e
        return None

    def knows(self, role: str, address: str, name: str | None) -> bool:
        return self.find(role, address, name) is not None

    def remember(self, role: str, address: str, name: str | None, kind: str | None = None) -> None:
        """Keep the device used now; written to the file only when something new is learnt
        (its last use is kept in memory, and saved with the next change)."""
        address = (address or "").upper()
        name = name or ""
        by = "name" if rotates(address, kind) and name else "address"
        found = self.find(role, address, name)
        if found is not None:
            renamed = bool(name) and found["name"] != name
            changed = renamed or (by == "address" and found["address"] != address)
            found.update(last=self.clock())
            if changed:
                found.update(address=address, name=name or found["name"])
                self._save()
            return
        self.devices[role].append({"address": address, "name": name, "by": by, "last": self.clock()})
        log.info("Remembered the %s %s [%s], by its %s", role.replace("_", " "), name or "?", address, by)
        self._save()

    def forget(self, role: str, key: str | None = None) -> bool:
        """Forget one device (its address or name), or all of a role; True when something went."""
        before = len(self.devices.get(role, []))
        if key is None:
            self.devices[role] = []
        else:
            k = key.upper()
            self.devices[role] = [e for e in self.devices[role] if k not in (e["address"], e["name"].upper())]
        gone = len(self.devices[role]) < before
        if gone:
            log.info("Forgot %s %s", "the" if key else "every", f"{role} {key}" if key else role)
            self._save()
        return gone


# The devices of this run (set by the runtime), which a search for a rower or a seat pod looks at
ACTIVE: KnownDevices | None = None
# A device Oarlink hasn't used waits this long while one it knows may still show up (a SmartRow is
# woken by a pull, a pod by moving the seat); then it is taken, and known from then on
KNOWN_FIRST_S = 30.0


class Preference:
    """A rower or seat pod Oarlink knows goes before a new one, as for the strap (heartrate_ble):
    on 21 Dec 2026 only the strap had this, and with two rowers or pods around Oarlink took whichever
    it heard first. A new one is taken when no known one has been heard for KNOWN_FIRST_S."""

    def __init__(
        self, role: str, wait_s: float = KNOWN_FIRST_S, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.role = role
        self.wait_s = wait_s
        self.clock = clock
        self.heard = clock()  # at the start a known one gets its chance first
        self._told: set[str] = set()

    def allows(self, device: Any, adv: Any) -> bool:
        known = ACTIVE
        if known is None or not known.entries(self.role):
            return True
        address = str(getattr(device, "address", "")).upper()
        name = getattr(adv, "local_name", None) or getattr(device, "name", None)
        if known.knows(self.role, address, name):
            self.heard = self.clock()
            return True
        if self.clock() - self.heard < self.wait_s:
            if address not in self._told:
                self._told.add(address)
                log.info(
                    "%s [%s] is a %s Oarlink hasn't used; taken if none it knows shows up within %.0f s",
                    name or "A device",
                    address,
                    self.role.replace("_", " "),
                    self.wait_s,
                )
            return False
        return True

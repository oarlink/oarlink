# SPDX-License-Identifier: GPL-3.0-only
"""The batteries of the sensors Oarlink reads: what each last said, and when one runs low.

Each sensor reports what it can: a Bluetooth sensor its Battery Level (0-100 %), an ANT+ strap
its percentage and status (common page 82 or the heart rate profile's page 7), another ANT+
sensor its status only (new, good, ok, low, critical). A battery is low at LOW_PCT or below, or
when its status says low; critical at CRITICAL_PCT or below, or status critical. Getting worse
is logged once as a warning. The page shows low batteries before rowing and critical ones while
rowing; the session's findings say which were low at the end. What each sensor last said is
kept in a small file (written only when it changes), so a restart doesn't forget a sensor that
reports rarely: a Tempe sends its battery page about every 15 minutes. A sensor not heard for
STALE_S is shown as not seen since then and no longer warned about; after FORGET_S it is dropped
(18 Dec 2026: a strap's old name stayed in the list).
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

LOW_PCT = 20
STALE_S = 2 * 86400  # not heard for two days: probably not in use now
FORGET_S = 7 * 86400  # not heard for a week: dropped
CRITICAL_PCT = 10
ANT_STRAP = "ANT+ strap"  # reported as "ANT+ strap <number>" once its number is known
LEVELS = ("ok", "low", "critical")
# ANT+ battery status (common page 82, bits 4-6 of the descriptive byte)
ANT_STATUS = {1: "new", 2: "good", 3: "ok", 4: "low", 5: "critical", 6: "charging"}

BATTERY_SERVICE = "0000180f-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"


@dataclass
class Battery:
    name: str
    percent: int | None
    status: str | None
    time: float

    @property
    def level(self) -> str:
        if self.status == "critical" or (self.percent is not None and self.percent <= CRITICAL_PCT):
            return "critical"
        if self.status == "low" or (self.percent is not None and self.percent <= LOW_PCT):
            return "low"
        return "ok"

    def text(self) -> str:
        """What a person reads: 'H10 battery 15%: replace or charge it soon.'"""
        amount = f" {self.percent}%" if self.percent is not None else ""
        if self.level == "critical":
            return f"{self.name} battery{amount} is nearly empty: replace or charge it."
        return f"{self.name} battery{amount} is low: replace or charge it soon."

    def as_dict(self, now: float | None = None) -> dict[str, Any]:
        return {
            "name": self.name,
            "percent": self.percent,
            "status": self.status,
            "level": self.level,
            "time": round(self.time),
            "stale": now is not None and now - self.time >= STALE_S,
        }


class Batteries:
    def __init__(self, clock: Callable[[], float] = time.time, path: Path | None = None) -> None:
        self.clock = clock
        self.path = path
        self._known: dict[str, Battery] = {}
        self._warned: dict[str, str] = {}  # name: the worst level logged
        self._load()

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            for d in json.loads(self.path.read_text(encoding="utf-8")):
                b = Battery(str(d["name"]), d.get("percent"), d.get("status"), float(d["time"]))
                self._known[b.name] = b
                if b.level != "ok":
                    self._warned[b.name] = b.level  # warned before the restart already
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("Could not read the saved batteries (%s); starting afresh", exc)

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps([b.as_dict() for b in self._known.values()]), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("Could not save the batteries: %s", exc)

    def report(self, name: str, percent: int | None = None, status: str | None = None) -> None:
        """A sensor's battery: percent 0-100 (None: not known), status as ANT_STATUS (None: not sent)."""
        if percent is not None and not 0 <= percent <= 100:
            percent = None  # 0xFF and the like: not known
        if percent is None and status is None:
            return
        b = Battery(name, percent, status, self.clock())
        before = self._known.get(name)
        first = before is None
        self._known[name] = b
        if before is None or (before.percent, before.status) != (percent, status):
            self._save()
        worst = self._warned.get(name, "ok")
        said = f"{percent}%" if percent is not None else status
        if LEVELS.index(b.level) > LEVELS.index(worst):
            log.warning("%s", b.text())
            self._warned[name] = b.level
        elif b.level == "ok" and worst != "ok":
            log.info("%s battery is fine again (%s)", name, said)
            self._warned.pop(name, None)
        elif first:
            log.info("%s battery: %s", name, said)

    def _forget_old(self, now: float) -> None:
        old = [name for name, b in self._known.items() if now - b.time >= FORGET_S]
        for name in old:
            del self._known[name]
            self._warned.pop(name, None)
            log.info("%s battery not heard for a week; no longer listed", name)
        if old:
            self._save()

    def _merged(self) -> list[Battery]:
        """One line per sensor (open point 14, 21 Dec 2026): a strap heard over ANT+ and over
        Bluetooth was listed twice, with different percentages. Its ANT+ number is in its Bluetooth
        name: a Polar H10 "07C4D837" is ANT+ strap 50392 (0xC4D8), a Garmin "HRM-Pro:123456"
        carries the number as it is. Such a pair is one line under the Bluetooth name, with the
        newer reading; the old line without a number goes once a numbered one is there."""
        known = dict(self._known)
        numbered = [n for n in known if n.startswith(ANT_STRAP + " ")]
        if numbered:
            known.pop(ANT_STRAP, None)
        for name in numbered:
            number = name[len(ANT_STRAP) + 1 :]
            if not number.isdigit():
                continue
            n = int(number)
            twin = next(
                (
                    o
                    for o in known
                    if o != name
                    and not o.startswith(ANT_STRAP)
                    and (f"{n & 0xFFFF:04X}" in o.upper() or re.search(rf"(?<!\d){n}(?!\d)", o))
                ),
                None,
            )
            if twin is None:
                continue
            ant, ble = known.pop(name), known[twin]
            newer = ant if ant.time > ble.time else ble
            known[twin] = Battery(twin, newer.percent, newer.status, newer.time)
        return sorted(known.values(), key=lambda b: b.name)

    def all(self) -> list[dict[str, Any]]:
        now = self.clock()
        self._forget_old(now)
        return [b.as_dict(now) for b in self._merged()]

    def low(self) -> list[Battery]:
        """Low batteries of the sensors heard lately."""
        now = self.clock()
        self._forget_old(now)
        return [b for b in self._merged() if b.level != "ok" and now - b.time < STALE_S]

    def notes(self) -> list[str]:
        """For the session's findings: each low battery in a sentence."""
        return [b.text() for b in self.low()]


def ant_status(descriptive: int) -> str | None:
    """The status from an ANT+ battery page's descriptive byte; None when unknown or invalid."""
    return ANT_STATUS.get((descriptive & 0x70) >> 4)


async def read_level(client: Any) -> int | None:
    """A Bluetooth sensor's Battery Level, if it has the Battery service; None otherwise."""
    try:
        data = await client.read_gatt_char(BATTERY_LEVEL)
    except Exception:  # no Battery service, or the read failed: not known
        return None
    return int(data[0]) if data else None


async def follow_level(client: Any, report: Callable[[int | None], None]) -> None:
    """Read the Battery Level once, and follow it if the sensor notifies changes."""
    report(await read_level(client))
    with contextlib.suppress(Exception):  # read-only on this sensor: one reading per connection will do
        await client.start_notify(BATTERY_LEVEL, lambda _c, d: report(int(d[0]) if d else None))

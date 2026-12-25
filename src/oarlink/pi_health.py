# SPDX-License-Identifier: GPL-3.0-only
"""Is the Pi itself well? Only what goes wrong in ways its owner can do something about.

- Room on the SD card: before 23 Dec 2026 a full card was only noticed when a session could no
  longer be saved.
- Power: a weak supply makes USB dongles drop out and can damage the card. The kernel's rpi_volt
  sensor says whether the power was too low in the last two seconds, so it is read that often.
- Heat: from 80 °C a Pi slows itself down.
- Hitches: how late Oarlink's own event loop runs. That says whether the Pi keeps up with the radios,
  which a CPU percentage doesn't.
- Bluetooth switched off in the system (rfkill), as a fresh Raspberry Pi OS can have it: no radio works.

All readable without extra rights; what a system doesn't have stays None and is never a problem.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

BEAT_S = 0.5
POWER_EVERY_S = 2.0  # rpi_volt forgets a dip after its next look, two seconds later
SLOW_EVERY_S = 60.0  # room, heat, memory
ROOM_MB = 1000
HOT_C, COOL_C = 80.0, 75.0
POWER_KEPT_S = 24 * 3600.0  # a dip stays an alert this long: it is seen after rowing, not during
HITCH_S = 0.5
HITCHES, HITCHES_WITHIN_S = 5, 600.0
STARTING_S = 60.0  # taking the radios and reading old sessions holds things up; nobody rows yet


def _number(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


class PiHealth:
    def __init__(
        self,
        sessions_dir: Path,
        root: Path = Path("/"),
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
    ) -> None:
        self.sessions_dir = sessions_dir
        self.root = root
        self.clock = clock
        self.wall = wall
        self.free = free
        self.temperature_c: float | None = None
        self.free_mb: int | None = None
        self.memory_mb: int | None = None  # what programs can still get
        self.bluetooth_blocked = False
        self.low_power: bool | None = None  # now; None: no such sensor
        self._low_power_at: tuple[float, float] | None = None  # the last dip: clock, wall
        self._hot = False
        self._hot_before = False
        self._volt = next(
            (
                d / "in0_lcrit_alarm"
                for d in sorted(root.glob("sys/class/hwmon/hwmon*"))
                if self._name(d) == "rpi_volt"
            ),
            None,
        )
        self._began = clock()
        self._hitches: deque[tuple[float, float]] = deque()  # when, how late
        self._logged_hitch: float | None = None

    @staticmethod
    def _name(sensor: Path) -> str:
        try:
            return (sensor / "name").read_text().strip()
        except OSError:
            return ""

    # ------------------------------------------------------------------ looking

    def look_at_power(self) -> None:
        alarm = _number(self._volt) if self._volt is not None else None
        before, self.low_power = self.low_power, None if alarm is None else alarm != 0
        if self.low_power:
            if not before:
                log.warning("The Pi gets too little power (under-voltage)")
            self._low_power_at = (self.clock(), self.wall())

    def look(self) -> None:
        """Room, heat, memory and whether Bluetooth is blocked."""
        self._look_at_bluetooth()
        try:
            self.free_mb = self.free(self.sessions_dir) // 1_000_000
        except OSError:
            self.free_mb = None
        milli = _number(self.root / "sys/class/thermal/thermal_zone0/temp")
        self.temperature_c = None if milli is None else milli / 1000
        if self.temperature_c is not None:
            hot = self.temperature_c >= HOT_C
            if hot and self._hot_before and not self._hot:  # two looks in a row: not a short peak
                self._hot = True
                log.warning("The Pi is hot: %.0f degrees C", self.temperature_c)
            elif self.temperature_c < COOL_C:
                self._hot = False
            self._hot_before = hot
        self.memory_mb = None
        try:
            for line in (self.root / "proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    self.memory_mb = int(line.split()[1]) * 1024 // 1_000_000
        except (OSError, ValueError, IndexError):
            pass

    def _look_at_bluetooth(self) -> None:
        before = self.bluetooth_blocked
        self.bluetooth_blocked = any(
            _number(radio / "soft") == 1
            for radio in self.root.glob("sys/class/rfkill/rfkill*")
            if self._kind(radio) == "bluetooth"
        )
        if self.bluetooth_blocked and not before:
            log.warning("Bluetooth is switched off in the system (rfkill)")

    @staticmethod
    def _kind(radio: Path) -> str:
        try:
            return (radio / "type").read_text().strip()
        except OSError:
            return ""

    def beat(self, late_s: float) -> None:
        """The event loop came round, this much later than asked."""
        now = self.clock()
        while self._hitches and now - self._hitches[0][0] > HITCHES_WITHIN_S:
            self._hitches.popleft()
        if late_s < HITCH_S or now - self._began < STARTING_S:
            return
        self._hitches.append((now, late_s))
        if self._logged_hitch is None or now - self._logged_hitch >= 60:
            self._logged_hitch = now
            log.warning("Oarlink was held up for %.1f s", late_s)

    async def run(self) -> None:
        power_at = slow_at = float("-inf")
        while True:
            now = self.clock()
            if now - power_at >= POWER_EVERY_S:
                power_at = now
                self.look_at_power()
            if now - slow_at >= SLOW_EVERY_S:
                slow_at = now
                await asyncio.to_thread(self.look)
            asked = self.clock()
            await asyncio.sleep(BEAT_S)
            self.beat(self.clock() - asked - BEAT_S)

    # ------------------------------------------------------------------ telling

    def problems(self) -> list[str]:
        out = []
        if self.bluetooth_blocked:
            out.append(
                "Bluetooth is switched off on the Pi, so rowers, straps and apps can't connect over it. "
                "Restart the Pi, or run on it: sudo rfkill unblock bluetooth"
            )
        if self.free_mb is not None and self.free_mb < ROOM_MB:
            out.append(
                f"The Pi's SD card is almost full: {self.free_mb} MB left. Once it is full, sessions can't "
                "be saved. Remove files you don't need from the Pi, or use a larger card."
            )
        if self._low_power_at is not None and self.clock() - self._low_power_at[0] < POWER_KEPT_S:
            at = time.strftime("%H:%M", time.localtime(self._low_power_at[1]))
            out.append(
                f"The Pi got too little power (last at {at}). That can make Bluetooth dongles drop out. "
                "Use the Pi's official power supply, with nothing between it and the Pi."
            )
        if self._hot:
            out.append(
                "The Pi is too hot and slows itself down, so readings can be missed. "
                "Give it more air, or take it out of its case."
            )
        now = self.clock()
        late = [s for at, s in self._hitches if now - at <= HITCHES_WITHIN_S]
        if len(late) >= HITCHES:
            out.append(
                "The Pi can't keep up with Oarlink, so readings can be missed. "
                "Stop other programs on the Pi, or restart it."
            )
        return out

    def status(self) -> dict[str, Any]:
        now = self.clock()
        late = [s for at, s in self._hitches if now - at <= HITCHES_WITHIN_S]
        return {
            "temperature_c": None if self.temperature_c is None else round(self.temperature_c),
            "free_mb": self.free_mb,
            "memory_mb": self.memory_mb,
            "low_power": self.low_power,
            "hitches": len(late),
            "longest_hitch_s": round(max(late), 1) if late else None,
        }

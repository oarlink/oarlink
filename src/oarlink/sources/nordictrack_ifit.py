# SPDX-License-Identifier: GPL-3.0-only
"""NordicTrack and ProForm rowers with an iFit tablet in the console, read from iFit's log.

Ported from qdomyos-zwift (GPL-3.0) src/devices/nordictrackifitadbrower/nordictrackifitadbrower.cpp.
iFit logs lines such as "Changed KPH 12.3", "Changed RPM 24", "Changed Watts 150" and
"Changed Resistance 8". Oarlink takes them two ways, as qdomyos-zwift does:

- over UDP on port 8002, where the QZ Companion app on the tablet sends them;
- with adb from the Pi, when the tablet's address is set ([source] rower_address) and its ADB
  debugging is on: "adb connect <address>", then "adb -s <address>:5555 logcat". This needs the
  adb tool on the Pi (sudo apt install adb).

Distance, strokes and kcal are counted from speed, stroke rate and power over time.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil

from ..metrics import Capabilities, Counter, Live, Sample
from ..rowers import BASIC, Elapsed, Energy, Odometer, StrokeCounter, pace_from_speed
from . import Emit

log = logging.getLogger(__name__)

UDP_PORT = 8002
ADB_PORT = 5555
RETRY_S = 10.0


def _number(text: str) -> float | None:
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        return None


class IFitLog:
    """The rower's state from iFit's log lines."""

    def __init__(self) -> None:
        self.speed_kmh = 0.0
        self.rate = 0.0
        self.power = 0.0
        self.heart_rate: int | None = None
        self.odometer = Odometer()
        self.strokes = StrokeCounter()
        self.elapsed = Elapsed()
        self.energy = Energy()

    def feed(self, text: str, time: float) -> list[Sample]:
        changed = False
        for line in text.splitlines():
            words = line.split()
            if not words:
                continue
            value = _number(words[-1])
            if "Changed KPH" in line or "Changed Actual KPH" in line:
                self.speed_kmh = value if value is not None else self.speed_kmh
            elif "Changed RPM" in line:
                self.rate = value if value is not None else self.rate
            elif "Changed Watts" in line:
                self.power = value if value is not None else self.power
            elif "HeartRateDataUpdate" in line and len(words) > 14 and words[14].isdigit():
                self.heart_rate = int(words[14])
            else:
                continue
            changed = True
        if not changed:
            return []
        speed = self.speed_kmh / 3.6
        moving = self.rate > 0
        hr = self.heart_rate
        return [
            Sample(
                time,
                counters={
                    Counter.DISTANCE_M: self.odometer.add(speed, time),
                    Counter.STROKES: self.strokes.add(self.rate, time),
                    Counter.ELAPSED_S: self.elapsed.add(moving, time),
                    Counter.ENERGY_KCAL: self.energy.add(self.power, moving, time),
                },
                live={
                    Live.STROKE_RATE_SPM: self.rate,
                    Live.POWER_W: self.power,
                    Live.PACE_S_PER_500M: pace_from_speed(speed),
                },
                heart_rate_bpm=hr if hr is not None and 25 <= hr <= 250 else None,
            )
        ]


class NordicTrackSource:
    def __init__(self, address: str = "", udp_port: int = UDP_PORT) -> None:
        self.name = "NordicTrack rower (iFit)"
        self.address = address.strip()
        self.udp_port = udp_port
        self.log = IFitLog()
        self._connected = False

    @property
    def capabilities(self) -> Capabilities:
        return BASIC

    @property
    def connected(self) -> bool:
        return self._connected

    async def run(self, emit: Emit) -> None:
        loop = asyncio.get_running_loop()
        source = self

        class Listener(asyncio.DatagramProtocol):
            def datagram_received(self, data: bytes, addr: tuple[str | object, int]) -> None:
                source._connected = True
                for sample in source.log.feed(data.decode("utf-8", "replace"), loop.time()):
                    emit(sample)

        transport, _ = await loop.create_datagram_endpoint(Listener, local_addr=("0.0.0.0", self.udp_port))
        try:
            if self.address:
                await self._adb(emit)
            else:
                await asyncio.Event().wait()
        finally:
            transport.close()

    async def _adb(self, emit: Emit) -> None:
        adb = shutil.which("adb")
        if adb is None:
            log.error("NordicTrack: the adb tool is missing (sudo apt install adb); listening on UDP only")
            await asyncio.Event().wait()
            return
        target = self.address if ":" in self.address else f"{self.address}:{ADB_PORT}"
        loop = asyncio.get_running_loop()
        while True:
            connect = await asyncio.create_subprocess_exec(
                adb, "connect", target, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            await connect.wait()
            process = await asyncio.create_subprocess_exec(
                adb, "-s", target, "logcat", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
            )
            assert process.stdout is not None
            log.info("NordicTrack: reading iFit's log from %s", target)
            try:
                while line := await process.stdout.readline():
                    self._connected = True
                    for sample in self.log.feed(line.decode("utf-8", "replace"), loop.time()):
                        emit(sample)
            finally:
                self._connected = False
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
            log.warning("NordicTrack: the adb link to %s ended; trying again in %.0f s", target, RETRY_S)
            await asyncio.sleep(RETRY_S)

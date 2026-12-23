# SPDX-License-Identifier: GPL-3.0-only
"""Ties one source, the session manager, the outputs and the status file together.

Data flow: source -> emit() -> session -> every output's update() (never blocking) and,
once a second and after each stroke, the status file. Commands from outputs (an app's
reset) go to the session, and the result goes out to every output at once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any

from . import status
from .metrics import Metrics, Sample, StrokeEvent
from .outputs import Output
from .protocols.ftms import Command
from .session import SessionManager
from .sources import Source

log = logging.getLogger(__name__)

TICK_S = 1.0
LOG_EVERY = 500  # an output that fails on every update: logged the first time, then once in this many
RESTART_S = (5.0, 60.0)  # a background job that ended with an error: started again after 5 s, up to 60 s


def _output_status(output: Output) -> dict[str, Any]:
    status = getattr(output, "status", None)
    if not callable(status):
        return {}
    try:
        result = status()
    except Exception:
        log.exception("Status of output %s failed", output.name)
        return {}
    return result if isinstance(result, dict) else {}


class App:
    def __init__(
        self,
        source: Source,
        outputs: Sequence[Output],
        session: SessionManager | None = None,
        status_path: Path | None = None,
        tick_s: float = TICK_S,
        clock: Callable[[], float] | None = None,
        background: Sequence[Callable[[], Coroutine[Any, Any, None]]] = (),
    ) -> None:
        self.source = source
        self.outputs = list(outputs)
        self.session = session or SessionManager(source.capabilities)
        self.status_path = status_path
        self.tick_s = tick_s
        self.last_tick: float | None = None  # when the tick loop last ran (watchdog.py)
        self._clock = clock
        self.background = list(background)  # e.g. the heart rate strap, run beside the source
        self.latest: Metrics | None = None
        self.failed: dict[str, str] = {}  # outputs that would not start, and why
        self._update_errors: dict[str, int] = {}  # per output, updates that raised

    def now(self) -> float:
        return self._clock() if self._clock is not None else asyncio.get_running_loop().time()

    # ------------------------------------------------------------------ flow

    def emit(self, msg: Sample | StrokeEvent) -> None:
        """Called by the source for every message."""
        caps = self.source.capabilities
        if caps != self.session.capabilities:
            self.session.capabilities = caps  # an FTMS rower shows what it sends as it goes
        m = self.session.on_sample(msg) if isinstance(msg, Sample) else self.session.on_stroke_event(msg)
        self._fan_out(m)
        if m.stroke_complete:
            self._write_status()

    def handle_command(self, command: Command) -> None:
        """A command from an app, through an output."""
        if command is Command.RESET:
            log.info("Reset: session totals to 0")
            self._fan_out(self.session.reset(self.now()))
        else:
            log.info("App command %s noted (no effect on the session)", command.value)

    def heart_rate(self, bpm: int, time: float, source: str) -> None:
        """A reading from a heart rate source that is not the rower (ANT+ or BLE strap)."""
        self._fan_out(self.session.on_heart_rate(bpm, time, source))

    def temperature(self, celsius: float, time: float) -> None:
        """A reading from the room's temperature sensor."""
        self._fan_out(self.session.on_temperature(celsius, time))

    def _fan_out(self, m: Metrics) -> None:
        self.latest = m
        for output in self.outputs:
            try:
                output.update(m)
            except Exception:
                # Logged the first time and then now and then: one that fails on every update
                # (four or more a second) would otherwise fill the log and wear the SD card.
                n = self._update_errors[output.name] = self._update_errors.get(output.name, 0) + 1
                if n % LOG_EVERY == 1:
                    log.exception("Output %s failed to take an update (%d time(s) so far)", output.name, n)

    def status_dict(self) -> dict[str, Any]:
        info = status.Status(
            source=self.source.name,
            source_connected=self.source.connected,
            outputs=self._outputs_status(),
        )
        return status.build(info, self.latest)

    def _outputs_status(self) -> dict[str, Any]:
        """Per output name; outputs that share a name (the BLE output on each dongle) are put
        together, their devices in one list (15 Dec 2026: the second dongle's hid the first's)."""
        out: dict[str, Any] = {name: {"failed": why} for name, why in self.failed.items()}
        for o in self.outputs:
            info = _output_status(o)
            before = out.get(o.name)
            if (
                isinstance(before, dict)
                and isinstance(info, dict)
                and "devices" in before
                and "devices" in info
            ):
                info = {**before, **info, "devices": [*before["devices"], *info["devices"]]}
            out[o.name] = info
        return out

    def _write_status(self) -> None:
        if self.status_path is None:
            return
        try:
            status.write(self.status_path, self.status_dict())
        except OSError as exc:
            log.warning("Could not write %s: %s", self.status_path, exc)

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(self.tick_s)
            self._fan_out(self.session.tick(self.now()))
            self._write_status()
            self.last_tick = self.now()

    # ------------------------------------------------------------------ lifecycle

    async def _keep_running(self, job: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """A background job (the strap, the uploads, the phone on the handle) that ends with an
        error is logged and started again. Before the 13 Dec 2026 review it just stopped, unseen,
        until the next restart of Oarlink."""
        name = getattr(job, "__qualname__", None) or repr(job)
        delay = RESTART_S[0]
        while True:
            try:
                await job()
                return  # done on its own
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception(
                    "Background job %s stopped with an error; starting it again in %.0f s", name, delay
                )
            await asyncio.sleep(delay)
            delay = min(delay * 2, RESTART_S[1])

    async def run(self) -> None:
        """Run until the source ends (a replay) or the task is cancelled."""
        started: list[Output] = []
        try:
            for output in self.outputs:
                try:
                    await output.start()
                except Exception as exc:
                    # One output that won't start (a dongle in use, a radio that refuses) must not
                    # stop the others or the recording: before the 13 Dec 2026 review it ended
                    # Oarlink, and systemd started it again every few seconds, for ever.
                    log.exception("Output %s did not start; running without it", output.name)
                    self.failed[output.name] = str(exc) or type(exc).__name__
                    continue
                started.append(output)
            self.outputs = started  # only those that started take updates
            helpers = [asyncio.create_task(self._tick_loop())]
            helpers += [asyncio.create_task(self._keep_running(job)) for job in self.background]
            try:
                await self.source.run(self.emit)
            finally:
                for task in helpers:
                    task.cancel()
                for task in helpers:
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
        finally:
            for output in reversed(started):
                try:
                    await output.stop()
                except Exception:
                    log.exception("Stopping output %s failed", output.name)
            self._write_status()

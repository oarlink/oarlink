# SPDX-License-Identifier: GPL-3.0-only
"""MQTT: the session state for Home Assistant, Node-RED and own dashboards.

After Open Rowing Monitor's mqtt.js (GPL-3.0), rewritten, publish only:

- `<topic>/metrics`: the state as JSON (protocols/mqtt.metrics_json) on every stroke, when
  the session state changes (rowing, paused, reset) and otherwise every IDLE_PUBLISH_S;
- `<topic>/status`: "online", retained, and "offline" as the will, so a dashboard sees
  when Oarlink is gone.

ORM also takes workout plans on a topic; here plans come from the Concept2 apps through
the PM5 only. A broker that is down or refuses does not hold up anything else: the output
tries again every RETRY_S and drops what it could not send.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import ssl
from collections.abc import Callable
from typing import Any

from ..metrics import Metrics, SessionState
from ..protocols import mqtt

log = logging.getLogger(__name__)

KEEPALIVE_S = 60
IDLE_PUBLISH_S = 10.0
RETRY_S = 15.0
CONNECT_TIMEOUT_S = 10.0
SEND_TIMEOUT_S = 10.0  # a broker that stops reading: the session ends and is made again
SAY_EVERY = 40  # failed tries in a row: the first is logged, then one in this many (10 minutes)


class MqttOutput:
    name = "mqtt"

    def __init__(
        self,
        broker: str,
        port: int = 1883,
        topic: str = "oarlink",
        username: str = "",
        password: str = "",
        tls: bool = False,
        idle_publish_s: float = IDLE_PUBLISH_S,
        retry_s: float = RETRY_S,
    ) -> None:
        self.broker = broker
        self.port = port
        self.topic = topic.strip("/")
        self.username = username
        self.password = password
        self.tls = tls
        self.idle_publish_s = idle_publish_s
        self.retry_s = retry_s
        self.connected = False
        self.published = 0
        self.last_error = ""
        self.failures = 0  # failed tries in a row
        self._latest: Metrics | None = None
        self._last_sent: tuple[int, SessionState, float] | None = None  # strokes, state, distance
        self._wake = asyncio.Event()
        self.batteries: Callable[[], list[dict[str, Any]]] | None = None  # battery.Batteries.all
        self._batteries_sent: list[dict[str, Any]] | None = None
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ Output

    async def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    def update(self, metrics: Metrics) -> None:
        self._latest = metrics
        last = self._last_sent
        if (
            last is None
            or metrics.strokes != last[0]
            or metrics.state is not last[1]
            or metrics.distance_m < last[2]
        ):
            self._wake.set()

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {"broker": f"{self.broker}:{self.port}", "connected": self.connected}
        if self.last_error:
            out["error"] = self.last_error
        return out

    # ------------------------------------------------------------------ connection

    async def _run(self) -> None:
        while True:
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except (TimeoutError, OSError, mqtt.MqttError, asyncio.IncompleteReadError) as exc:
                self.last_error = str(exc) or type(exc).__name__
                self.failures += 1
                if self.connected:
                    log.warning("MQTT broker %s: %s; trying again", self.broker, self.last_error)
                elif self.failures == 1 or self.failures % SAY_EVERY == 0:
                    # 14 Dec 2026 trial: a refusing broker gave a line every 15 s, for as long as it refused
                    log.info(
                        "MQTT broker %s: %s (%d time(s) in a row); trying again every %.0f s",
                        self.broker,
                        self.last_error,
                        self.failures,
                        self.retry_s,
                    )
            except Exception as exc:  # anything else (a broker name that isn't one) must not end the output
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.exception("MQTT broker %s: unexpected error; trying again", self.broker)
            finally:
                self.connected = False
            await asyncio.sleep(self.retry_s)

    async def _session(self) -> None:
        context = ssl.create_default_context() if self.tls else None
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.broker, self.port, ssl=context), CONNECT_TIMEOUT_S
        )
        try:
            status = f"{self.topic}/status"
            writer.write(
                mqtt.connect(
                    f"oarlink-{secrets.token_hex(4)}",
                    KEEPALIVE_S,
                    self.username,
                    self.password,
                    will=(status, b"offline"),
                )
            )
            await writer.drain()
            mqtt.check_connack(await asyncio.wait_for(reader.readexactly(4), CONNECT_TIMEOUT_S))
            self.connected = True
            self.last_error = ""
            self.failures = 0
            log.info("MQTT: publishing to %s on %s:%d", self.topic, self.broker, self.port)
            writer.write(mqtt.publish(status, b"online", retain=True))
            loop = asyncio.get_running_loop()
            jobs = {loop.create_task(self._drain(reader)), loop.create_task(self._publish_loop(writer))}
            try:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    job.result()  # raises what ended the session
            finally:
                for job in jobs:
                    job.cancel()
                for job in jobs:
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await job
                with contextlib.suppress(Exception):
                    writer.write(mqtt.publish(status, b"offline", retain=True) + mqtt.disconnect())
                    await asyncio.wait_for(writer.drain(), 2)
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _drain(self, reader: asyncio.StreamReader) -> None:
        """Read (and drop) what the broker sends: ping responses. EOF ends the session."""
        while await reader.read(256):
            pass
        raise ConnectionResetError("the broker closed the connection")

    async def _publish_loop(self, writer: asyncio.StreamWriter) -> None:
        loop = asyncio.get_running_loop()
        last_packet = loop.time()
        self._wake.set()  # send the current state straight away
        while True:
            wait = min(self.idle_publish_s, KEEPALIVE_S / 2)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), wait)
            self._wake.clear()
            batteries = self.batteries() if self.batteries is not None else None
            if batteries and batteries != self._batteries_sent:  # retained: a dashboard sees it at once
                message = json.dumps(batteries).encode()
                writer.write(mqtt.publish(f"{self.topic}/batteries", message, retain=True))
                self._batteries_sent = batteries
                last_packet = loop.time()
            m = self._latest
            if m is not None:
                writer.write(mqtt.publish(f"{self.topic}/metrics", mqtt.metrics_json(m)))
                self._last_sent = (m.strokes, m.state, m.distance_m)
                self.published += 1
                last_packet = loop.time()
            elif loop.time() - last_packet >= KEEPALIVE_S / 2:
                writer.write(mqtt.pingreq())
                last_packet = loop.time()
            await asyncio.wait_for(writer.drain(), SEND_TIMEOUT_S)

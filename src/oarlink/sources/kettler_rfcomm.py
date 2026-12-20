# SPDX-License-Identifier: GPL-3.0-only
"""A Kettler Coach S rower over classic Bluetooth (the Serial Port Profile), in its own thread.

Pair the rower with the Pi once (bluetoothctl: pair, trust) and put its address in [source]
rower_address. The RFCOMM channel of its Serial Port service (UUID 0x1101) is looked up with
sdptool when that is installed, else channel 1 is used ([source] rfcomm_channel sets it). The link
asks for encryption, as Kinomap's capture of the Coach S shows.

After the handshake (protocols/kettler.py), the setup reads go out one at a time, then every 0.5 s
the device details, the rowing telemetry, the resistance level and the heart rate; each read waits
up to 2 s for its answer. Unlike qdomyos-zwift, Oarlink does not set the resistance.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import select
import shutil
import socket
import struct
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable

from ..metrics import Capabilities
from ..protocols import kettler
from ..threads import post
from . import Emit, Message

log = logging.getLogger(__name__)

POLL_S = 0.5
ANSWER_TIMEOUT_S = 2.0
RETRY_S = 10.0
SOL_BLUETOOTH = 274
BT_SECURITY = 4
BT_SECURITY_MEDIUM = 2  # encrypted


def find_channel(address: str) -> int | None:
    """The RFCOMM channel of the device's Serial Port service, by sdptool (None if unknown)."""
    tool = shutil.which("sdptool")
    if tool is None:
        return None
    try:
        out = subprocess.run(
            [tool, "search", "--bdaddr", address, "SP"], capture_output=True, text=True, timeout=20
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"Serial Port.*?Channel: (\d+)", out, re.S) or re.search(r"Channel: (\d+)", out)
    return int(match.group(1)) if match else None


class KettlerSource:
    def __init__(
        self,
        address: str,
        channel: int = 0,
        connect: Callable[[str, int], socket.socket] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = "Kettler Coach S"
        self.address = address
        self.channel = channel
        self.decoder = kettler.CoachSDecoder()
        self._connect = connect or self._open
        self._clock = clock
        self._connected = False
        self._stop = threading.Event()

    @property
    def capabilities(self) -> Capabilities:
        return kettler.CAPABILITIES

    @property
    def connected(self) -> bool:
        return self._connected

    async def run(self, emit: Emit) -> None:
        loop = asyncio.get_running_loop()

        def deliver(messages: list[Message]) -> None:
            for msg in messages:
                emit(msg)

        self._stop.clear()
        thread = threading.Thread(
            target=self._thread, args=(lambda m: post(loop, deliver, m),), name="kettler", daemon=True
        )
        thread.start()
        try:
            while thread.is_alive():
                await asyncio.sleep(0.5)
        finally:
            self._stop.set()
            await asyncio.to_thread(thread.join, 3)

    @staticmethod
    def _open(address: str, channel: int) -> socket.socket:
        sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        with contextlib.suppress(OSError):
            sock.setsockopt(SOL_BLUETOOTH, BT_SECURITY, struct.pack("BB", BT_SECURITY_MEDIUM, 0))
        sock.settimeout(15)
        sock.connect((address, channel))
        sock.setblocking(False)
        return sock

    def _thread(self, send: Callable[[list[Message]], object]) -> None:
        while not self._stop.is_set():
            channel = self.channel or find_channel(self.address) or 1
            try:
                sock = self._connect(self.address, channel)
            except OSError as exc:
                log.warning("Kettler Coach S %s channel %d: cannot connect (%s)", self.address, channel, exc)
                self._stop.wait(RETRY_S)
                continue
            try:
                self._serve(sock, send)
            except (OSError, ConnectionError) as exc:
                log.warning("Kettler Coach S: %s", exc)
            finally:
                self._connected = False
                with contextlib.suppress(OSError):
                    sock.close()
            self._stop.wait(RETRY_S)

    def _serve(self, sock: socket.socket, send: Callable[[list[Message]], object]) -> None:
        buffer = bytearray()
        queue: deque[int] = deque()
        waiting: int | None = kettler.HANDSHAKE
        handshake = kettler.handshake_for(os.urandom(2))
        sock.sendall(kettler.encode(kettler.HANDSHAKE, kettler.READ, handshake))
        sent_at = self._clock()
        next_poll = sent_at
        authenticated = False
        while not self._stop.is_set():
            ready, _, _ = select.select([sock], [], [], 0.1)
            now = self._clock()
            if ready:
                data = sock.recv(4096)
                if not data:
                    raise ConnectionError("the rower closed the link")
                buffer += data
                if len(buffer) > 8192:
                    buffer.clear()
                for frame in kettler.consume(buffer):
                    if frame.sub == kettler.ERROR and frame.function == waiting:
                        if not authenticated:
                            raise ConnectionError("the rower refused the handshake")
                        waiting = None
                        continue
                    if (
                        waiting is not None
                        and frame.function == waiting
                        and frame.sub in (kettler.ANSWER, kettler.STATUS)
                    ):
                        if not authenticated:
                            if not kettler.valid_handshake(frame.payload):
                                raise ConnectionError("the rower's handshake answer is not valid")
                            authenticated = True
                            self._connected = True
                            log.info("Kettler Coach S connected at %s", self.address)
                            queue.extend(kettler.SETUP_READS)
                        waiting = None
                    messages = self.decoder.feed(frame, now)
                    if messages:
                        send(list(messages))
            if waiting is not None and now - sent_at > ANSWER_TIMEOUT_S:
                if not authenticated:
                    raise ConnectionError("no answer to the handshake")
                waiting = None
            if authenticated and waiting is None:
                if not queue and now >= next_poll:
                    queue.extend(kettler.POLL_READS)
                    next_poll = now + POLL_S
                if queue:
                    waiting = queue.popleft()
                    sock.sendall(kettler.encode(waiting, kettler.READ))
                    sent_at = now

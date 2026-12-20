# SPDX-License-Identifier: GPL-3.0-only
"""Input adapters: each turns one kind of rower into Samples and StrokeEvents.

A source runs until cancelled and hands every message to `emit`. It never blocks the
event loop; blocking I/O (pyserial for the S4) runs in a thread.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from ..metrics import Capabilities, Sample, StrokeEvent

Message = Sample | StrokeEvent
Emit = Callable[[Message], None]


class Source(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def capabilities(self) -> Capabilities: ...

    @property
    def connected(self) -> bool: ...

    async def run(self, emit: Emit) -> None: ...


class UnavailableSource:
    """Stands in when the chosen rower cannot work here (e.g. a SmartRow without a second
    radio), so Oarlink and its web page keep running and the setting can be changed."""

    def __init__(self, reason: str) -> None:
        self.name = f"not available: {reason}"

    @property
    def capabilities(self) -> Capabilities:
        return Capabilities()

    @property
    def connected(self) -> bool:
        return False

    async def run(self, emit: Emit) -> None:
        import asyncio

        await asyncio.Event().wait()  # until cancelled

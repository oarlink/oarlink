# SPDX-License-Identifier: GPL-3.0-only
"""Waiting with a time limit, without losing a request to stop.

On Python 3.11 asyncio.wait_for drops a cancellation that comes just as the awaited thing finishes:
it returns (or raises) that thing's result instead. A loop that tries again after a failure then
goes on for ever, and whoever stopped it waits for ever; most likely what hung CI on 22 Dec 2026, in
the tests of an MQTT broker that refuses. Python 3.12 made wait_for work as below.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

T = TypeVar("T")


async def within(what: Awaitable[T], seconds: float) -> T:
    """The result of `what`; TimeoutError (and `what` cancelled) when it takes longer."""
    async with asyncio.timeout(seconds):
        return await what

"""Handing results from a worker thread (openant's, the S4's serial reader) to the event loop."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any


def post(loop: asyncio.AbstractEventLoop, callback: Callable[..., Any], *args: Any) -> bool:
    """call_soon_threadsafe, but quiet once the loop has closed. On 13 Dec 2026 an ANT+ reading
    arrived while Oarlink was stopping after an error; call_soon_threadsafe raised "Event loop is
    closed", which ended openant's thread with a second traceback. A reading that comes too late
    is simply dropped. True if the callback was scheduled."""
    if loop.is_closed():
        return False
    try:
        loop.call_soon_threadsafe(callback, *args)
    except RuntimeError:  # closed between the check and the call
        return False
    return True

# SPDX-License-Identifier: GPL-3.0-only
"""Waiting with a time limit (waiting.py)."""

import asyncio

import pytest

from oarlink.waiting import within


def test_a_stop_that_comes_just_as_it_fails_is_kept():
    """asyncio.wait_for on Python 3.11 raises the failure here, and the stop is lost."""

    async def go():
        what = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(within(what, 5))
        await asyncio.sleep(0)
        what.set_exception(ConnectionRefusedError("refused"))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())


def test_the_result_the_failure_and_the_limit():
    async def answer():
        return 7

    async def fails():
        raise ConnectionRefusedError("refused")

    async def go():
        assert await within(answer(), 0) == 7
        with pytest.raises(ConnectionRefusedError):
            await within(fails(), 5)
        never = asyncio.get_running_loop().create_future()
        with pytest.raises(TimeoutError):
            await within(never, 0.01)
        assert never.cancelled()

    asyncio.run(go())

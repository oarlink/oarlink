import asyncio

from oarlink.threads import post


def test_post_schedules_on_an_open_loop():
    got: list[int] = []

    async def go() -> None:
        assert post(asyncio.get_running_loop(), got.append, 1)
        await asyncio.sleep(0)

    asyncio.run(go())
    assert got == [1]


def test_post_drops_a_late_reading_quietly():
    loop = asyncio.new_event_loop()
    loop.close()
    assert post(loop, lambda: None) is False  # call_soon_threadsafe would raise here

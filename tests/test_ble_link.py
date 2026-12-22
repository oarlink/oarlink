"""BleLink's retries: a strap that won't connect is tried less often, and not warned about at
every try, while heart rate comes another way (13 Dec 2026: 61 warnings in one session)."""

import asyncio
import contextlib
import logging
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("bleak")

from oarlink.sources import ble_link
from oarlink.sources.ble_link import BleLink


class Hub:
    async def find(self, _matcher):
        return NS(address="A0:9E:1A:12:34:56", name="Polar H10"), NS(local_name="Polar H10")

    @contextlib.asynccontextmanager
    async def paused(self):
        yield


class Failing:
    def __init__(self, *_a, **_kw):
        self.is_connected = False

    async def connect(self):
        raise TimeoutError()


def run(quiet, tries, monkeypatch):
    delays = []

    async def sleep(s):
        delays.append(s)
        if len(delays) >= tries:
            raise asyncio.CancelledError

    monkeypatch.setattr(ble_link.asyncio, "sleep", sleep)
    link = BleLink(
        "heart rate strap", "hci0", Hub(), lambda d, a: True, client_factory=Failing, quiet=lambda: quiet
    )

    async def go():
        with contextlib.suppress(asyncio.CancelledError):
            await link.run(lambda _c: asyncio.sleep(0))

    asyncio.run(go())
    return link, delays


def test_one_warning_then_quiet_lines(monkeypatch, caplog):
    with caplog.at_level(logging.DEBUG, logger="oarlink.sources.ble_link"):
        link, delays = run(False, 25, monkeypatch)
    assert link.failures == 25 and set(delays) == {ble_link.RETRY_DELAY_S}
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    infos = [r for r in caplog.records if r.levelno == logging.INFO and "connecting failed" in r.message]
    assert len(warnings) == 1 and len(infos) == 1  # the first, and the 20th
    assert sum("Looking for" in r.message and r.levelno == logging.INFO for r in caplog.records) == 1


def test_not_needed_now_tried_less_often_without_warnings(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger="oarlink.sources.ble_link"):
        _, delays = run(True, 5, monkeypatch)
    assert set(delays) == {ble_link.QUIET_RETRY_S}
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert "not needed now" in caplog.text


def test_a_failed_connection_names_the_device(monkeypatch, caplog):
    """19 Dec 2026: 38 timeouts, and the log did not say which device Oarlink was trying."""
    with caplog.at_level(logging.WARNING, logger="oarlink.sources.ble_link"):
        run(False, 1, monkeypatch)
    assert "heart rate strap Polar H10 [A0:9E:1A:12:34:56]: connecting failed" in caplog.text


def test_a_held_link_is_not_looked_for_and_lets_go(monkeypatch, caplog):
    """20 Dec 2026: the H10 by Bluetooth beside its ANT+ heart rate filled the Pi's radio. While
    held, the link neither looks for the strap nor keeps it."""
    found = []

    class CountingHub(Hub):
        async def find(self, matcher):
            found.append(1)
            return await super().find(matcher)

    class Connecting:
        def __init__(self, *_a, disconnected_callback=None, **_kw):
            self.is_connected = False
            self.dropped = False

        async def connect(self):
            self.is_connected = True

        async def disconnect(self):
            self.is_connected = False
            self.dropped = True

    held = [False]
    clients = []

    def factory(*a, **kw):
        clients.append(Connecting(*a, **kw))
        return clients[-1]

    sleeps = []

    async def sleep(s):
        sleeps.append(s)
        if len(sleeps) > 3:
            raise asyncio.CancelledError

    async def wait_for(aw, timeout):
        aw.close()
        held[0] = True  # the ANT+ strap took over while connected
        raise TimeoutError

    monkeypatch.setattr(ble_link.asyncio, "sleep", sleep)
    monkeypatch.setattr(ble_link.asyncio, "wait_for", wait_for)
    link = BleLink(
        "heart rate strap",
        "hci0",
        CountingHub(),
        lambda d, a: True,
        client_factory=factory,
        hold=lambda: held[0],
    )

    async def go():
        with contextlib.suppress(asyncio.CancelledError):
            await link.run(lambda _c: asyncio.sleep(0))

    with caplog.at_level(logging.INFO, logger="oarlink.sources.ble_link"):
        asyncio.run(go())
    assert clients[0].dropped and "letting it go" in caplog.text
    assert len(found) == 1 and set(sleeps) - {0} == {ble_link.HOLD_CHECK_S}  # not looked for again
    assert "disconnected; looking again" not in caplog.text


def test_a_device_whose_address_changes_is_found_again_by_its_name():
    """21 Dec 2026 (PiRowFlo ff73636): a phone passing a rower on changes its address every few
    minutes; after the first connection it was looked for at the old address only."""

    class Client:
        is_connected = True

        def __init__(self, *_a, **_kw):
            pass

        async def connect(self):
            pass

    class PhoneHub(Hub):
        async def find(self, _matcher):
            return NS(address="5A:11:22:33:44:55", name="SmartRow app", details={}), NS(
                local_name="SmartRow app"
            )

    link = BleLink("rower", "hci0", PhoneHub(), lambda d, a: True, client_factory=Client)

    async def go():
        async def connected(_c):
            raise asyncio.CancelledError

        with contextlib.suppress(asyncio.CancelledError):
            await link.run(connected)

    asyncio.run(go())
    assert link.pinned_name == "SmartRow app"
    later = NS(address="6B:99:88:77:66:55", name="SmartRow app")
    assert link._wanted(later, NS(local_name="SmartRow app"))
    assert not link._wanted(NS(address="6B:00:00:00:00:01", name="Other"), NS(local_name="Other"))
    # a fixed address stays the way back
    fixed = BleLink("strap", "hci0", Hub(), lambda d, a: True, address="A0:9E:1A:12:34:56")
    assert fixed.pinned_name is None and not fixed._wanted(later, NS(local_name="SmartRow app"))


def test_stopping_lets_the_link_go():
    """22 Dec 2026, on the Pi: BlueZ keeps a link whose program ended, and the strap can't be found again."""
    clients = []

    class Client:
        is_connected = True

        def __init__(self, *_a, **_kw):
            clients.append(self)
            self.dropped = False

        async def connect(self):
            pass

        async def disconnect(self):
            self.dropped = True

    link = BleLink("heart rate strap", "hci0", Hub(), lambda d, a: True, client_factory=Client)

    async def go():
        task = asyncio.create_task(link.run(lambda _c: asyncio.sleep(0)))
        await asyncio.sleep(0.05)
        assert link.connected
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert clients[0].dropped and link.client is None


def test_links_left_behind_only_our_own():
    from oarlink.sources.stale_links import DEVICE, left_behind

    def dev(address, connected):
        return {DEVICE: {"Address": NS(value=address), "Connected": NS(value=connected)}}

    objects = {
        "/a": dev("24:AC:AC:07:C4:D8", True),
        "/b": dev("D8:E2:E9:99:30:91", False),
        "/c": dev("11:22:33:44:55:66", True),  # another program's
        "/org/bluez/hci0": {"org.bluez.Adapter1": {}},
    }
    ours = {"24:AC:AC:07:C4:D8", "D8:E2:E9:99:30:91"}
    assert left_behind(objects, ours) == [("/a", "24:AC:AC:07:C4:D8")]

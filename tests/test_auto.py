import asyncio
import contextlib
from types import SimpleNamespace
from typing import ClassVar

import pytest

pytest.importorskip("bleak")

from oarlink.metrics import Capabilities
from oarlink.sources.auto import AutoSource
from oarlink.sources.scan import ScanHub

FTMS = "00001826-0000-1000-8000-00805f9b34fb"
SMARTROW = "00001234-0000-1000-8000-00805f9b34fb"


class FakeScanner:
    last = None

    def __init__(self, callback, bluez):
        assert "adapter" in bluez  # bleak 3: the adapter in the bluez argument
        self.callback = callback
        FakeScanner.last = self

    async def start(self): ...
    async def stop(self): ...


def adv(*uuids, sd=None):
    return SimpleNamespace(service_uuids=list(uuids), service_data=sd or {}, local_name=None)


def dev(address):
    return SimpleNamespace(address=address, name=None)


ROWER_SD = {FTMS: bytes.fromhex("011000")}


class Dummy:
    def __init__(self, kind, address):
        self.name, self.address, self.kind = kind, address, kind
        self.capabilities = Capabilities()
        self.connected = True

    async def run(self, emit):
        await asyncio.sleep(0)


def make(s4=False, hub=True, **kw):
    async def s4_present():
        return s4() if callable(s4) else s4

    return AutoSource(
        factory=Dummy,
        hub=ScanHub("hci0", scanner_factory=FakeScanner) if hub else None,
        s4_present=s4_present,
        poll_s=0.01,
        **kw,
    )


async def advertise_after(delay, *devices):
    await asyncio.sleep(delay)
    for d, a in devices:
        FakeScanner.last.callback(d, a)


def test_s4_when_no_smartrow_shows_up():
    src = make(s4=True, grace_s=0.05)
    assert asyncio.run(src.choose()) == ("s4", None)


def test_smartrow_wins_over_s4():
    async def go():
        src = make(s4=True, grace_s=1.0)
        task = asyncio.create_task(src.choose())
        await asyncio.sleep(0.02)
        FakeScanner.last.callback(dev("SR:01"), adv(SMARTROW))
        return await task

    assert asyncio.run(go()) == ("smartrow", "SR:01")


class Runner(Dummy):
    """A source that runs until cancelled, and notes that it was stopped."""

    stopped: ClassVar[list[str]] = []

    async def run(self, emit):
        try:
            await asyncio.Event().wait()
        finally:
            Runner.stopped.append(self.kind)


def test_s4_makes_way_for_a_smartrow_until_the_first_stroke():
    async def go(rowed):
        Runner.stopped = []
        src = make(s4=True, grace_s=0.02, may_switch=lambda: not rowed)
        src.factory = Runner
        task = asyncio.create_task(src.run(lambda m: None))
        await asyncio.sleep(0.1)
        assert src.chosen == ("s4", None)
        FakeScanner.last.callback(dev("SR:01"), adv(SMARTROW))
        await asyncio.sleep(0.05)
        chosen, stopped = src.chosen, list(Runner.stopped)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return chosen, stopped

    assert asyncio.run(go(rowed=False)) == (("smartrow", "SR:01"), ["s4"])
    # Rowing started on the S4: it stays, and no scanning goes on for a SmartRow.
    chosen, stopped = asyncio.run(go(rowed=True))
    assert chosen == ("s4", None) and stopped == []


def test_smartrow_is_chosen_and_pinned():
    async def go():
        src = make()
        task = asyncio.create_task(src.run(lambda m: None))
        await asyncio.sleep(0.02)
        FakeScanner.last.callback(dev("F9:FA:97:00:00:01"), adv(SMARTROW))
        await task
        return src

    src = asyncio.run(go())
    assert src.chosen == ("smartrow", "F9:FA:97:00:00:01")
    assert src.inner.address == "F9:FA:97:00:00:01"
    assert src.name == "smartrow (chosen automatically)"


def test_ftms_waits_for_a_smartrow_that_shows_up_too():
    async def go():
        src = make(grace_s=1.0)
        task = asyncio.create_task(src.choose())
        await asyncio.sleep(0.02)
        FakeScanner.last.callback(dev("CC:01"), adv(FTMS, sd=ROWER_SD))
        await asyncio.sleep(0.05)
        FakeScanner.last.callback(dev("SR:01"), adv(SMARTROW))
        return await task

    assert asyncio.run(go()) == ("smartrow", "SR:01")


def test_ftms_alone_after_the_grace_time():
    async def go():
        src = make(grace_s=0.1)
        task = asyncio.create_task(src.choose())
        await asyncio.sleep(0.02)
        FakeScanner.last.callback(dev("CC:01"), adv(FTMS, sd=ROWER_SD))
        FakeScanner.last.callback(dev("BIKE"), adv(FTMS, sd={FTMS: bytes.fromhex("012000")}))
        return await task

    assert asyncio.run(go()) == ("ftms", "CC:01")


def test_a_concept2_pm5_is_read_as_a_pm5():
    pm5 = "ce060000-43e5-11e4-916c-0800200c9a66"

    async def go():
        src = make(grace_s=0.1)
        task = asyncio.create_task(src.choose())
        await asyncio.sleep(0.02)
        FakeScanner.last.callback(dev("C2:01"), adv(pm5))
        return await task

    assert asyncio.run(go()) == ("pm5", "C2:01")


def test_a_concept2_pm_on_usb():
    async def yes():
        return True

    src = make(hub=False, pm_usb_present=yes)
    assert asyncio.run(src.choose()) == ("pm_usb", None)


def test_an_ftms_rower_known_by_its_name():
    from oarlink.sources.ftms_ble import is_ftms_rower

    named = SimpleNamespace(service_uuids=[], service_data={}, local_name="KS-HT-WMX-Ultra")
    assert is_ftms_rower(dev("KS:01"), named)
    xebex = SimpleNamespace(service_uuids=[], service_data={}, local_name="XEBEX-AR2-1")
    assert is_ftms_rower(dev("XE:01"), xebex)
    other = SimpleNamespace(service_uuids=[], service_data={}, local_name="KS-H1 bike")
    assert not is_ftms_rower(dev("KS:02"), other)
    bike = adv(FTMS, sd={FTMS: bytes.fromhex("012000")})  # FTMS, but a bike
    bike.local_name = "ROWER bike?"
    assert not is_ftms_rower(dev("KS:03"), bike)


def test_a_dyaco_rower_by_its_whole_name():
    from oarlink.sources.ftms_ble import is_ftms_rower

    def named(name):
        return SimpleNamespace(service_uuids=[], service_data={}, local_name=name)

    for name in ("SR500", "CSC900 - 1A2B", "cvc800 -00ff", "SR550 "):
        assert is_ftms_rower(dev("DY:01"), named(name)), name
    for name in ("SR5000", "SR500 bike", "CSC900 - 1A2", "CSC900 - WXYZ", "MY SR500"):
        assert not is_ftms_rower(dev("DY:02"), named(name)), name


def test_own_devices_and_no_radio():
    async def go():
        src = make(exclude=lambda: {"F2:C0:57:00:00:10"}, grace_s=0.05)
        task = asyncio.create_task(src.choose())
        await asyncio.sleep(0.02)
        FakeScanner.last.callback(dev("f2:c0:57:00:00:10"), adv(FTMS, sd=ROWER_SD))  # ourselves
        await asyncio.sleep(0.05)
        assert not task.done()
        task.cancel()

    asyncio.run(go())
    # One radio: only the S4 can be chosen.
    calls = []

    def s4():
        calls.append(1)
        return len(calls) > 2

    assert asyncio.run(make(s4=s4, hub=False).choose()) == ("s4", None)


def test_after_a_power_handle_it_looks_on(monkeypatch):
    from oarlink.sources import auto
    from oarlink.sources.smartrow_ble import POWER_HANDLE, PowerHandle

    class Handle(Dummy):
        found_by_itself = False
        problem = POWER_HANDLE

        async def run(self, emit):
            assert self.found_by_itself
            raise PowerHandle(self.address)

    monkeypatch.setattr(auto, "SmartRowSource", Handle)
    both = adv(SMARTROW, FTMS, sd=ROWER_SD)  # it also offers FTMS: not taken for that rower either

    async def go():
        src = make(grace_s=0.05)
        src.factory = lambda kind, address: (Handle if kind == "smartrow" else Dummy)(kind, address)
        task = asyncio.create_task(src.run(lambda m: None))
        await asyncio.sleep(0.02)
        FakeScanner.last.callback(dev("E1:00:00:00:00:01"), both)
        await asyncio.sleep(0.05)
        FakeScanner.last.callback(dev("E1:00:00:00:00:01"), both)
        assert src.chosen == ("smartrow", "E1:00:00:00:00:01") and src.problem == POWER_HANDLE
        FakeScanner.last.callback(dev("E2:00:00:00:00:02"), adv(FTMS, sd=ROWER_SD))
        await asyncio.wait_for(task, 5)
        return src

    src = asyncio.run(go())
    assert src.chosen == ("ftms", "E2:00:00:00:00:02") and src.problem == POWER_HANDLE

"""Phase-2 BLE pieces without a radio: shared scanner, heart rate strap, FTMS source."""

import asyncio
import struct
from types import SimpleNamespace
from typing import ClassVar

import pytest

pytest.importorskip("bleak")

from oarlink.metrics import Counter, Sample
from oarlink.protocols import heartrate
from oarlink.sources.ftms_ble import FtmsSource, is_ftms_rower
from oarlink.sources.heartrate_ble import HeartRateStrap, is_strap
from oarlink.sources.scan import ScanHub

FTMS = "00001826-0000-1000-8000-00805f9b34fb"
HRS = heartrate.SERVICE_UUID
SMARTROW = "00001234-0000-1000-8000-00805f9b34fb"


def adv(*uuids, service_data=None, name=None):
    return SimpleNamespace(service_uuids=list(uuids), service_data=service_data or {}, local_name=name)


def dev(address, name=None):
    return SimpleNamespace(address=address, name=name)


class FakeScanner:
    instances: ClassVar[list["FakeScanner"]] = []

    def __init__(self, callback, bluez):
        adapter = bluez["adapter"]  # bleak 3: the adapter in the bluez argument
        self.callback, self.adapter, self.running = callback, adapter, False
        FakeScanner.instances.append(self)

    async def start(self):
        self.running = True

    async def stop(self):
        self.running = False


# ---------------------------------------------------------------- heart rate parsing


def test_heart_rate_parse():
    assert heartrate.parse(bytes([0x00, 72])) == heartrate.Measurement(72, None)
    m = heartrate.parse(bytes([0x16, 80]) + struct.pack("<HH", 1024, 512))  # contact + RR
    assert m == heartrate.Measurement(80, True, (1.0, 0.5))
    assert heartrate.parse(bytes([0x01]) + struct.pack("<H", 300)).bpm == 300
    assert not heartrate.usable(heartrate.parse(bytes([0x04, 70])))  # contact supported, not detected
    with pytest.raises(ValueError):
        heartrate.parse(b"\x01\x10")


# ---------------------------------------------------------------- matchers


def test_matchers_tell_rower_strap_and_others_apart():
    commodule = adv(FTMS, HRS, service_data={FTMS: bytes.fromhex("011000")})
    bike = adv(FTMS, service_data={FTMS: bytes.fromhex("012000")})
    h10 = adv(HRS, name="Polar H10 ABCD1234")
    assert is_ftms_rower(dev("A"), commodule) and not is_ftms_rower(dev("B"), bike)
    assert is_strap(dev("C"), h10)
    assert not is_strap(dev("A"), commodule)  # the ComModule relays heart rate but is no strap
    assert not is_strap(dev("D"), adv(SMARTROW, HRS))


# ---------------------------------------------------------------- shared scanner


def test_one_scanner_serves_rower_and_strap():
    async def go():
        FakeScanner.instances.clear()
        hub = ScanHub("hci0", scanner_factory=FakeScanner)
        rower = asyncio.create_task(hub.find(lambda d, a: FTMS in a.service_uuids))
        strap = asyncio.create_task(
            hub.find(lambda d, a: HRS in a.service_uuids and FTMS not in a.service_uuids)
        )
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert len(FakeScanner.instances) == 1 and hub.scanning
        cb = FakeScanner.instances[0].callback
        cb(dev("H10"), adv(HRS))  # the strap is found while the rower is still looked for
        assert (await strap)[0].address == "H10"
        assert hub.scanning and not rower.done()
        cb(dev("ROWER"), adv(FTMS))
        assert (await rower)[0].address == "ROWER"
        await asyncio.sleep(0)
        assert not hub.scanning  # nobody waiting: scanner stopped

    asyncio.run(go())


def test_scanning_pauses_while_connecting():
    async def go():
        FakeScanner.instances.clear()
        hub = ScanHub("hci0", scanner_factory=FakeScanner)
        waiting = asyncio.create_task(hub.find(lambda d, a: False))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert hub.scanning
        async with hub.paused():
            assert not hub.scanning
        assert hub.scanning  # someone still waits: scanning again
        waiting.cancel()

    asyncio.run(go())


# ---------------------------------------------------------------- strap and FTMS source


def test_strap_reports_readings_and_stays_quiet_without_contact():
    got = []

    async def go():
        strap = HeartRateStrap(
            "hci0", lambda bpm, t, src: got.append((bpm, src)), hub=ScanHub("hci0", FakeScanner)
        )
        strap.on_measurement(bytes([0x16, 120]) + struct.pack("<H", 500))
        strap.on_measurement(bytes([0x04, 119]))  # strap off the chest
        strap.on_measurement(b"\x01")
        return strap

    strap = asyncio.run(go())
    assert got == [(120, "ble_strap")]
    assert (strap.no_contact, strap.errors) == (1, 1)


def test_strap_hands_on_its_rr_intervals_for_hrv():
    rr = []

    async def go():
        strap = HeartRateStrap("hci0", lambda *_: None, hub=ScanHub("hci0", FakeScanner), on_rr=rr.append)
        strap.on_measurement(bytes([0x16, 75]) + struct.pack("<HH", 820, 830))  # contact, two intervals
        strap.on_measurement(bytes([0x06, 75]))  # no interval in this one
        strap.on_measurement(bytes([0x14, 74]) + struct.pack("<H", 840))  # off the chest: nothing

    asyncio.run(go())
    assert rr == [(820 / 1024, 830 / 1024)]


def test_ftms_source_emits_rower_data_and_relayed_heart_rate():
    got = []

    async def go():
        src = FtmsSource("hci0", hub=ScanHub("hci0", FakeScanner))
        src.on_rower_data(got.append, bytes.fromhex("2c0f2e1d003f0100a70000000c00a30200001d7e00"))
        src.on_heart_rate(got.append, bytes([0x00, 101]))
        return src

    src = asyncio.run(go())
    assert got[0].counters[Counter.DISTANCE_M] == 319
    assert isinstance(got[1], Sample) and got[1].heart_rate_bpm == 101
    assert Counter.ENERGY_KCAL in src.capabilities.counters

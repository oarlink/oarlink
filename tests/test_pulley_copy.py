"""The pulley copy beside the FTMS rower on one Bumble device, with a SmartRow app and a
fitness app on Bumble's in-process virtual radio link."""

import asyncio

import pytest

pytest.importorskip("bumble")

from bumble import hci
from bumble.controller import Controller
from bumble.core import UUID
from bumble.device import Device, Peer
from links import SetsLink

from oarlink.outputs import pulley_copy
from oarlink.outputs.ble import BleOutput
from oarlink.outputs.ftms_ble import FtmsPersona
from oarlink.outputs.pulley_copy import advertisement
from oarlink.protocols import ftms
from oarlink.pulley import CharSpec, PulleyBridge, PulleySnapshot, ServiceSpec, short_uuid

WRITE, NOTIFY = 0x0E, 0x10
WWR = frozenset({"write-without-response"})  # the pulley's handles as BlueZ would report them
SNAPSHOT = PulleySnapshot(
    address="F9:FA:97:00:00:01",
    name="SmartRow 1234",
    manufacturer_data={0x0059: b"\x12\x34"},
    services=(
        ServiceSpec(
            "00001234-0000-1000-8000-00805f9b34fb",
            (
                CharSpec(
                    "00001235-0000-1000-8000-00805f9b34fb", WRITE, frozenset({"write-without-response"})
                ),
                CharSpec("00001236-0000-1000-8000-00805f9b34fb", NOTIFY, frozenset({"notify"})),
            ),
        ),
    ),
)


async def central(link, name, address, target):
    controller = Controller(name, link=link)
    device = Device.with_hci(name, hci.Address(address), controller, controller)
    await device.power_on()
    connection = await device.connect(hci.Address(target), timeout=5)
    peer = Peer(connection)
    await peer.discover_services()
    return peer


def uuids(peer):
    return {s.uuid for s in peer.services}


async def scenario():
    link = SetsLink()
    bridge = PulleyBridge()
    to_pulley = []
    bridge.to_pulley = lambda handle, data: to_pulley.append((handle, data))
    c = Controller("oarlink", link=link)
    rower = FtmsPersona(interval_s=0.05)
    out = BleOutput([rower], hci_source=c, hci_sink=c)
    pulley_copy.offer(out, bridge)
    bridge.pulley_described(SNAPSHOT)  # the source, at its first connection: may come first
    await out.start()
    await asyncio.sleep(0.5)
    assert [p.label for p in out.personas] == ["copy of the pulley", "FTMS rower"]

    app = await central(link, "smartrow-app", "F0:00:00:00:00:01", pulley_copy.DEFAULT_ADDRESS)
    fitness = await central(link, "fitness-app", "F0:00:00:00:00:02", rower.address)

    (service,) = app.get_services_by_uuid(UUID.from_16_bits(0x1234))
    await service.discover_characteristics()
    (notify,) = service.get_characteristics_by_uuid(UUID.from_16_bits(0x1236))
    (write,) = service.get_characteristics_by_uuid(UUID.from_16_bits(0x1235))
    attached_before = bridge.app_attached()
    received = []
    await notify.subscribe(lambda v: received.append(bytes(v)))
    await write.write_value(b"$", with_response=False)
    await asyncio.sleep(0.1)
    bridge.from_pulley(NOTIFY, b"c@@@BF  0  441F4\r")
    bridge.from_pulley(0x99, b"unknown handle: dropped")
    await asyncio.sleep(0.3)
    attached = bridge.app_attached()
    (gap,) = app.get_services_by_uuid(UUID.from_16_bits(0x1800))
    await gap.discover_characteristics()
    (name,) = gap.get_characteristics_by_uuid(UUID.from_16_bits(0x2A00))
    assert bytes(await name.read_value()) == b"SmartRow 1234"  # the pulley's name, not Oarlink's
    result = uuids(app), uuids(fitness), received, to_pulley, attached_before, attached
    await out.stop()
    return result


def test_each_app_sees_only_its_own_device_and_data_passes_untouched():
    app_sees, fitness_sees, received, to_pulley, before, attached = asyncio.run(scenario())
    assert UUID.from_16_bits(0x1234) in app_sees
    assert UUID.from_16_bits(ftms.SERVICE_UUID_16) not in app_sees
    assert UUID.from_16_bits(ftms.SERVICE_UUID_16) in fitness_sees
    assert UUID.from_16_bits(0x1234) not in fitness_sees
    assert received == [b"c@@@BF  0  441F4\r"]
    assert to_pulley == [(WRITE, b"$")]
    assert (before, attached) == (False, True)


def test_advertisement_and_bridge():
    adv, scan_rsp = advertisement("SmartRow 1234", {0x0059: b"\x12\x34"})
    assert b"\x03\x03\x34\x12" in adv and b"SmartRow 1234" in adv
    assert b"\xff\x59\x00\x12\x34" in scan_rsp
    assert short_uuid("00001234-0000-1000-8000-00805f9b34fb") == 0x1234
    assert short_uuid("6e400001-b5a3-f393-e0a9-e50e24dcca9e") is None

    bridge = PulleyBridge()
    seen = []
    bridge.on_snapshot(seen.append)
    bridge.pulley_described(SNAPSHOT)
    bridge.pulley_described(PulleySnapshot("other", "other"))  # the copy keeps its first layout
    late = []
    bridge.on_snapshot(late.append)
    assert seen == [SNAPSHOT] and late == [SNAPSHOT]
    assert SNAPSHOT.char(NOTIFY).uuid.startswith("00001236") and SNAPSHOT.char(1) is None


async def copy_alone():
    link = SetsLink()
    bridge = PulleyBridge()
    bridge.to_pulley = lambda handle, data: None
    c = Controller("oarlink", link=link)
    out = BleOutput([], hci_source=c, hci_sink=c)
    pulley_copy.offer(out, bridge)
    await out.start()  # nothing to offer until the pulley is found
    await asyncio.sleep(0.3)
    assert out.personas == [] and out.status()["devices"] == [] and out.status()["sets"]
    bridge.pulley_described(SNAPSHOT)
    await asyncio.sleep(0.5)
    assert [p.label for p in out.personas] == ["copy of the pulley"]
    app = await central(link, "smartrow-app", "F0:00:00:00:00:01", pulley_copy.DEFAULT_ADDRESS)
    assert UUID.from_16_bits(0x1234) in uuids(app)
    assert out.status()["devices"][0]["apps"] == 1
    await out.stop()


def test_the_copy_alone():
    """24 Dec 2026, David: the copy asked for FTMS or PM5 beside it."""
    asyncio.run(copy_alone())


async def nothing_on_a_radio_without_sets():
    c = Controller("oarlink", link=SetsLink())
    out = BleOutput([], hci_source=c, hci_sink=c, use_sets=False)
    await out.start()
    assert out.personas == [] and not out.device.is_advertising
    await out.stop()


def test_a_radio_without_sets_and_nothing_to_offer_stays_quiet():
    asyncio.run(nothing_on_a_radio_without_sets())

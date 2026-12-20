"""Cycling Power and Cycling Speed and Cadence for watches: the messages, and the personas
on Bumble's in-process virtual radio link."""

import asyncio
import struct

import pytest

from oarlink.metrics import Capabilities, Metrics, SessionState
from oarlink.protocols import cycling


def metrics(t, distance, strokes, power=150.0, state=SessionState.ROWING):
    return Metrics(
        time=t, state=state, capabilities=Capabilities(), distance_m=distance, strokes=strokes, power_w=power
    )


def test_a_wheel_revolution_is_timed_where_it_was_completed():
    rev = cycling.Revolutions(wheel_m=2.0)
    rev.update(metrics(100.0, 0.0, 0))
    rev.update(metrics(101.0, 3.0, 1))  # 1.5 revolutions: the first ended 2/3 into the second
    assert rev.wheel == 1 and rev.wheel_time == pytest.approx(100.0 + 2 / 3)
    assert rev.crank == 1 and rev.crank_time == 101.0
    rev.update(metrics(102.0, 5.0, 1))  # the second ended at 4 m: half-way
    assert rev.wheel == 2 and rev.wheel_time == pytest.approx(101.5)
    assert rev.crank == 1 and rev.crank_time == 101.0  # no new stroke: the time stays


def test_counts_keep_going_across_a_reset():
    rev = cycling.Revolutions(wheel_m=2.0)
    rev.update(metrics(0.0, 100.0, 40))
    rev.update(metrics(1.0, 104.0, 41))
    assert (rev.wheel, rev.crank) == (2, 1)
    rev.update(metrics(2.0, 2.0, 1))  # the session was reset and rowed on: 2 m, 1 stroke
    assert (rev.wheel, rev.crank) == (3, 2)


def test_cps_measurement():
    rev = cycling.Revolutions(wheel_m=2.0)
    rev.update(metrics(0.0, 0.0, 0))
    rev.update(metrics(40.0, 200.0, 10))
    flags, power, wheel, wheel_t, crank, crank_t = struct.unpack(
        "<HhIHHH", cycling.cps_measurement(metrics(40.0, 200.0, 10, power=187.4), rev)
    )
    assert flags == 0x30 and power == 187
    assert wheel == 100 and wheel_t == 40 * 2048 % 65536
    assert crank == 10 and crank_t == 40 * 1024
    paused = cycling.cps_measurement(metrics(41.0, 200.0, 10, state=SessionState.PAUSED), rev)
    assert struct.unpack("<h", paused[2:4])[0] == 0
    assert struct.unpack("<h", cycling.cps_measurement(None, rev)[2:4])[0] == 0


def test_csc_measurement():
    rev = cycling.Revolutions(wheel_m=2.096)
    rev.update(metrics(0.0, 0.0, 0))
    rev.update(metrics(70.0, 500.0, 30))
    flags, wheel, wheel_t, crank, crank_t = struct.unpack("<BIHHH", cycling.csc_measurement(rev))
    assert flags == 0x03 and wheel == 238  # 500 m / 2.096 m
    assert wheel_t == round(rev.wheel_time * 1024) % 65536 and wheel_t != 0
    assert crank == 30 and crank_t == 70 * 1024 % 65536


def test_control_points_say_not_supported():
    assert cycling.control_point_response(bytes([0x01, 0x10, 0x08]), cps=False) == bytes([0x10, 0x01, 0x02])
    assert cycling.control_point_response(bytes([0x04]), cps=True) == bytes([0x20, 0x04, 0x02])


# ---------------------------------------------------------------------- on the radio

bumble = pytest.importorskip("bumble")


async def cycling_beside_ftms():
    from bumble import hci
    from bumble.controller import Controller
    from bumble.core import UUID
    from bumble.device import Device, Peer
    from links import SetsLink

    from oarlink.outputs.ble import BleOutput
    from oarlink.outputs.cycling_ble import CyclingPersona
    from oarlink.outputs.ftms_ble import FtmsPersona

    link = SetsLink()
    c = Controller("oarlink", link=link)
    cps = CyclingPersona(True, interval_s=0.05, wheel_mm=2000)
    csc = CyclingPersona(False, interval_s=0.05)
    out = BleOutput([FtmsPersona(), cps, csc], hci_source=c, hci_sink=c)
    await out.start()

    controller = Controller("watch", link=link)
    device = Device.with_hci("watch", hci.Address("F0:00:00:00:00:04"), controller, controller)
    await device.power_on()
    peer = Peer(await device.connect(hci.Address(cps.address), timeout=5))
    await peer.discover_services()
    seen = {s.uuid for s in peer.services}
    (service,) = peer.get_services_by_uuid(UUID.from_16_bits(cycling.CPS_SERVICE))
    await service.discover_characteristics()
    (measurement,) = service.get_characteristics_by_uuid(UUID.from_16_bits(cycling.CPS_MEASUREMENT))
    (feature,) = service.get_characteristics_by_uuid(UUID.from_16_bits(cycling.CPS_FEATURE))
    (gap,) = peer.get_services_by_uuid(UUID.from_16_bits(0x1800))
    await gap.discover_characteristics()
    (name,) = gap.get_characteristics_by_uuid(UUID.from_16_bits(0x2A00))
    received = []
    await measurement.subscribe(lambda v: received.append(bytes(v)))
    out.update(metrics(10.0, 0.0, 0))
    out.update(metrics(11.0, 10.0, 1))
    await asyncio.sleep(0.2)
    result = (
        [p.label for p in out.personas],
        seen,
        bytes(await feature.read_value()),
        bytes(await name.read_value()).decode(),
        received,
    )
    await out.stop()
    return result


def test_cycling_personas_beside_the_ftms_rower():
    from bumble.core import UUID

    from oarlink.protocols import ftms

    labels, seen, feature, name, received = asyncio.run(cycling_beside_ftms())
    assert labels == ["FTMS rower", "Cycling power (CPS)", "Speed and cadence (CSC)"]
    assert UUID.from_16_bits(cycling.CPS_SERVICE) in seen
    assert UUID.from_16_bits(cycling.CSC_SERVICE) not in seen
    assert UUID.from_16_bits(ftms.SERVICE_UUID_16) not in seen
    assert feature == cycling.CPS_FEATURES
    assert name == "Oarlink CPS"
    assert received and struct.unpack("<HhI", received[-1][:8]) == (0x30, 150, 5)


def test_cycling_advertisements():
    from oarlink.outputs.cycling_ble import CyclingPersona

    adv, scan_rsp = CyclingPersona(True).advertisement()
    assert bytes([3, 0x03, 0x18, 0x18]) in adv and bytes([3, 0x19, 0x84, 0x04]) in adv
    assert b"Oarlink CPS" in adv + scan_rsp and len(adv) <= 31
    adv, _ = CyclingPersona(False, "Garage").advertisement()
    assert bytes([3, 0x03, 0x16, 0x18]) in adv and bytes([3, 0x19, 0x85, 0x04]) in adv
    assert b"Garage CSC" in adv

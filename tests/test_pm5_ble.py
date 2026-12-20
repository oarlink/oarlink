"""The PM5 beside the FTMS rower on one Bumble device (sets), and alone on a radio without
sets, with apps on Bumble's in-process virtual radio link."""

import asyncio
import datetime as dt

import pytest

pytest.importorskip("bumble")

from bumble import hci
from bumble.controller import Controller
from bumble.core import UUID
from bumble.device import Device, Peer
from bumble.link import LocalLink
from links import SetsLink

from oarlink.metrics import Capabilities, Counter, Live, Metrics, SessionState
from oarlink.outputs.ble import BleOutput
from oarlink.outputs.ftms_ble import FtmsPersona
from oarlink.outputs.pm5_ble import Pm5Persona
from oarlink.protocols import ftms, pm5

WHEN = dt.datetime(2026, 12, 11, 14, 30)
CAPS = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.POWER_W}),
)


def c2(short):
    return UUID(pm5.uuid(short))


def metrics(t, strokes, distance, state=SessionState.ROWING):
    return Metrics(
        time=t,
        state=state,
        capabilities=CAPS,
        distance_m=distance,
        strokes=strokes,
        elapsed_s=t,
        stroke_rate_spm=24.0,
        power_w=150.0,
    )


async def central(link, name, address, target):
    controller = Controller(name, link=link)
    device = Device.with_hci(name, hci.Address(address), controller, controller)
    await device.power_on()
    connection = await device.connect(hci.Address(target), timeout=5)
    peer = Peer(connection)
    await peer.discover_services()
    return peer


async def char(peer, service_uuid, char_uuid):
    (service,) = peer.get_services_by_uuid(service_uuid)
    await service.discover_characteristics()
    (c,) = service.get_characteristics_by_uuid(char_uuid)
    return c


async def device_name(peer):
    c = await char(peer, UUID.from_16_bits(0x1800), UUID.from_16_bits(0x2A00))
    return bytes(await c.read_value()).decode()


async def with_sets():
    link = SetsLink()
    c = Controller("oarlink", link=link)
    rower = FtmsPersona(interval_s=0.05)
    pm = Pm5Persona(wall_clock=lambda: WHEN, min_strokes=1)
    pm.rate_s = 0.1
    out = BleOutput([rower, pm], hci_source=c, hci_sink=c)
    await out.start()
    assert [p.label for p in out.personas] == ["FTMS rower", "PM5"]

    fitness = await central(link, "fitness-app", "F0:00:00:00:00:02", rower.address)
    erg = await central(link, "erg-app", "F0:00:00:00:00:03", pm.address)
    names = await device_name(fitness), await device_name(erg)
    seen = {s.uuid for s in fitness.services}, {s.uuid for s in erg.services}

    status, multiplexed, answers = [], [], []
    rowing = c2(pm5.Char.ROWING_SERVICE)
    await (await char(erg, rowing, c2(0x0031))).subscribe(lambda v: status.append(bytes(v)))
    await (await char(erg, rowing, c2(0x0080))).subscribe(lambda v: multiplexed.append(bytes(v)))
    control = c2(pm5.Char.CONTROL_SERVICE)
    await (await char(erg, control, c2(0x0022))).subscribe(lambda v: answers.append(bytes(v)))
    rate = await char(erg, rowing, c2(0x0034))
    await rate.write_value(bytes([2]), with_response=True)
    rate_s = pm.rate_s
    pm.rate_s = 0.1

    out.update(metrics(10.0, 0, 0.0, SessionState.WAITING))
    for i in range(1, 6):
        out.update(metrics(10.0 + i, i, 10.0 * i))
    await asyncio.sleep(0.4)
    request = bytes([0x7E, 0x01, 0x85])  # GETPMCFG { GET_DATETIME }
    frame = bytes([0xF1, *request, request[0] ^ request[1] ^ request[2], 0xF2])
    receive = await char(erg, control, c2(0x0021))
    await receive.write_value(frame[:3], with_response=False)
    await receive.write_value(frame[3:], with_response=False)
    await asyncio.sleep(0.3)
    await out.stop()
    return names, seen, status, multiplexed, answers, rate_s


def test_pm5_beside_the_ftms_rower():
    names, seen, status, multiplexed, answers, rate_s = asyncio.run(with_sets())
    assert names == ("Oarlink", "PM5 431099999")
    fitness_sees, erg_sees = seen
    assert UUID.from_16_bits(ftms.SERVICE_UUID_16) in fitness_sees
    assert not any(str(u).upper().startswith("CE06") for u in fitness_sees)
    assert {c2(0x0010), c2(0x0020), c2(0x0030), UUID.from_16_bits(0x180A)} <= erg_sees
    assert UUID.from_16_bits(ftms.SERVICE_UUID_16) not in erg_sees

    assert rate_s == 0.25
    assert status and all(len(s) == 19 for s in status)
    last = status[-1]
    assert int.from_bytes(last[3:6], "little") == 500  # 50 m since the first stroke, 0.1 m
    # 0x0031 went to its own characteristic; the others came multiplexed
    ids = {m[0] for m in multiplexed}
    assert 0x31 not in ids and {0x32, 0x33, 0x3E} <= ids
    assert all(len(m) <= 20 for m in multiplexed)
    assert answers and answers[0][0] == 0xF1 and answers[-1][-1] == 0xF2
    assert bytes([0x7E, 9, 0x85, 7, 2, 30, 1, 12, 11, 0x07, 0xEA]) in b"".join(answers)


async def without_sets():
    link = LocalLink()
    c = Controller("oarlink", link=link)
    heart_rates = []
    pm = Pm5Persona(wall_clock=lambda: WHEN, on_heart_rate=heart_rates.append)
    out = BleOutput([pm, FtmsPersona()], hci_source=c, hci_sink=c, use_sets=False)
    await out.start()
    erg = await central(link, "erg-app", "F0:00:00:00:00:03", pm.address)
    result = [p.label for p in out.personas], await device_name(erg), {s.uuid for s in erg.services}
    belt = await char(erg, c2(0x0040), c2(0x0041))
    await belt.write_value(bytes([0, 0, 0, 0, 0, 142, 0, 0x06]) + bytes(8), with_response=True)
    await belt.write_value(bytes([1, 0x10, 0x20, 7, 143]) + bytes(11), with_response=False)
    await asyncio.sleep(0.1)
    await out.stop()
    return (*result, heart_rates)


def test_one_radio_offers_one_persona():
    labels, name, sees, heart_rates = asyncio.run(without_sets())
    assert labels == ["PM5"]
    assert name == "PM5 431099999"
    assert c2(0x0030) in sees and UUID.from_16_bits(ftms.SERVICE_UUID_16) not in sees
    assert heart_rates == [142, 143]  # a Bluetooth strap, then an ANT+ one, via the app


def test_pm5_advertisement():
    adv, scan_rsp = Pm5Persona().advertisement()
    assert b"PM5 431099999 Row" in adv and len(adv) <= 31
    assert scan_rsp == bytes([17, 0x07]) + c2(0x0000).to_bytes(force_128=True)


async def exr_scenario():
    """What EXR did on 13 Dec: subscribe to the status and stroke data, send "terminate" three
    times (CSAFE 0x76 [0x13 01 02]), then row Just Row."""
    link = SetsLink()
    c = Controller("oarlink", link=link)
    pm = Pm5Persona(wall_clock=lambda: WHEN, min_strokes=1)
    pm.rate_s = 0.1
    out = BleOutput([pm], hci_source=c, hci_sink=c)
    await out.start()
    exr = await central(link, "exr", "F0:00:00:00:00:04", pm.address)
    rowing = c2(pm5.Char.ROWING_SERVICE)
    got: dict[int, list[bytes]] = {n: [] for n in (0x31, 0x32, 0x33, 0x35, 0x36)}
    for n, seen in got.items():
        await (await char(exr, rowing, c2(n))).subscribe(lambda v, seen=seen: seen.append(bytes(v)))
    receive = await char(exr, c2(pm5.Char.CONTROL_SERVICE), c2(0x0021))
    for _ in range(3):
        await receive.write_value(bytes.fromhex("f176041302010260f2"), with_response=False)
    await asyncio.sleep(0.3)  # on 13 Dec the terminates came 14 s before the first stroke
    caps = Capabilities(
        counters=frozenset({Counter.DISTANCE_M, Counter.STROKES}),
        live=frozenset({Live.STROKE_RATE_SPM, Live.POWER_W, Live.PACE_S_PER_500M}),
    )
    out.update(Metrics(time=10.0, state=SessionState.WAITING, capabilities=caps))
    for i in range(1, 9):
        out.update(
            Metrics(
                time=10.0 + 2.5 * i,
                state=SessionState.ROWING,
                capabilities=caps,
                distance_m=10.0 * i,
                strokes=i,
                elapsed_s=2.5 * i,
                stroke_rate_spm=24.0,
                power_w=150.0,
                pace_s_per_500m=125.0,
            )
        )
        await asyncio.sleep(0.15)
    await asyncio.sleep(0.3)
    await out.stop()
    return got


def test_exr_gets_time_rate_and_pace_after_terminate():
    got = asyncio.run(exr_scenario())
    general, additional = got[0x31][-1], got[0x32][-1]
    elapsed = int.from_bytes(general[0:3], "little") / 100
    distance = int.from_bytes(general[3:6], "little") / 10
    speed = int.from_bytes(additional[3:5], "little") / 1000
    spm = additional[5]
    pace = int.from_bytes(additional[7:9], "little") / 100
    assert distance == pytest.approx(80.0)  # from just before the first stroke
    assert elapsed == pytest.approx(20.0)
    assert spm == 24 and pace == pytest.approx(125.0) and speed == pytest.approx(4.0)
    assert got[0x35] and got[0x36]  # stroke data too

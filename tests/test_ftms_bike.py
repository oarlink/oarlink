"""The rowing as an FTMS indoor bike (protocols/ftms.py encode_indoor_bike_data, outputs/ftms_ble.py
FtmsBikePersona), for bike apps and bike activities."""

import asyncio
import struct

import pytest

from oarlink.metrics import Capabilities, Counter, Live, Metrics, SessionState
from oarlink.protocols import advertising, ftms


def metrics(**kw):
    caps = Capabilities(
        counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
        live=frozenset({Live.POWER_W, Live.PACE_S_PER_500M, Live.STROKE_RATE_SPM}),
    )
    return Metrics(time=kw.pop("t", 1.0), state=SessionState.ROWING, capabilities=caps, **kw)


def test_indoor_bike_data():
    m = metrics(
        distance_m=1234.4,
        elapsed_s=300,
        energy_kcal=50,
        stroke_rate_spm=23.5,
        pace_s_per_500m=120,
        power_w=180,
        heart_rate_bpm=140,
    )
    data = ftms.encode_indoor_bike_data(m)
    assert len(data) <= 20
    assert ftms.parse_indoor_bike_data(data) == {
        "speed": 1500,  # 500 m in 2:00 = 15 km/h
        "cadence": 47,  # 23.5 spm, in half rpm
        "total_distance": 1234,
        "power": 180,
        "total_energy": 50,
        "heart_rate": 140,
        "elapsed_time": 300,
    }
    flags = struct.unpack_from("<H", data)[0]
    assert not flags & 1  # speed present


def test_at_rest_and_without_power():
    m = metrics(distance_m=0, elapsed_s=0)
    out = ftms.parse_indoor_bike_data(ftms.encode_indoor_bike_data(m))
    assert out["speed"] == 0 and out["cadence"] == 0 and "power" not in out and "heart_rate" not in out


def test_bike_advertisement_and_features():
    adv, scan_rsp = advertising.fitness_bike("Oarlink Bike")
    assert bytes([6, 0x16, 0x26, 0x18, 0x01, 0x20, 0x00]) in adv  # FTMS service data: available, indoor bike
    assert b"Oarlink Bike" in adv + scan_rsp and len(adv) <= 31
    caps = metrics().capabilities
    bike = struct.unpack("<II", ftms.encode_features(caps, heart_rate=True, bike=True))[0]
    rower = struct.unpack("<II", ftms.encode_features(caps, heart_rate=True))[0]
    assert rower & (1 << 5) and not bike & (1 << 5)  # pace: the rower only
    assert bike & (1 << 14) and bike & (1 << 1)  # power and cadence


bumble = pytest.importorskip("bumble")


async def bike_app():
    from bumble import hci
    from bumble.controller import Controller
    from bumble.core import UUID
    from bumble.device import Device, Peer
    from links import SetsLink

    from oarlink.outputs.ble import BleOutput
    from oarlink.outputs.ftms_ble import FtmsBikePersona, FtmsPersona

    link = SetsLink()
    c = Controller("oarlink", link=link)
    commands = []
    bike = FtmsBikePersona(interval_s=0.05, on_command=commands.append)
    out = BleOutput([FtmsPersona(), bike], hci_source=c, hci_sink=c)
    await out.start()

    controller = Controller("zwift", link=link)
    device = Device.with_hci("zwift", hci.Address("F0:00:00:00:00:05"), controller, controller)
    await device.power_on()
    peer = Peer(await device.connect(hci.Address(bike.address), timeout=5))
    await peer.discover_services()
    (service,) = peer.get_services_by_uuid(UUID.from_16_bits(ftms.SERVICE_UUID_16))
    await service.discover_characteristics()
    (data,) = service.get_characteristics_by_uuid(UUID.from_16_bits(ftms.INDOOR_BIKE_DATA_UUID_16))
    rower = service.get_characteristics_by_uuid(UUID.from_16_bits(ftms.ROWER_DATA_UUID_16))
    (gap,) = peer.get_services_by_uuid(UUID.from_16_bits(0x1800))
    await gap.discover_characteristics()
    (name,) = gap.get_characteristics_by_uuid(UUID.from_16_bits(0x2A00))
    received = []
    await data.subscribe(lambda v: received.append(bytes(v)))
    out.update(metrics(distance_m=100, elapsed_s=30, stroke_rate_spm=24, pace_s_per_500m=125, power_w=160))
    await asyncio.sleep(0.2)
    result = ([p.label for p in out.personas], rower, bytes(await name.read_value()).decode(), received)
    await out.stop()
    return result


def test_a_bike_app_connects_to_the_bike():
    labels, rower, name, received = asyncio.run(bike_app())
    assert labels == ["FTMS rower", "FTMS bike"]
    assert rower == [] and name == "Oarlink Bike"
    last = ftms.parse_indoor_bike_data(received[-1])
    assert (
        last["power"] == 160
        and last["cadence"] == 48
        and last["speed"] == 1440
        and last["total_distance"] == 100
    )


# ---------------------------------------------------------------------- the bike: one device


async def one_bike():
    from bumble import hci
    from bumble.controller import Controller
    from bumble.core import UUID
    from bumble.device import Device, Peer
    from links import SetsLink

    from oarlink.outputs.bike_ble import BikePersona
    from oarlink.outputs.ble import BleOutput
    from oarlink.outputs.cycling_ble import CyclingPersona
    from oarlink.outputs.ftms_ble import FtmsBikePersona, FtmsPersona
    from oarlink.protocols import cycling

    link = SetsLink()
    c = Controller("oarlink", link=link)
    bike = BikePersona(
        ftms_bike=FtmsBikePersona(interval_s=0.05),
        cps=CyclingPersona(True, interval_s=0.05),
        csc=CyclingPersona(False, interval_s=0.05),
    )
    out = BleOutput([FtmsPersona(), bike], hci_source=c, hci_sink=c)
    await out.start()

    controller = Controller("watch", link=link)
    device = Device.with_hci("watch", hci.Address("F0:00:00:00:00:06"), controller, controller)
    await device.power_on()
    peer = Peer(await device.connect(hci.Address(bike.address), timeout=5))
    await peer.discover_services()
    seen = [s.uuid for s in peer.services]
    (gap,) = peer.get_services_by_uuid(UUID.from_16_bits(0x1800))
    await gap.discover_characteristics()
    (name,) = gap.get_characteristics_by_uuid(UUID.from_16_bits(0x2A00))
    (cps,) = peer.get_services_by_uuid(UUID.from_16_bits(cycling.CPS_SERVICE))
    await cps.discover_characteristics()
    (power,) = cps.get_characteristics_by_uuid(UUID.from_16_bits(cycling.CPS_MEASUREMENT))
    (fm,) = peer.get_services_by_uuid(UUID.from_16_bits(ftms.SERVICE_UUID_16))
    await fm.discover_characteristics()
    (data,) = fm.get_characteristics_by_uuid(UUID.from_16_bits(ftms.INDOOR_BIKE_DATA_UUID_16))
    rower = fm.get_characteristics_by_uuid(UUID.from_16_bits(ftms.ROWER_DATA_UUID_16))
    powers: list[bytes] = []
    bikes: list[bytes] = []
    await power.subscribe(lambda v: powers.append(bytes(v)))
    await data.subscribe(lambda v: bikes.append(bytes(v)))
    out.update(metrics(distance_m=100, elapsed_s=30, stroke_rate_spm=24, pace_s_per_500m=125, power_w=160))
    await asyncio.sleep(0.25)
    result = (
        [p.label for p in out.personas],
        seen,
        bytes(await name.read_value()).decode(),
        rower,
        powers,
        bikes,
        out.status()["devices"][1]["apps"],
    )
    await out.stop()
    return result


def test_the_bike_is_one_device_with_ftms_cps_and_csc():
    from bumble.core import UUID

    from oarlink.protocols import cycling

    labels, seen, name, rower, powers, bikes, apps = asyncio.run(one_bike())
    assert labels == ["FTMS rower", "Bike (FTMS, CPS, CSC)"]
    for service in (ftms.SERVICE_UUID_16, cycling.CPS_SERVICE, cycling.CSC_SERVICE, 0x180A):
        assert UUID.from_16_bits(service) in seen
    assert seen.count(UUID.from_16_bits(0x1800)) == 1  # one name: the bike's
    assert name == "Oarlink Bike" and rower == []
    assert powers and struct.unpack("<Hh", powers[-1][:4]) == (0x30, 160)
    assert bikes and ftms.parse_indoor_bike_data(bikes[-1])["power"] == 160
    assert apps == 1  # the parts' connections are the bike's


def test_the_bike_advertises_what_it_offers():
    from oarlink.outputs.bike_ble import BikePersona
    from oarlink.outputs.cycling_ble import CyclingPersona
    from oarlink.outputs.ftms_ble import FtmsBikePersona

    bike = BikePersona(
        "Garage", ftms_bike=FtmsBikePersona(), cps=CyclingPersona(True), csc=CyclingPersona(False)
    )
    adv, scan_rsp = bike.advertisement()
    assert bytes([7, 0x03, 0x26, 0x18, 0x18, 0x18, 0x16, 0x18]) in adv  # FTMS, CPS, CSC
    assert bytes([6, 0x16, 0x26, 0x18, 0x01, 0x20, 0x00]) in adv  # an indoor bike
    assert b"Garage Bike" in scan_rsp and len(adv) <= 31
    watch_only = BikePersona(cps=CyclingPersona(True))
    adv, scan_rsp = watch_only.advertisement()
    assert bytes([3, 0x03, 0x18, 0x18]) in adv and bytes([3, 0x19, 0x84, 0x04]) in adv
    assert watch_only.label == "Bike (CPS)" and watch_only.address == watch_only.parts[0].address
    with pytest.raises(ValueError):
        BikePersona()


async def watch_pairs_with_the_bike():
    from bumble import hci
    from bumble.controller import Controller
    from bumble.device import Device
    from links import SetsLink

    from oarlink.outputs.bike_ble import BikePersona
    from oarlink.outputs.ble import BleOutput
    from oarlink.outputs.cycling_ble import CyclingPersona
    from oarlink.outputs.ftms_ble import FtmsPersona

    link = SetsLink()
    c = Controller("oarlink", link=link, public_address="A8:29:DC:00:00:01")
    bike = BikePersona(cps=CyclingPersona(True, interval_s=0.05))
    out = BleOutput([FtmsPersona(), bike], hci_source=c, hci_sink=c)
    await out.start()
    controller = Controller("watch", link=link)
    watch = Device.with_hci("watch", hci.Address("F0:00:00:00:00:07"), controller, controller)
    await watch.power_on()
    connection = await watch.connect(hci.Address(bike.address), timeout=5)
    keys = []
    connection.on("pairing", keys.append)
    await asyncio.wait_for(connection.pair(), 5)
    await asyncio.sleep(0.1)
    await out.stop()
    return keys


def test_a_watch_pairs_with_the_bike_by_its_own_address():
    """16 Dec 2026: a Fenix paired with Oarlink Bike and never found it again; Bumble had handed it
    the dongle's public address as the bike's identity."""
    (keys,) = asyncio.run(watch_pairs_with_the_bike())
    assert keys.ltk is not None or keys.ltk_peripheral is not None
    assert keys.irk is None  # no identity: the bike is known by the address it advertises with

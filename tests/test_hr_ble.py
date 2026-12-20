"""Oarlink HR: the heart rate as a sensor of its own, on Bumble's in-process virtual radio link.
20 Dec 2026: CityRow Go listed "Oarlink" only as a rower, so it had no heart rate."""

import asyncio
import dataclasses

import pytest

pytest.importorskip("bumble")

from bumble import hci
from bumble.controller import Controller
from bumble.core import UUID
from bumble.device import Device, Peer
from bumble.link import LocalLink

from oarlink.metrics import Capabilities, Metrics, SessionState
from oarlink.outputs.ble import BleOutput
from oarlink.outputs.hr_ble import HeartRatePersona
from oarlink.protocols import advertising, heartrate


def metrics(bpm):
    m = Metrics(time=0.0, state=SessionState.ROWING, capabilities=Capabilities(), distance_m=0, strokes=0)
    return dataclasses.replace(m, heart_rate_bpm=bpm)


async def scenario():
    link = LocalLink()
    sensor = HeartRatePersona(interval_s=0.05)
    out = BleOutput([sensor], hci_source=(c1 := Controller("oarlink", link=link)), hci_sink=c1)
    await out.start()
    out.update(metrics(147))
    c2 = Controller("app", link=link)
    app = Device.with_hci("app", hci.Address("F0:F1:F2:F3:F4:F5"), c2, c2)
    await app.power_on()
    connection = await app.connect(hci.Address(sensor.address), timeout=5)
    peer = Peer(connection)
    await peer.discover_services()
    (service,) = peer.get_services_by_uuid(UUID.from_16_bits(heartrate.SERVICE_UUID_16))
    await service.discover_characteristics()
    (measurement,) = service.get_characteristics_by_uuid(UUID.from_16_bits(heartrate.MEASUREMENT_UUID_16))
    beats = []
    await measurement.subscribe(lambda v: beats.append(heartrate.parse(bytes(v)).bpm))
    await asyncio.sleep(0.2)
    await out.stop()
    return beats


def test_oarlink_hr_sends_the_heart_rate():
    assert asyncio.run(scenario())[:1] == [147]


def test_oarlink_hr_advertises_only_the_heart_rate_service():
    sensor = HeartRatePersona("Oarlink")
    adv, scan = sensor.advertisement()
    assert sensor.name == "Oarlink HR"
    assert bytes.fromhex("03030d18") in adv  # the complete list of 16-bit services: 0x180D only
    assert len(adv) <= advertising.MAX_AD_LEN and b"Oarlink HR" in scan

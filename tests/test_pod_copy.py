"""The copy of the Quiske seat pod for the Quiske app: the copy on the dongle (Bumble's virtual
radio link), and the pod's side in seat_pod.PodSeatSensor (writes passed on in order, the app's
accelerometer settings read along, the pod kept while the app drives it)."""

import asyncio
import json
import struct

import pytest

from oarlink import seat_pod
from oarlink.pulley import (
    CharSpec,
    PulleyBridge,
    PulleySnapshot,
    ServiceSpec,
    snapshot_from_json,
    snapshot_to_json,
)
from oarlink.seat_pod import LSB_PER_G, PodSeatSensor, app_config, parse_all

COMMAND_H, NOTIFY_H, BATTERY_H = 0x1C, 0x1E, 0x2A
SNAPSHOT = PulleySnapshot(
    address="D8:E2:E9:00:00:01",
    name="Quiske  ",
    manufacturer_data={0x067E: b"\x01\x02"},
    services=(
        ServiceSpec(
            seat_pod.SERVICE,
            (
                CharSpec(seat_pod.COMMAND, COMMAND_H, frozenset({"write", "write-without-response"})),
                CharSpec(seat_pod.NOTIFY, NOTIFY_H, frozenset({"notify"})),
            ),
        ),
        ServiceSpec(
            "0000180f-0000-1000-8000-00805f9b34fb",
            (CharSpec("00002a19-0000-1000-8000-00805f9b34fb", BATTERY_H, frozenset({"read"}), b"\x55"),),
        ),
    ),
)


def _sample(x, y=0, z=0):
    return struct.pack("<hhh", x, y, z)


def test_the_layout_is_kept_as_json():
    data = json.loads(json.dumps(snapshot_to_json(SNAPSHOT)))
    assert snapshot_from_json(data) == SNAPSHOT


def test_the_apps_accelerometer_settings_and_packed_samples():
    assert app_config(bytes([0x03, 0x03, 0x28, 0x05])) == (8192.0, 1)  # Oarlink's own: 100 Hz, 4 g
    assert app_config(bytes([0x03, 0x03, 0x29, 0x08])) == (4096.0, 2)  # 200 Hz, 8 g: every 2nd
    assert app_config(bytes([0x03, 0x03, 0x2A, 0x03])) == (16384.0, 4)  # 400 Hz, 2 g
    assert app_config(bytes([0x03, 0x03, 0x27, 0x05])) == (8192.0, 0)  # 50 Hz: unusable
    assert app_config(bytes([0x03, 0x04, 0x01])) is None  # not the data config
    assert parse_all(bytes([0x03, 0x04]) + _sample(8192)) == [1.0]
    packed = bytes([0x03, 0x1C]) + _sample(4096) + _sample(-4096) + _sample(0)
    assert parse_all(packed) == [0.5, -0.5, 0.0]
    assert parse_all(packed, 4096.0) == [1.0, -1.0, 0.0]
    assert parse_all(bytes([0x13, 0x05]) + _sample(1)) == []  # the gyroscope: not read


class _Client:
    def __init__(self):
        self.is_connected = True
        self.written = []

    async def write_gatt_char(self, handle, data, response=True):
        self.written.append((handle, bytes(data), response))


class _Link:
    def __init__(self, client):
        self.client = client
        self.address = SNAPSHOT.address

    @property
    def connected(self):
        return self.client is not None and self.client.is_connected


def _pod_with_copy(tmp_path):
    bridge = PulleyBridge()
    attached = [False]
    bridge.app_attached = lambda: attached[0]
    sensor = PodSeatSensor("hci0", hub=object())
    sensor.use_copy(bridge, tmp_path / "seat-pod-gatt.json")
    runs = []

    async def run():
        runs.append("connected")
        try:
            await asyncio.Event().wait()
        finally:
            runs.append("rested")

    sensor._run = run
    return sensor, bridge, attached, runs


def test_the_apps_writes_wait_for_the_pod_and_go_out_in_order(tmp_path):
    async def main():
        sensor, bridge, attached, runs = _pod_with_copy(tmp_path)
        sensor.start()
        bridge.pulley_described(SNAPSHOT)
        bridge.on_app_connected()  # the app connects to the copy: the pod is connected at once
        await asyncio.sleep(0)
        assert runs == ["connected"]
        attached[0] = True
        bridge.from_app(COMMAND_H, bytes([0x03, 0x03, 0x29, 0x08]))  # before the pod is there
        bridge.from_app(COMMAND_H, bytes([0x03, 0x04, 0x01]))
        await asyncio.sleep(0.1)
        client = _Client()
        sensor._link = _Link(client)  # connected, but not subscribed yet: still waiting
        await asyncio.sleep(0.1)
        assert client.written == []
        sensor._ready = True  # now it is
        await asyncio.sleep(0.15)
        assert client.written == [
            (COMMAND_H, bytes([0x03, 0x03, 0x29, 0x08]), False),
            (COMMAND_H, bytes([0x03, 0x04, 0x01]), False),
        ]
        assert (sensor.lsb_per_g, sensor.keep_every) == (4096.0, 2)
        sensor.stop()
        await asyncio.sleep(0)

    asyncio.run(main())


def test_oarlink_reads_along_at_the_apps_rate(tmp_path):
    sensor, _bridge, attached, _runs = _pod_with_copy(tmp_path)
    attached[0] = True
    sensor._forward_write(COMMAND_H, bytes([0x03, 0x03, 0x29, 0x08]))  # 200 Hz, 8 g
    fed = []
    sensor.track.feed = lambda t, x: fed.append(x)
    for k in range(4):
        sensor.on_data(bytes([0x03, 0x04]) + _sample(4096 * (k + 1)), now=k * 0.005)
    assert fed == [2.0, 4.0]  # every 2nd sample, in g at 8 g's scale
    assert sensor.app_samples == 4
    sensor._forward_write(COMMAND_H, bytes([0x03, 0x03, 0x27, 0x05]))  # 50 Hz
    sensor.on_data(bytes([0x03, 0x04]) + _sample(8192), now=1.0)
    assert fed == [2.0, 4.0]


def test_the_pod_stays_while_the_app_drives_it_and_rests_when_it_lets_go(tmp_path):
    async def main():
        sensor, bridge, attached, runs = _pod_with_copy(tmp_path)
        clock = [0.0]
        sensor.clock = lambda: clock[0]
        sensor.idle_s = 0.05
        sensor.start()
        attached[0] = True
        bridge.on_attach(True)
        await asyncio.sleep(0)
        clock[0] = 10.0  # long past idle_s, but the app drives the pod
        await asyncio.sleep(0.05)
        assert runs == ["connected"]
        sensor._forward_write(COMMAND_H, bytes([0x03, 0x03, 0x29, 0x08]))
        attached[0] = False
        bridge.on_attach(False)
        await asyncio.sleep(0)
        assert runs == ["connected", "rested"]
        assert (sensor.lsb_per_g, sensor.keep_every) == (LSB_PER_G, 1)  # Oarlink's own again
        assert sensor._writes.empty()
        sensor.stop()
        await asyncio.sleep(0)

    asyncio.run(main())


def test_the_layout_from_the_file_offers_the_copy_before_the_pod_is_connected(tmp_path):
    async def main():
        (tmp_path / "seat-pod-gatt.json").write_text(json.dumps(snapshot_to_json(SNAPSHOT)))
        sensor, bridge, _attached, runs = _pod_with_copy(tmp_path)
        seen = []
        bridge.on_snapshot(seen.append)
        sensor.start()
        assert seen == [SNAPSHOT] and runs == []
        sensor.stop()
        await asyncio.sleep(0)

    asyncio.run(main())


bumble = pytest.importorskip("bumble")


async def _copy_scenario():
    from bumble import hci
    from bumble.controller import Controller
    from bumble.core import UUID
    from bumble.device import Device, Peer
    from links import SetsLink

    from oarlink.outputs import pod_copy
    from oarlink.outputs.ble import BleOutput
    from oarlink.outputs.ftms_ble import FtmsPersona

    link = SetsLink()
    bridge = PulleyBridge()
    to_pod, events = [], []
    bridge.to_pulley = lambda handle, data: to_pod.append((handle, data))
    bridge.on_app_connected = lambda: events.append("connected")
    bridge.on_attach = lambda on: events.append(f"attached {on}")
    c = Controller("oarlink", link=link)
    rower = FtmsPersona(interval_s=0.05)
    out = BleOutput([rower], hci_source=c, hci_sink=c)
    pod_copy.offer(out, bridge)
    await out.start()
    bridge.pulley_described(SNAPSHOT)
    await asyncio.sleep(0.5)
    labels = [p.label for p in out.personas]

    controller = Controller("phone", link=link)
    phone = Device.with_hci("phone", hci.Address("F0:00:00:00:00:03"), controller, controller)
    await phone.power_on()
    connection = await phone.connect(hci.Address(pod_copy.DEFAULT_ADDRESS), timeout=5)
    app = Peer(connection)
    await app.discover_services()
    (service,) = app.get_services_by_uuid(UUID(seat_pod.SERVICE))
    await service.discover_characteristics()
    (notify,) = service.get_characteristics_by_uuid(UUID(seat_pod.NOTIFY))
    (command,) = service.get_characteristics_by_uuid(UUID(seat_pod.COMMAND))
    received = []
    await notify.subscribe(lambda v: received.append(bytes(v)))
    await command.write_value(bytes([0x03, 0x04, 0x01]), with_response=False)
    await asyncio.sleep(0.1)
    bridge.from_pulley(NOTIFY_H, bytes([0x03, 0x04]) + _sample(100))
    await asyncio.sleep(0.3)
    (gap,) = app.get_services_by_uuid(UUID.from_16_bits(0x1800))
    await gap.discover_characteristics()
    (name,) = gap.get_characteristics_by_uuid(UUID.from_16_bits(0x2A00))
    shown = bytes(await name.read_value())
    sees_ftms = UUID.from_16_bits(0x1826) in {s.uuid for s in app.services}
    await out.stop()
    return labels, received, to_pod, events, shown, sees_ftms


def test_the_quiske_app_uses_the_copy():
    labels, received, to_pod, events, shown, sees_ftms = asyncio.run(_copy_scenario())
    assert labels == ["FTMS rower", "copy of the seat pod"]  # after the rowing apps' devices
    assert to_pod == [(COMMAND_H, bytes([0x03, 0x04, 0x01]))]
    assert received == [bytes([0x03, 0x04]) + _sample(100)]
    assert events[0] == "connected" and "attached True" in events
    assert shown == b"Quiske Oarlink"  # in the app's list beside the pod itself
    assert not sees_ftms


def test_the_copys_advertisement():
    from oarlink.outputs.pod_copy import advertisement

    adv, scan_rsp = advertisement("Quiske Oarlink", {0x067E: b"\x01\x02"})
    service = bytes.fromhex(seat_pod.SERVICE.replace("-", ""))[::-1]
    assert bytes([17, 0x07]) + service in adv
    assert len(adv) <= 31 and b"Quiske O" in adv  # as much of the name as fits
    assert b"Quiske Oarlink" in scan_rsp and b"\xff\x7e\x06\x01\x02" in scan_rsp

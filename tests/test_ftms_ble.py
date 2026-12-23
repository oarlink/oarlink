"""The FTMS output against an app, both on Bumble's in-process virtual radio link."""

import asyncio

import pytest

pytest.importorskip("bumble")

from bumble import hci
from bumble.controller import Controller
from bumble.core import UUID
from bumble.device import Device, Peer
from bumble.link import LocalLink

from oarlink.metrics import Capabilities, Counter, Live, Metrics, SessionState
from oarlink.outputs.ble import BleOutput
from oarlink.outputs.ftms_ble import AppOrder, FtmsBikePersona, FtmsPersona
from oarlink.protocols import ftms
from oarlink.protocols.ftms import Command

CAPS = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.POWER_W}),
)
APP_ADDRESS = "F0:F1:F2:F3:F4:F5"


def metrics(distance, strokes, state=SessionState.ROWING):
    return Metrics(
        time=0.0,
        state=state,
        capabilities=CAPS,
        distance_m=distance,
        strokes=strokes,
        stroke_rate_spm=24.0,
        power_w=150.0,
    )


async def scenario():
    link = LocalLink()
    commands = []
    rower = FtmsPersona(on_command=commands.append, capabilities=lambda: CAPS, interval_s=0.05)
    out = BleOutput([rower], hci_source=(c1 := Controller("oarlink", link=link)), hci_sink=c1)
    await out.start()
    out.update(metrics(100, 10))

    c2 = Controller("app", link=link)
    app = Device.with_hci("app", hci.Address(APP_ADDRESS), c2, c2)
    await app.power_on()
    connection = await app.connect(hci.Address(rower.address), timeout=5)
    peer = Peer(connection)
    await peer.discover_services()
    (service,) = peer.get_services_by_uuid(UUID.from_16_bits(ftms.SERVICE_UUID_16))
    await service.discover_characteristics()

    def char(n):
        (c,) = service.get_characteristics_by_uuid(UUID.from_16_bits(n))
        return c

    feature = await char(ftms.FEATURE_UUID_16).read_value()
    rower_data, statuses, responses = [], [], []
    await char(ftms.ROWER_DATA_UUID_16).subscribe(lambda v: rower_data.append(bytes(v)))
    await char(ftms.MACHINE_STATUS_UUID_16).subscribe(lambda v: statuses.append(bytes(v)))
    await char(ftms.CONTROL_POINT_UUID_16).subscribe(
        lambda v: responses.append(bytes(v)), prefer_notify=False
    )
    await asyncio.sleep(0.2)

    await char(ftms.CONTROL_POINT_UUID_16).write_value(b"\x00", with_response=True)
    await char(ftms.CONTROL_POINT_UUID_16).write_value(b"\x01", with_response=True)
    out.update(metrics(0, 0, SessionState.WAITING))  # what the app's session does after the reset
    await asyncio.sleep(0.2)
    await out.stop()
    return bytes(feature), rower_data, statuses, responses, commands


def test_app_reads_subscribes_and_resets():
    feature, rower_data, statuses, responses, commands = asyncio.run(scenario())
    bits = int.from_bytes(feature[:4], "little")
    assert bits & (1 << 14) and not bits & (1 << 5)  # power yes, pace no (not in CAPS)
    first = ftms.parse_rower_data(rower_data[0])
    assert (first["total_distance"], first["stroke_count"], first["power"]) == (100, 10, 150)
    assert "pace" not in first
    assert commands == [Command.RESET]
    assert responses == [bytes([0x80, 0x00, 0x01]), bytes([0x80, 0x01, 0x01])]
    assert statuses == [ftms.machine_status_reset()]
    last = ftms.parse_rower_data(rower_data[-1])
    assert (last["total_distance"], last["stroke_count"]) == (0, 0)


def test_advertising_sets_stop_before_they_start():
    """An enabled set holds one of the dongle's places: stopping one set and starting another
    in the wrong order asks for a place too many (CONNECTION_LIMIT_EXCEEDED on the Pi)."""
    from oarlink.outputs.ble import BleOutput

    calls = []

    class FakeSet:
        def __init__(self, name, enabled):
            self.name, self.enabled = name, enabled

        async def start(self):
            calls.append(("start", self.name))
            self.enabled = True

        async def stop(self):
            calls.append(("stop", self.name))
            self.enabled = False

    class FakePersona:
        def __init__(self, label, priority, single):
            self.label, self.priority, self.single = label, priority, single

    copy, rower, pm5 = (
        FakePersona("copy", 0, True),
        FakePersona("rower", 1, False),
        FakePersona("pm5", 2, False),
    )
    out = object.__new__(BleOutput)
    out.personas = [copy, rower, pm5]
    out.max_connections = 2
    out._hidden_logged = []
    out._sets_of = {
        id(copy): FakeSet("copy", False),
        id(rower): FakeSet("rower", False),
        id(pm5): FakeSet("pm5", True),
    }
    connected = {id(copy): ["app"]}
    out.connections = lambda persona=None: (
        [c for v in connected.values() for c in v] if persona is None else connected.get(id(persona), [])
    )
    asyncio.run(out._update_sets())
    assert calls == [("stop", "pm5"), ("start", "rower")]


def budget(connected_to, max_connections=3, keep=None, only=("cps", "csc", "bike")):
    """Which sets advertise: personas CPS, CSC and bike, with the given personas connected."""
    from oarlink.outputs.ble import BleOutput

    class FakeSet:
        enabled = False

        async def start(self):
            self.enabled = True

        async def stop(self):
            self.enabled = False

    class FakePersona:
        single = False

        def __init__(self, label):
            self.label = label

    personas = [FakePersona(n) for n in only]
    out = object.__new__(BleOutput)
    out.personas, out.max_connections, out._hidden_logged = personas, max_connections, []
    out._sets_of = {id(p): FakeSet() for p in personas}
    connected = {p.label: [f"app{i}"] for i, p in enumerate(personas) if p.label in connected_to}
    out.connections = lambda persona=None: (
        [c for v in connected.values() for c in v] if persona is None else connected.get(persona.label, [])
    )
    asyncio.run(out._update_sets())
    if keep is not None:
        keep.append(out)
    return {p.label for p in personas if out._sets_of[id(p)].enabled}


def test_a_connected_persona_leaves_its_place_to_the_others():
    """13 Dec: the Garmin on CPS, and CPS took the last place, so Zwift never saw the bike."""
    assert budget(()) == {"cps", "csc", "bike"}
    assert budget(("cps",)) == {"csc", "bike"}
    assert budget(("cps", "csc")) == {"bike"}
    assert budget(("cps", "csc", "bike")) == set()
    assert budget(("cps",), max_connections=4) == {"cps", "csc", "bike"}  # room for a second app


def test_personas_without_a_place_are_logged_once(caplog):
    with caplog.at_level("WARNING"):
        assert budget((), max_connections=2) == {"cps", "csc"}
    assert "No place to advertise bike" in caplog.text


def test_a_device_without_a_place_shows_on_the_page():
    """20 Dec 2026: Oarlink HR had no place, and only the log said so."""
    kept = []
    budget((), max_connections=2, keep=kept)
    out = kept[0]
    for p in out.personas:
        p.name, p.address = p.label, "F2:C0:57:00:00:99"
    out.transport_spec, out.sets, out.device = "hci-socket:1", True, None
    status = out.status()
    assert [d["state"] for d in status["devices"]] == ["advertising", "advertising", "no place"]
    assert status["radio"] == "hci1" and status["places"] == 2


async def targets_scenario(caplog):
    link = LocalLink()
    rower = FtmsPersona(capabilities=lambda: CAPS, interval_s=0.05)
    out = BleOutput([rower], hci_source=(c1 := Controller("oarlink", link=link)), hci_sink=c1)
    await out.start()
    out.update(metrics(100, 10))
    c2 = Controller("app", link=link)
    app = Device.with_hci("app", hci.Address(APP_ADDRESS), c2, c2)
    await app.power_on()
    connection = await app.connect(hci.Address(rower.address), timeout=5)
    peer = Peer(connection)
    await peer.discover_services()
    (service,) = peer.get_services_by_uuid(UUID.from_16_bits(ftms.SERVICE_UUID_16))
    await service.discover_characteristics()

    def char(n):
        (c,) = service.get_characteristics_by_uuid(UUID.from_16_bits(n))
        return c

    statuses, responses = [], []
    await char(ftms.MACHINE_STATUS_UUID_16).subscribe(lambda v: statuses.append(bytes(v)))
    await char(ftms.CONTROL_POINT_UUID_16).subscribe(
        lambda v: responses.append(bytes(v)), prefer_notify=False
    )
    await asyncio.sleep(0.2)
    cp = char(ftms.CONTROL_POINT_UUID_16)
    for request in (
        b"\x00",
        b"\x0c\xd0\x07\x00",
        b"\x0d\x58\x02",
        b"\x14\x28\x00",
        b"\x05\x96\x00",
        b"\x04\x10",
    ):
        await cp.write_value(request, with_response=True)
    await asyncio.sleep(0.2)
    out.update(metrics(600, 60))
    texts = out.status()["devices"][0].get("targets")
    await out.stop()
    return statuses, responses, texts


def test_an_app_sets_session_targets(caplog):
    caplog.set_level("INFO")
    statuses, responses, texts = asyncio.run(targets_scenario(caplog))
    ok, unsupported = ftms.Result.SUCCESS, ftms.Result.NOT_SUPPORTED
    assert responses[1:] == [
        bytes([0x80, 0x0C, ok]),
        bytes([0x80, 0x0D, ok]),
        bytes([0x80, 0x14, ok]),
        bytes([0x80, 0x05, ok]),
        bytes([0x80, 0x04, unsupported]),  # resistance: Oarlink can't change the rower's load
    ]
    # each change reported as the spec's Fitness Machine Status (Table 4.26)
    assert statuses == [b"\x0d\xd0\x07\x00", b"\x0e\x58\x02", b"\x15\x28\x00", b"\x08\x96\x00"]
    assert texts == [
        "distance 2000 m: 1500 m to go",
        "time 10:00: 10:00 to go",
        "stroke rate 20/min",
        "power 150 W",
    ]
    assert "sets a target: distance 2000 m" in caplog.text
    assert "set target resistance; not supported" in caplog.text


async def heart_rate_scenario():
    import dataclasses

    from oarlink.protocols import heartrate

    link = LocalLink()
    rower = FtmsPersona(capabilities=lambda: CAPS, interval_s=0.05)
    out = BleOutput([rower], hci_source=(c1 := Controller("oarlink", link=link)), hci_sink=c1)
    await out.start()
    out.update(dataclasses.replace(metrics(100, 10), heart_rate_bpm=142))
    c2 = Controller("app", link=link)
    app = Device.with_hci("app", hci.Address(APP_ADDRESS), c2, c2)
    await app.power_on()
    connection = await app.connect(hci.Address(rower.address), timeout=5)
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


def test_the_rower_is_a_heart_rate_sensor_too():
    """19 Dec 2026: CityRow Go takes heart rate only from a sensor, so it had none."""
    from oarlink.protocols import advertising

    assert asyncio.run(heart_rate_scenario())[:1] == [142]
    adv, _ = FtmsPersona().advertisement()
    assert bytes.fromhex("0d18") in adv  # 0x180D among the services it advertises
    assert len(adv) <= advertising.MAX_AD_LEN


class App:
    """A connected app, as far as the control point is concerned."""

    def __init__(self, handle):
        self.handle, self.peer_address = handle, f"app {handle}"


class Radio:
    """Notes who gets which status message."""

    def __init__(self):
        self.device, self.sent = self, []

    def spawn(self, _what):
        pass

    def notify_subscribers(self, _char, value):
        self.sent.append(("all", value))

    def notify_subscriber(self, app, _char, value):
        self.sent.append((app.handle, value))

    def indicate_subscriber(self, app, _char, value):
        self.sent.append((f"answer {app.handle}", value))


def test_only_the_first_apps_reset_counts():
    """23 Dec 2026, David: a second app opened halfway must not end the row of the first."""
    order, commands, radio = AppOrder(), [], Radio()
    rower = FtmsPersona(on_command=commands.append, apps=order)
    bike = FtmsBikePersona(on_command=commands.append, apps=order)
    rower.host = bike.host = radio
    first, second, on_bike = App(1), App(2), App(1)  # the same handle, on the other dongle
    bike.connected(on_bike)  # reads the bike only, so far
    rower.connected(first)
    rower.connected(second)
    done, reset = bytes([0x80, 0x01, 0x01]), ftms.machine_status_reset()

    rower.targets["distance"] = (2000, None)
    rower._on_control_point(second, b"\x01")
    bike._on_control_point(on_bike, b"\x01")
    assert commands == [] and rower.targets  # the first app's row and target go on
    # the others get the answer they wait for, the first app hears nothing of it
    assert radio.sent == [("answer 2", done), (2, reset), ("answer 1", done), (1, reset)]

    radio.sent.clear()
    rower._on_control_point(first, b"\x01")
    assert commands == [Command.RESET] and not rower.targets and ("all", reset) in radio.sent

    rower.disconnected(first)  # now the second app is the first
    rower._on_control_point(second, b"\x01")
    assert commands == [Command.RESET] * 2


def test_a_second_app_finds_the_rower_while_the_dongle_has_a_place():
    assert budget(("cps",), only=("cps",)) == {"cps"}
    assert budget(("cps",), only=("cps", "csc")) == {"cps", "csc"}
    assert budget(("cps",)) == {"csc", "bike"}  # three devices: the places are for those without an app

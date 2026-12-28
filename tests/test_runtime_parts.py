"""What Oarlink puts together at a start (runtime.py), with radios and an ANT+ stick that are made up: which
rower, which device for the apps on which dongle, which sensors, and that all of it is let go again."""

import asyncio
import logging

import pytest
from test_ant import FakeNode
from test_runtime import (  # noqa: F401  (fixtures)
    SMARTROW,
    no_radios_and_no_internet,
    port,
    started,
    written,
)

from oarlink import __main__ as main_mod
from oarlink import antstick, radio, runtime, settings
from oarlink.sources import ble_backend, stale_links

BUILT_IN = radio.Adapter("hci0", 0, "B8:27:EB:00:00:01", False)
DONGLE = radio.Adapter("hci1", 1, "A8:29:DC:00:00:01", True, "2357:0604")
SECOND = radio.Adapter("hci2", 2, "A8:29:DC:00:00:02", True, "2357:0604")


class FakeBle:
    """An apps radio: which devices it was given, and whether it was started and stopped."""

    name = "BLE"

    def __init__(self, personas, transport=None, keys_file=None, on_lost=None):
        self.personas, self.transport, self.keys_file, self.on_lost = personas, transport, keys_file, on_lost
        self.kinds = [type(p).__name__ for p in personas]
        self.ready, self.sets, self.running = asyncio.Event(), True, None

    async def start(self):
        self.running = True

    def update(self, metrics):
        pass

    async def stop(self):
        self.running = False


class SilentScanner:
    def __init__(self, *_a, **_kw):
        pass

    async def start(self):
        pass

    async def stop(self):
        pass


@pytest.fixture
def made(monkeypatch):
    """The Runtime of this test, once there is one."""
    kept = []
    original = runtime.Runtime.__init__

    def init(self, *a, **kw):
        original(self, *a, **kw)
        kept.append(self)

    monkeypatch.setattr(runtime.Runtime, "__init__", init)
    return kept


@pytest.fixture
def radios(monkeypatch, made):
    """Radios to plug in; and which were taken from BlueZ and given back."""
    here, taken, back = [], [], []

    async def nothing_left_behind(_addresses):
        return 0

    monkeypatch.setattr(radio, "list_adapters", lambda: list(here))
    monkeypatch.setattr(radio, "release", lambda a: taken.append(a.name) or True)
    monkeypatch.setattr(radio, "give_back", lambda a: back.append(a.name))
    monkeypatch.setattr(runtime, "BleOutput", FakeBle)
    monkeypatch.setattr(ble_backend, "scanner_factory", lambda _radio: SilentScanner)
    monkeypatch.setattr(stale_links, "release", nothing_left_behind)
    here_taken_back = type("Radios", (), {"plug": here.extend, "taken": taken, "back": back})
    yield here_taken_back
    for a in here:
        ble_backend.unshare(a.name)


def start(path, web_port, look, *argv):
    async def scenario(health):
        await asyncio.sleep(0.2)
        assert (await health())[0] == 200
        await look()

    return asyncio.run(started(["--config", str(path), *argv], web_port, scenario))


# ---------------------------------------------------------------------- the radios


def test_the_apps_devices_are_spread_over_two_dongles_and_all_is_let_go(tmp_path, port, radios, made):  # noqa: F811
    radios.plug([BUILT_IN, DONGLE, SECOND])
    path = written(
        tmp_path, port,
        ("source", "kind", "smartrow"), ("outputs", "ftms", True), ("outputs", "pm5", True),
        ("outputs", "cps", True), ("outputs", "csc", True), ("outputs", "ftms_bike", True),
        ("outputs", "heart_rate_sensor", True), ("outputs", "smartrow_copy", True),
        ("heart_rate", "ble_strap", True), ("witmotion", "enabled", True), ("coach", "seat_sensor", "pod"),
    )  # fmt: skip
    kept = []

    async def look():
        r = made[0]
        first, second = (o for o in r.outputs if isinstance(o, FakeBle))
        kept.extend([first, second])
        assert (first.transport, second.transport) == ("hci-socket:1", "hci-socket:2")
        assert first.keys_file != second.keys_file and first.running and second.running
        assert sorted(first.kinds + second.kinds) == [
            "BikePersona", "FtmsPersona", "HeartRatePersona", "Pm5Persona",
        ]  # fmt: skip
        assert "FtmsPersona" in first.kinds  # the rowing apps on the first, where they were
        assert r.plan.central == BUILT_IN and r.bridge is not None and r.source.bridge is r.bridge
        assert r.ble_strap is not None and r.coach.pod is not None
        assert radios.taken == ["hci1", "hci2"] and radios.back == []
        assert r._all_problems() == []

    assert start(path, port, look) == 0
    assert radios.back == ["hci1", "hci2"]
    assert not any(o.running for o in kept)


def test_a_device_without_a_place_is_said_and_a_new_dongle_restarts(tmp_path, port, radios, made):  # noqa: F811
    radios.plug([BUILT_IN, DONGLE])
    names = ("ftms", "pm5", "cps", "heart_rate_sensor", "smartrow_copy")
    path = written(tmp_path, port, *(("outputs", n, True) for n in names))

    async def look():
        r = made[0]
        assert any("No place left on the Bluetooth dongles" in p for p in r.problems)
        radios.plug([SECOND])
        await asyncio.wait_for(r.watch_dongles([BUILT_IN, DONGLE], lambda: 999.0, every_s=0.01), 5)
        assert r.restart_requested

    assert start(path, port, look) == main_mod.RESTART_EXIT_CODE


def test_one_radio_does_both(tmp_path, port, radios, made):  # noqa: F811
    radios.plug([BUILT_IN])
    path = written(tmp_path, port, ("source", "kind", "smartrow"), ("outputs", "one_radio_profile", "pm5"),
                   ("outputs", "ftms", True), ("outputs", "pm5", True))  # fmt: skip

    async def look():
        (ble,) = (o for o in made[0].outputs if isinstance(o, FakeBle))
        assert made[0].plan.shared and ble_backend.shared("hci0")
        assert ble.kinds[0] == "Pm5Persona"  # the one it can offer is the one that was chosen

    assert start(path, port, look) == 0


# ---------------------------------------------------------------------- the rower

KINDS = {
    "smartrow": "SmartRowSource",
    "ftms": "FtmsSource",
    "commodule": "FtmsSource",
    "pm5": "Pm5Source",
    "pm_usb": "PmUsbSource",
    "s4": "S4Source",
    "flywheel": "FlywheelSource",
    "waterrower_a1": "WaterRowerA1Source",
    "fdf": "FdfSource",
    "kettler": "KettlerSource",
    "nordictrack": "NordicTrackSource",
    "auto": "AutoSource",
    **{kind: "BrandRowerSource" for kind in settings.BRAND_KINDS},
}
NO_RADIO_NEEDED = ("pm_usb", "s4", "flywheel", "waterrower_a1", "fdf", "kettler", "nordictrack", "auto")


def a_runtime(tmp_path, *argv, kind="auto"):
    s = settings.Settings()
    s.sessions.directory = str(tmp_path / "state" / "sessions")
    s.source.kind, s.source.rower_address = kind, "E1:2B:3C:4D:5E:6F"
    args = main_mod.parse_args(["--config", str(tmp_path / "settings.toml"), *argv])
    return runtime.Runtime(args, s)


def test_every_rower_of_the_settings_is_known():
    assert set(KINDS) == set(settings.SOURCE_KINDS) - {"replay"}


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_of_rower_gets_its_own_reader(tmp_path, kind):
    async def go():
        r = a_runtime(tmp_path, kind=kind)
        with_radio = radio.plan([BUILT_IN, DONGLE])
        source = r.build_source(with_radio, None, lambda: 0.0)
        assert type(source).__name__ == KINDS[kind]
        if kind in NO_RADIO_NEEDED:
            r.build_source(radio.plan([]), None, lambda: 0.0)
        else:
            with pytest.raises(RuntimeError, match="needs a second Bluetooth radio"):
                r.build_source(radio.plan([]), None, lambda: 0.0)

    asyncio.run(go())


@pytest.mark.parametrize(
    ("argv", "name"),
    [
        (["--replay", str(SMARTROW)], "smartrow"),
        (["--replay", "s4_row.log"], "s4"),
        (["--replay", "other.log"], "ftms"),
        (["--replay", "other.csv", "--replay-kind", "flywheel"], "flywheel"),
    ],
)
def test_a_recording_is_read_as_what_it_is(tmp_path, monkeypatch, argv, name):
    from oarlink.sources import replay

    asked = []
    monkeypatch.setattr(replay, "ReplaySource", lambda kind, *_a, **_kw: asked.append(kind))
    a_runtime(tmp_path, "--source", "replay", *argv).build_source(radio.plan([]), None, lambda: 0.0)
    assert asked == [name]


# ---------------------------------------------------------------------- ANT+


@pytest.fixture
def stick(monkeypatch):
    from openant.easy import node

    nodes = []
    monkeypatch.setattr(node, "Node", lambda: nodes.append(FakeNode()) or nodes[-1])
    return nodes


def test_ant_sends_the_rower_and_listens_to_the_sensors(tmp_path, port, stick, made):  # noqa: F811
    path = written(tmp_path, port, ("outputs", "ant", True), ("heart_rate", "ant_strap", True),
                   ("temperature", "ant", True))  # fmt: skip

    async def look():
        r = made[0]
        assert [type(o).__name__ for o in r.outputs].count("AntOutput") == 1
        assert len(r.stick.devices) >= 3 and not any("ANT" in p for p in r._all_problems())
        r.stick.error, r.stick.lost = RuntimeError("gone"), True
        assert any("ANT+ stick was removed" in p for p in r._all_problems())
        r.stick.lost = False
        assert any("ANT+ stick stopped (gone)" in p for p in r._all_problems())

    assert start(path, port, look) == 0
    assert len(stick) == 1


def test_without_a_stick_ant_waits_for_one(tmp_path, port, monkeypatch, made):  # noqa: F811
    def no_stick(self):
        raise RuntimeError("no usable ANT+ stick")

    monkeypatch.setattr(antstick.AntStick, "open", no_stick)
    monkeypatch.setattr(antstick, "stick_present", lambda: False)
    path = written(tmp_path, port, ("outputs", "ant", True))

    async def look():
        assert made[0].stick is None and made[0]._lost_tasks

    assert start(path, port, look) == 0


# ---------------------------------------------------------------------- what else is on


def test_all_that_can_be_on_starts_and_stops(tmp_path, port, made, monkeypatch, caplog):  # noqa: F811
    from oarlink import peloton
    from oarlink.outputs import mqtt

    async def nothing(*_a):
        await asyncio.Event().wait()

    async def no_start(_self):
        pass

    monkeypatch.setattr(mqtt.MqttOutput, "start", no_start)
    monkeypatch.setattr(peloton.PelotonJobs, "run", nothing)
    path = written(
        tmp_path, port,
        ("mqtt", "enabled", True), ("mqtt", "broker", "broker.test"), ("peloton", "enabled", True),
        ("peloton", "calendar", True), ("handle", "enabled", True), ("sessions", "raw_data", True),
        ("sessions", "pause_min", 7),
    )  # fmt: skip
    caplog.set_level(logging.ERROR)

    async def look():
        r = made[0]
        assert "MqttOutput" in [type(o).__name__ for o in r.outputs]
        assert r.handle is not None and r.keep_raw and r.writers
        assert r.recorder.end_after_s == r.coach.coach.new_session_s == 420.0
        status = r._page_status()
        assert "pi" in status and "system_updates" in status

    assert start(path, port, look) == 0
    assert [x.getMessage() for x in caplog.records] == []


def test_a_saved_session_is_sent_or_else_reported_on(tmp_path, port, made):  # noqa: F811
    """The uploads write Claude's report first; without uploads it is written for the session's page."""
    path = written(tmp_path, port)
    done = []

    class Reporter:
        current = None

        async def ensure(self, session_id):
            done.append(("report", session_id))

    class Uploader:
        on = True

        def sends(self):
            return self.on

        def saved(self, session_id):
            done.append(("send", session_id))

    async def look():
        r = made[0]
        shelf = type("Shelf", (), {"uploader": Uploader(), "reporter": Reporter()})
        r.shelves.saved = lambda _id, _directory: shelf
        r._on_saved("a")
        shelf.uploader.on = False
        r._on_saved("b")  # no uploads and no reports: nothing to do
        shelf.reporter.current = object()
        r._on_saved("c")
        await asyncio.sleep(0.05)
        assert done == [("send", "a"), ("report", "c")] and not r._report_tasks

    assert start(path, port, look) == 0


def test_the_coach_follows_who_rows(tmp_path, port, made):  # noqa: F811
    path = written(tmp_path, port)

    async def look():
        r, asked = made[0], []
        r.coach.use_person = lambda folder, intervals: asked.append((folder, intervals.configured()))
        r._follow_person(r.people.current)
        assert asked == []  # the same person: nothing changes
        r._follow_person("guest")
        assert asked == [(r.people.folder("guest"), False)]
        assert r.people.folder("guest") != r.people.folder("1")
        r.writers.append(type("Writer", (), {"directory": None}))
        assert r._place_session() == r.people.folder("guest") == r.writers[-1].directory

    assert start(path, port, look) == 0


def test_no_saved_sessions_means_nothing_is_kept(tmp_path, port, made):  # noqa: F811
    path = written(tmp_path, port, ("sessions", "save", False))

    async def look():
        r = made[0]
        assert r.recorder is None and r.shelves is None and r._send_again("x") == []

    assert start(path, port, look) == 0
    assert not (tmp_path / "state" / "sessions").exists()


def test_a_crash_is_logged_and_kept_for_the_report(tmp_path, port, monkeypatch, caplog):  # noqa: F811
    """What it says goes into the lines that "Download report" gives (diagnosis.py)."""

    async def crash(_self):
        raise RuntimeError("on purpose")

    kept = []
    monkeypatch.setattr(runtime.Runtime, "run", crash)
    monkeypatch.setattr(main_mod.diagnosis.KEPT, "save", kept.append)
    path = written(tmp_path, port)
    with pytest.raises(RuntimeError, match="on purpose"):
        asyncio.run(main_mod.run(main_mod.parse_args(["--config", str(path)])))
    assert kept == [tmp_path / "state"] and "stopped with an error" in caplog.text

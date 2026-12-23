"""What Oarlink does when things go wrong (13 Dec 2026 review): an output that won't start, an
SD card that is full or read-only, a settings file that is damaged."""

import asyncio
import errno
import os
from pathlib import Path
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer
from captures import SMARTROW_SNIFF2
from test_app import Recorder as Collecting
from test_coach import Rower
from weblogin import log_in

from oarlink import app as app_mod
from oarlink import recording
from oarlink import settings as settings_mod
from oarlink import workout as workout_mod
from oarlink.app import App
from oarlink.outputs.mqtt import MqttOutput
from oarlink.session_control import SessionControl
from oarlink.sources import scan as scan_mod
from oarlink.sources.replay import ReplaySource
from oarlink.web import WebServer, hash_pin

WALL = 1_800_000_000.0


# ---------------------------------------------------------------------- an output that won't start


class WontStart(Collecting):
    name = "FTMS"

    async def start(self):
        raise OSError(16, "Device or resource busy")


def test_an_output_that_wont_start_leaves_the_rest_running(tmp_path):
    source = ReplaySource("smartrow", SMARTROW_SNIFF2, speed=1e6, capture_time=True)
    rec = Collecting()
    app = App(source, [WontStart(), rec], status_path=tmp_path / "status.json", tick_s=3600)
    asyncio.run(app.run())  # before: the OSError ended Oarlink, and systemd started it again for ever
    assert rec.started and rec.stopped and rec.updates[-1].strokes == 44
    outputs = app.status_dict()["outputs"]
    assert "Device or resource busy" in outputs["FTMS"]["failed"] and "recorder" in outputs


# ---------------------------------------------------------------------- an SD card that can't be written


def failing_writes(monkeypatch, code=errno.ENOSPC):
    real = recording.write_json
    state = {"fail": True}

    def write(path, data):
        if state["fail"]:
            raise OSError(code, os.strerror(code))
        real(path, data)

    monkeypatch.setattr(recording, "write_json", write)
    return state


def test_a_full_card_does_not_lose_the_session(tmp_path, monkeypatch):
    saved = []
    rec = recording.Recorder(tmp_path, on_saved=saved.append, wall_clock=lambda: WALL + r.t)
    r = Rower(rec)
    control = SessionControl(rec)
    disk = failing_writes(monkeypatch)
    r.row(60, 150)
    assert rec.status()["save_error"] == "the SD card is full"  # shown while rowing (the 60 s writes)
    answer = control.act("finish")
    assert answer["saved"] is False and answer["error"] == "the SD card is full"  # the page won't say "saved"
    session_id = answer["session"]
    assert saved == [] and rec.unsaved() == [session_id] and control.status()["save_error"]
    disk["fail"] = False  # space freed
    r.t += recording.RETRY_S
    rec.update(r.metrics())
    assert saved == [session_id] and rec.unsaved() == [] and "save_error" not in rec.status()
    record = recording.read(tmp_path, session_id)
    assert record["complete"] and record["totals"]["strokes"] == 60


def test_a_read_only_card_is_said_and_the_session_is_tried_again_at_stop(tmp_path, monkeypatch):
    saved = []
    rec = recording.Recorder(tmp_path, on_saved=saved.append, wall_clock=lambda: WALL + r.t)
    r = Rower(rec)
    disk = failing_writes(monkeypatch, errno.EROFS)
    r.row(40, 150)
    session_id = rec.finish()
    assert rec.save_error == "the SD card is read-only" and rec.unsaved() == [session_id]
    disk["fail"] = False
    asyncio.run(rec.stop())
    assert saved == [session_id] and recording.read(tmp_path, session_id)["complete"]


def test_a_session_is_written_every_minute(tmp_path):
    rec = recording.Recorder(tmp_path, wall_clock=lambda: WALL + r.t)
    r = Rower(rec)
    r.row(40, 150)  # 100 s at 24 spm
    assert recording.read(tmp_path, rec.id)["complete"] is False  # a power cut now loses under a minute


# ---------------------------------------------------------------------- a damaged settings file


DAMAGED = """# Oarlink settings
[source]
kind = "smartrow"

[web]
port = 80
pin_hash = "scrypt$abc$def"
enabled = maybe

[coach]
ftp_w = "two hundred"

[sessions]
save = true
"""


def test_a_damaged_settings_file_keeps_the_pin_and_what_still_reads(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text(DAMAGED, encoding="utf-8")
    s, problem = settings_mod.load_or_recover(path)
    assert problem  # said, not silently the defaults
    assert s.web.pin_hash == "scrypt$abc$def"  # the web page can still be used to repair it
    assert s.source.kind == "smartrow" and s.sessions.save is True
    assert s.web.enabled is True  # the broken line: its default
    bad = path.with_name("settings.toml.bad")
    assert bad.read_text(encoding="utf-8") == DAMAGED
    if os.name == "posix":
        assert bad.stat().st_mode & 0o777 == 0o600  # the PIN hash is in it


def test_a_value_that_reads_but_is_not_allowed_is_left_at_its_default(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text('[source]\nkind = "rowboat"\n[web]\npin_hash = "x"\n[nonsense\n', encoding="utf-8")
    s, problem = settings_mod.load_or_recover(path)
    assert problem and s.source.kind == "auto" and s.web.pin_hash == "x"


def test_a_good_settings_file_has_no_problem(tmp_path):
    path = tmp_path / "settings.toml"
    settings_mod.save(settings_mod.Settings(), path)
    assert settings_mod.load_or_recover(path)[1] is None
    assert not path.with_name("settings.toml.bad").exists()


def test_the_pages_show_what_is_wrong(tmp_path):
    path = tmp_path / "settings.toml"
    s = settings_mod.Settings()
    s.web.pin_hash = hash_pin("246810")
    settings_mod.save(s, path)

    class Control:
        def status(self):
            return {"session": "x", "strokes": 3, "drill": False, "save_error": "the SD card is full"}

    server = WebServer(
        status=lambda: {
            "source": {"name": "SmartRow", "connected": True},
            "outputs": {
                "FTMS": {"failed": "busy"},
                "sessions": {},
                "ble": {"devices": [{"label": "heart rate", "name": "Oarlink HR", "state": "no place"}]},
            },
            "metrics": None,
        },
        settings=s,
        settings_path=path,
        restart=lambda: None,
        session_control=Control(),
        settings_problem="Invalid value (at line 8, column 11)",
    )

    async def go():
        async with TestClient(TestServer(server.app)) as client:
            log_in(server, client)
            page = await (await client.get("/status.json")).json()
            text = " ".join(page["problems"])
            assert (
                "settings file was damaged" in text
                and "SD card is full" in text
                and "FTMS did not start" in text
                and "No place left on the Bluetooth dongles for Oarlink HR" in text
            )
            settings = await (await client.get("/api/settings")).json()
            assert settings["settings_problem"].startswith("Invalid value")

    asyncio.run(go())


# ---------------------------------------------------------------------- round two: what runs beside the rower


def test_a_background_job_that_fails_is_started_again(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "RESTART_S", (0.01, 0.02))
    runs = []

    async def strap():
        runs.append(1)
        if len(runs) < 3:
            raise RuntimeError("BlueZ said no")
        await asyncio.sleep(3600)

    class Source:
        name, connected = "test", True
        capabilities = None

        async def run(self, _emit):
            await asyncio.sleep(0.2)

    app = App(Source(), [Collecting()], session=object(), tick_s=3600, background=[strap])
    asyncio.run(app.run())
    assert len(runs) == 3  # before: one try, then silence until Oarlink restarted


def test_an_output_failing_every_update_is_not_logged_every_time(caplog):
    class Source:
        name, connected = "test", True
        capabilities = None

    class Fails(Collecting):
        name = "broken"

        def update(self, m):
            raise ValueError("no")

    app = App(Source(), [Fails()], session=object(), tick_s=3600)
    with caplog.at_level("ERROR"):
        for _ in range(app_mod.LOG_EVERY + 10):
            app._fan_out(None)
    assert sum("broken failed" in r.getMessage() for r in caplog.records) == 2


def test_a_scan_that_bluez_refuses_is_tried_again(monkeypatch):
    monkeypatch.setattr(scan_mod, "START_RETRY_S", 0.01)
    tries = []

    class Refusing:
        def __init__(self, callback, bluez):
            self.callback = callback

        async def start(self):
            tries.append(1)
            if len(tries) < 3:
                raise OSError("org.bluez.Error.InProgress")

        async def stop(self):
            pass

    hub = scan_mod.ScanHub("hci0", scanner_factory=Refusing)

    async def go():
        finding = asyncio.create_task(hub.find(lambda d, a: True))
        while not hub.scanning:
            await asyncio.sleep(0.01)
        hub._detected(SimpleNamespace(address="AA"), SimpleNamespace())
        return await finding

    device, _ = asyncio.run(go())
    assert device.address == "AA" and len(tries) == 3  # before: the strap's search ended at the first refusal


def test_a_workout_file_that_trips_the_reader_is_skipped_once(tmp_path, monkeypatch):
    (tmp_path / "odd.fit").write_bytes(b"x" * 20)
    calls = []

    def read_fit(path, fallback_name=""):
        calls.append(path)
        raise TypeError("'<=' not supported between instances of 'list' and 'int'")

    monkeypatch.setattr(workout_mod, "read_fit", read_fit)
    folder = workout_mod.Folder(str(tmp_path))
    coach = SimpleNamespace(workout=None)
    folder.tick(coach, 0.0)
    folder.tick(coach, 10.0)  # before: raised every 3 s, and the seat's rows were not saved meanwhile
    assert len(calls) == 1 and coach.workout is None


def test_mqtt_keeps_trying_after_an_unexpected_error(monkeypatch):
    async def open_connection(*_a, **_k):
        raise UnicodeError("label empty or too long")

    monkeypatch.setattr(asyncio, "open_connection", open_connection)

    async def go():
        out = MqttOutput("bad..name", retry_s=0.01)
        await out.start()
        await asyncio.sleep(0.05)
        alive = not out._task.done()
        await out.stop()
        return alive, out.last_error

    alive, error = asyncio.run(go())
    assert alive and "UnicodeError" in error


def test_other_problems_reach_the_page(tmp_path):
    path = tmp_path / "settings.toml"
    s = settings_mod.Settings()
    settings_mod.save(s, path)
    server = WebServer(
        status=lambda: {"source": {"name": "x", "connected": False}, "outputs": {}, "metrics": None},
        settings=s,
        settings_path=path,
        restart=lambda: None,
        problems=lambda: ["The ANT+ stick stopped (unplugged); ANT+ is off until Oarlink restarts."],
    )

    async def go():
        async with TestClient(TestServer(server.app)) as client:
            log_in(server, client)
            return await (await client.get("/status.json")).json()

    assert asyncio.run(go())["problems"] == [
        "The ANT+ stick stopped (unplugged); ANT+ is off until Oarlink restarts."
    ]


def test_the_radio_test_python_is_for_its_user_only():
    script = (Path(__file__).parent.parent / "deploy" / "allow_user.sh").read_text(encoding="utf-8")
    assert 'chmod 0700 "$RADIO"' in script


def test_a_refusing_broker_is_logged_now_and_then(monkeypatch, caplog):
    async def open_connection(*_a, **_k):
        raise ConnectionRefusedError(111, "Connect call failed")

    monkeypatch.setattr(asyncio, "open_connection", open_connection)

    async def go():
        out = MqttOutput("127.0.0.1", retry_s=0.001)
        await out.start()
        while out.failures < 45:
            await asyncio.sleep(0.001)
        await out.stop()
        return out

    with caplog.at_level("INFO", logger="oarlink.outputs.mqtt"):
        out = asyncio.run(go())
    assert out.status() == {
        "broker": "127.0.0.1:1883",
        "connected": False,
        "error": "[Errno 111] Connect call failed",
    }
    assert sum("trying again every" in r.getMessage() for r in caplog.records) == 2  # the 1st and the 40th

"""Oarlink started as the service starts it (Runtime.run), without radios: with a recording played back,
and with what can be wrong at a start. Until 25 Dec 2026 only its parts were tested, not the whole."""

import asyncio
import json
import socket
from pathlib import Path

import aiohttp
import pytest

from oarlink import __main__ as main_mod
from oarlink import radio, radio_wait, recording, selfupdate, settings
from oarlink.__main__ import RESTART_EXIT_CODE

SMARTROW = Path(__file__).parent / "data" / "smartrow_sniff2.log"


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def no_radios_and_no_internet(monkeypatch):
    async def nothing(self):
        await asyncio.Event().wait()

    monkeypatch.setattr(radio, "list_adapters", lambda: [])
    monkeypatch.setattr(radio_wait, "up_s", lambda: 9999.0)  # GitHub's computers have just started too
    monkeypatch.setattr(selfupdate.Updater, "run", nothing)


def written(tmp_path, port, *more):
    path = tmp_path / "settings.toml"
    s = settings.Settings()
    s.web.port = port
    s.sessions.directory = str(tmp_path / "state" / "sessions")
    s.outputs.ant = s.heart_rate.ant_strap = s.temperature.ant = False  # a stick in this computer
    for section, key, value in more:
        setattr(getattr(s, section), key, value)
    settings.save(s, path)
    return path


async def started(argv, port, scenario):
    """Runs Oarlink until the scenario is over, then stops it; returns its exit code."""
    status = str(Path(argv[1]).with_name("status.json"))  # beside the settings
    task = asyncio.create_task(main_mod.run(main_mod.parse_args([*argv, "--status-file", status])))
    try:
        async with aiohttp.ClientSession() as http:

            async def health():
                async with http.get(f"http://127.0.0.1:{port}/api/health") as r:
                    return r.status, await r.json()

            for _ in range(200):
                assert not task.done(), "Oarlink ended while starting"
                try:
                    code, _ = await health()
                    break
                except aiohttp.ClientConnectionError:
                    await asyncio.sleep(0.05)
            else:
                raise AssertionError("no web page within 10 s")
            assert code == 200
            await scenario(health)
    finally:
        if not task.done():
            task.cancel()
    return await asyncio.wait_for(task, 10)


def problems_of(monkeypatch):
    """The problems the pages would show, from the server that Oarlink made."""
    from oarlink import web

    made = []
    original = web.WebServer.__init__

    def kept(self, *a, **kw):
        original(self, *a, **kw)
        made.append(kw["problems"])

    monkeypatch.setattr(web.WebServer, "__init__", kept)
    return lambda: made[0]()


def test_a_row_from_start_to_a_saved_session(tmp_path, port):
    path = written(tmp_path, port)
    sessions = tmp_path / "state" / "sessions"

    async def scenario(health):
        for _ in range(300):
            if (await health())[1]["session_running"]:
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("the played back rower never rowed")
        await asyncio.sleep(3.0)

    argv = ["--config", str(path), "--source", "replay", "--replay", str(SMARTROW), "--speed", "60"]
    code = asyncio.run(started(argv, port, scenario))
    assert code == 0
    (session_id,) = recording.list_ids(sessions)
    record = recording.read(sessions, session_id)
    assert record["complete"] and len(record["rows"]) >= recording.MIN_STROKES
    assert record["source"].startswith("replay:") and record["force_curves"]


def test_a_rower_that_needs_a_radio_leaves_the_pages_on(tmp_path, port):
    path = written(tmp_path, port, ("source", "kind", "smartrow"))

    async def scenario(health):
        await asyncio.sleep(0.3)
        assert (await health())[0] == 200

    assert asyncio.run(started(["--config", str(path)], port, scenario)) == 0


def test_a_radio_that_is_not_there_is_said_on_the_page(tmp_path, port, monkeypatch):
    path = written(tmp_path, port, ("radio", "peripheral", "AA:BB:CC:DD:EE:FF"))
    problems = problems_of(monkeypatch)

    async def scenario(health):
        assert any("[radio] settings don't fit" in p for p in problems())

    assert asyncio.run(started(["--config", str(path)], port, scenario)) == 0


def test_a_web_port_in_use_does_not_stop_the_rowing(tmp_path, port):
    path = written(tmp_path, port)

    async def go():
        with socket.socket() as other:
            other.bind(("127.0.0.1", port))
            other.listen()
            argv = ["--config", str(path), "--source", "replay", "--replay", str(SMARTROW), "--speed", "60"]
            status = tmp_path / "status.json"
            task = asyncio.create_task(
                main_mod.run(main_mod.parse_args([*argv, "--status-file", str(status)]))
            )
            for _ in range(200):
                assert not task.done()
                if status.exists() and json.loads(status.read_text())["metrics"]:
                    break
                await asyncio.sleep(0.05)
            else:
                raise AssertionError("not rowing")
            task.cancel()
            return await task

    assert asyncio.run(go()) == 0


def test_restart_ends_with_the_code_that_systemd_starts_again(tmp_path, port, monkeypatch):
    path = written(tmp_path, port)
    made = []
    original = main_mod.Runtime.__init__

    def kept(self, *a, **kw):
        original(self, *a, **kw)
        made.append(self)

    monkeypatch.setattr(main_mod.Runtime, "__init__", kept)

    async def scenario(health):
        made[0].restart()
        await asyncio.sleep(1.0)

    assert asyncio.run(started(["--config", str(path)], port, scenario)) == RESTART_EXIT_CODE

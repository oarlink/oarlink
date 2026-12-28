"""Ready before somebody asks (28 Dec 2026): the saved sessions read ahead while nobody rows, and a start that
doesn't wait for the network but does wait for the Bluetooth radios."""

import asyncio
import contextlib
import json
from types import SimpleNamespace

import pytest
from test_coach_page import rowed_session
from test_login import make

from oarlink import handle, power_on, radio
from oarlink.people import People
from oarlink.session_views import SessionViews

A, B, C = "B8:27:EB:00:00:01", "A8:29:DC:00:00:01", "A8:29:DC:00:00:02"


# ---------------------------------------------------------------------- the sessions


async def until(true, what):
    for _ in range(400):
        if true():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"never: {what}")


def copies(directory, n):
    """The same row n times, each under its own id."""
    first, _ = rowed_session(directory)
    text = (directory / f"{first}.json").read_text(encoding="utf-8")
    for k in range(1, n):
        i = f"2026-01-{k + 1:02d}T080000"
        (directory / f"{i}.json").write_text(json.dumps({**json.loads(text), "id": i}), encoding="utf-8")


def test_every_ones_sessions_are_read_while_nobody_rows(tmp_path):
    people = People(tmp_path / "state" / "sessions", tmp_path)
    two = people.add("Bo", own="Ann")
    people.base.mkdir(parents=True)
    people.folder(two).mkdir(parents=True)
    copies(people.base, 4)
    copies(people.folder(two), 2)
    server = make(tmp_path, people=people, sessions_dir=people.base)
    resting = [False]

    async def go():
        task = asyncio.create_task(server.read_ahead(lambda: resting[0], every_s=0.01))
        try:
            await asyncio.sleep(0.1)
            assert len(SessionViews(people.base).unread()) == 4  # somebody rows: not now
            resting[0] = True
            await until(
                lambda: (
                    not SessionViews(people.base).unread() and not SessionViews(people.folder(two)).unread()
                ),
                "all read, and on the card",
            )
            (people.base / "2026-02-01T080000.json").write_text(
                next(people.base.glob("2026-01-*.json")).read_text(encoding="utf-8"), encoding="utf-8"
            )
            await until(lambda: not SessionViews(people.base).unread(), "the new one too")
            looked = []
            views = server._views_of(people.base)
            original = views.unread
            views.unread = lambda: looked.append(1) or original()
            await asyncio.sleep(0.3)
            assert len(looked) <= 2  # nothing changed: no look at each session
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(go())


def test_rowing_stops_the_reading(tmp_path):
    directory = tmp_path / "sessions"
    directory.mkdir()
    copies(directory, 6)
    server = make(tmp_path, sessions_dir=directory)
    views, read = server._views_of(directory), []
    original = views.read
    views.read = lambda i: read.append(i) or original(i)

    async def go():
        task = asyncio.create_task(server.read_ahead(lambda: len(read) < 2, every_s=0.01))
        await asyncio.sleep(0.5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert len(read) == 2 and read == sorted(read, reverse=True)  # the newest first
    assert len(SessionViews(directory).unread()) == 4  # and those two are kept


# ---------------------------------------------------------------------- the radios


@pytest.fixture
def radios(monkeypatch):
    here = []
    found = lambda: [radio.Adapter(f"hci{n}", n, m, m != A) for n, m in enumerate(here)]  # noqa: E731
    monkeypatch.setattr(radio, "list_adapters", found)
    return here


def wait(state, up=10.0, later=None, here=None, **kw):
    async def go():
        async def comes():
            await asyncio.sleep(0.1)
            here.extend(later or [])

        task = asyncio.create_task(comes())
        begin = asyncio.get_running_loop().time()
        missing = await power_on.radios(state, lambda: up, look_s=0.01, **kw)
        took = asyncio.get_running_loop().time() - begin
        await task
        return missing, took

    return asyncio.run(go())


def noted(state):
    return json.loads((state / power_on.FILE).read_text())["radios"]


def test_after_a_power_on_the_last_runs_radios_are_waited_for(tmp_path, radios):
    radios.extend([A, B])
    assert wait(tmp_path, up=9999.0, here=radios)[1] < 5  # (of the 20 s)
    # a restart of Oarlink alone: no wait
    assert noted(tmp_path) == sorted([A, B])
    radios.clear()
    missing, took = wait(tmp_path, later=[A, B], here=radios)
    assert missing == set() and 0.05 < took < 5


def test_a_dongle_that_is_gone_holds_up_one_start_only(tmp_path, radios):
    radios.extend([A, B])
    wait(tmp_path, up=9999.0, here=radios)
    radios.remove(B)
    missing, took = wait(tmp_path, here=radios, wait_s=0.2)
    assert missing == {B} and took >= 0.2 and noted(tmp_path) == [A]
    missing, took = wait(tmp_path, here=radios, wait_s=20.0)
    assert missing == set() and took < 5


def test_the_first_time_it_waits_until_no_more_come(tmp_path, radios, monkeypatch):
    monkeypatch.setattr(power_on, "STEADY_S", 0.3)
    missing, took = wait(tmp_path, later=[A, B, C], here=radios)
    assert missing == set() and took >= 0.3 and noted(tmp_path) == sorted([A, B, C])


def test_a_computer_without_bluetooth_is_not_held_up(tmp_path, radios, monkeypatch):
    monkeypatch.setattr(power_on, "STEADY_S", 0.1)
    missing, took = wait(tmp_path, here=radios)
    assert missing == set() and took < 5


def test_a_card_that_can_not_be_written_and_a_damaged_note_stop_nothing(tmp_path, radios):
    radios.append(A)
    (tmp_path / power_on.FILE).write_text("{half")
    assert wait(tmp_path, up=9999.0, here=radios)[0] == set() and noted(tmp_path) == [A]
    radios.append(B)
    assert wait(tmp_path / "not" / "there", up=9999.0, here=radios)[0] == set()


def test_how_long_the_pi_is_on(tmp_path):
    path = tmp_path / "uptime"
    path.write_text("42.17 100.0\n")
    assert power_on.up_s(path) == 42.17
    assert power_on.up_s(tmp_path / "none") == float("inf")


def test_the_network_is_waited_for_only_after_a_power_on(monkeypatch):
    addresses = [None, None, "192.0.2.10"]
    monkeypatch.setattr(handle, "own_ip", lambda: addresses.pop(0) if len(addresses) > 1 else addresses[0])
    monkeypatch.setattr(power_on, "up_s", lambda: 9999.0)
    asyncio.run(power_on.network(look_s=0.0))
    assert len(addresses) == 3  # not even looked
    monkeypatch.setattr(power_on, "up_s", lambda: 10.0)
    asyncio.run(power_on.network(look_s=0.0))
    assert len(addresses) == 1
    monkeypatch.setattr(handle, "own_ip", lambda: None)
    asyncio.run(power_on.network(wait_s=0.05, look_s=0.01))  # no Wi-Fi at all: it goes on


# ---------------------------------------------------------------------- the phone's certificate


def test_no_other_certificate_while_the_network_is_not_there_yet(tmp_path, monkeypatch):
    """The phone would have to accept it again after each start of the Pi."""
    made = []

    def openssl(command, **_kw):
        made.append(command)
        for option in ("-keyout", "-out"):
            with open(command[command.index(option) + 1], "w") as f:
                f.write("x")

    monkeypatch.setattr(handle, "subprocess", SimpleNamespace(run=openssl, SubprocessError=OSError))
    assert handle.certificate(tmp_path, "192.0.2.10") and len(made) == 1
    assert handle.certificate(tmp_path, None) and len(made) == 1  # just started
    assert handle.certificate(tmp_path, "192.0.2.10") and len(made) == 1  # the same address came back
    assert handle.certificate(tmp_path, "192.0.2.11") and len(made) == 2

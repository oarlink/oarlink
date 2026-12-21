"""The apps radio going away (15 Dec 2026: the dongle hung, the kernel reset it, it came back as
another hciN) must be noticed, so Oarlink can start afresh instead of leaving the apps off."""

from __future__ import annotations

import asyncio
import contextlib
import socket
from types import SimpleNamespace as NS
from typing import Any, ClassVar

from oarlink import radio
from oarlink.outputs.ble import BleOutput, guard_hci_socket


class FakeSource:
    """Bumble's hci-socket source as far as the guard needs it: a socket read in a loop callback
    that catches only BlockingIOError."""

    def __init__(self, sock: socket.socket, error: OSError) -> None:
        self.socket = sock
        self.error = error
        self.terminated: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.reads = 0
        asyncio.get_running_loop().add_reader(sock.fileno(), self.recv_until_would_block)

    def recv_until_would_block(self) -> None:
        self.reads += 1
        self.socket.recv(4096)
        raise self.error

    def on_transport_lost(self) -> None:
        if not self.terminated.done():
            self.terminated.set_result(None)


def _selector_run(coro: Any) -> Any:
    """add_reader needs a selector loop (Windows defaults to the proactor)."""
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        return runner.run(coro)


async def _guarded(error: OSError) -> FakeSource:
    a, b = socket.socketpair()
    a.setblocking(False)
    source = FakeSource(a, error)
    guard_hci_socket(source)
    b.send(b"x")
    await asyncio.wait_for(asyncio.shield(source.terminated), 2)
    b.send(b"y")  # no longer read: the reader is gone
    await asyncio.sleep(0.05)
    asyncio.get_running_loop().remove_reader(a.fileno())
    a.close()
    b.close()
    return source


def test_a_failing_read_ends_the_transport_once():
    source = _selector_run(_guarded(BrokenPipeError(32, "Broken pipe")))
    assert source.terminated.done()
    assert source.reads == 1


def test_other_sources_are_left_alone():
    async def go() -> None:
        guard_hci_socket(object())  # no socket, no recv: nothing to wrap

    asyncio.run(go())


class _Persona:
    label = "FTMS"
    name = "Oarlink"
    address = "F0:00:00:00:00:01"
    priority = 0
    single = False
    own_gap = False
    services: ClassVar[list[Any]] = []


async def _watched(stop_first: bool) -> list[str]:
    calls: list[str] = []
    source = type("S", (), {})()
    source.terminated = asyncio.get_running_loop().create_future()
    out = BleOutput([_Persona()], hci_source=source, hci_sink=object(), on_lost=lambda: calls.append("lost"))
    out.spawn(out._watch(source.terminated))
    await asyncio.sleep(0)
    if stop_first:
        await out.stop()
    source.terminated.set_result(None)
    await asyncio.sleep(0.01)
    return calls + (["flag"] if out.lost else [])


def test_a_lost_radio_is_reported():
    assert asyncio.run(_watched(stop_first=False)) == ["lost", "flag"]


def test_stopping_is_not_a_lost_radio():
    assert asyncio.run(_watched(stop_first=True)) == []


def test_the_runtime_restarts_once_the_dongle_is_back(monkeypatch):
    from oarlink.__main__ import Runtime

    lost = radio.Adapter("hci1", 1, "A8:29:DC:00:00:03", True)
    lists = [[], [radio.Adapter("hci2", 2, "A8:29:DC:00:00:03", True)]]
    monkeypatch.setattr(radio, "list_adapters", lambda: lists.pop(0) if len(lists) > 1 else lists[0])

    async def go() -> Runtime:
        runtime = Runtime.__new__(Runtime)
        runtime.restart_requested = False
        runtime.task = None
        runtime._lost_tasks = set()
        runtime.radio_lost(lost, wait_s=5.0)
        runtime.radio_lost(lost, wait_s=5.0)  # a second report before the restart: ignored
        assert len(runtime._lost_tasks) == 1
        await asyncio.wait_for(asyncio.gather(*runtime._lost_tasks), 5)
        return runtime

    assert asyncio.run(go()).restart_requested


def test_a_dongle_gone_before_it_is_taken_picks_the_radios_anew(monkeypatch):
    """20 Dec 2026: a dongle pulled while Oarlink restarted left the rowing apps off."""
    from oarlink.__main__ import Runtime

    here = radio.Adapter("hci0", 0, "A8:29:DC:00:00:03", True)
    gone = radio.Adapter("hci1", 1, "A8:29:DC:00:00:04", True)
    monkeypatch.setattr(radio, "release", lambda a: a is here)
    monkeypatch.setattr(radio, "list_adapters", lambda: [here])
    lost = []

    runtime = Runtime.__new__(Runtime)
    runtime.radio_lost = lost.append
    runtime.take_radios([here, gone])
    assert lost == [gone]

    lost.clear()
    monkeypatch.setattr(radio, "list_adapters", lambda: [here, gone])  # still there: carry on without it
    runtime.take_radios([here, gone])
    assert lost == []


def test_a_new_dongle_places_the_apps_anew_once_nobody_rows(monkeypatch):
    """21 Dec 2026 (UX review): something for the apps had no place; a dongle plugged in makes
    room, and Oarlink restarts to use it, but not in the middle of a row."""
    from oarlink.__main__ import QUIET_FOR_NEW_DONGLE_S, Runtime

    old = radio.Adapter("hci1", 1, "A8:29:DC:00:00:03", True)
    new = radio.Adapter("hci2", 2, "A8:29:DC:00:00:09", True)
    lists = [[old], [old, new]]
    monkeypatch.setattr(radio, "list_adapters", lambda: lists.pop(0) if len(lists) > 1 else lists[0])
    quiet = [0.0, 5.0, QUIET_FOR_NEW_DONGLE_S]

    async def go() -> Runtime:
        runtime = Runtime.__new__(Runtime)
        runtime.restart_requested = False
        runtime.task = None
        await asyncio.wait_for(runtime.watch_dongles([old], lambda: quiet.pop(0), every_s=0.01), 5)
        return runtime

    runtime = asyncio.run(go())
    assert runtime.restart_requested and quiet == []


def test_the_rower_and_seat_pod_in_use_are_remembered(tmp_path, monkeypatch):
    """My devices (21 Dec 2026): the runtime keeps what the sources connected to."""
    from oarlink import __main__ as main
    from oarlink.known_devices import KnownDevices

    link = NS(connected=True, address="E1:2B:3C:4D:5E:6F", device_name="SmartRow 1234", address_type="random")
    pod = NS(connected=True, address="F0:00:00:00:00:01", device_name="QUISKE", address_type=None)
    source = NS(inner=NS(link=link))
    coach = NS(seat=NS(_link=pod))
    known = KnownDevices(tmp_path / "known-devices.json")
    rounds = []

    async def sleep(_s):
        rounds.append(1)
        if len(rounds) > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    runtime = main.Runtime.__new__(main.Runtime)
    with contextlib.suppress(asyncio.CancelledError):
        asyncio.run(runtime.remember_devices(known, source, lambda: coach))
    assert [e["name"] for e in known.entries("rower")] == ["SmartRow 1234"]
    assert [e["name"] for e in known.entries("seat_pod")] == ["QUISKE"]


def test_a_radio_that_does_not_answer_its_reset_fails_instead_of_hanging(monkeypatch):
    """21 Dec 2026: the Pi's built-in radio gave no answer to the HCI reset, and Oarlink waited for
    it without end. Now starting fails after POWER_ON_S, so the rest runs and the page says so."""
    import pytest

    from oarlink.outputs import ble
    from oarlink.outputs.ftms_ble import FtmsPersona

    class Silent:  # a controller that takes every command and never answers
        def set_packet_sink(self, sink):
            self.sink = sink

        def on_packet(self, packet):
            pass

    monkeypatch.setattr(ble, "POWER_ON_S", 0.2)
    out = BleOutput([FtmsPersona()], hci_source=Silent(), hci_sink=Silent())
    with pytest.raises(RuntimeError, match="did not answer"):
        asyncio.run(out.start())

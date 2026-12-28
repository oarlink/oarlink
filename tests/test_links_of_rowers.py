"""The way in of the rowers nobody here has: opening, reading, an unplugged cable or a lost link, and opening
again. A Concept2 monitor on USB, the Kettler Coach S and NordicTrack's tablet are made up here; what they
say is tested with their protocols. Last, the links a killed Oarlink left behind in BlueZ."""

import asyncio
import contextlib
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from test_brand_rowers import telemetry
from test_pm_csafe import answer

from oarlink.metrics import Sample
from oarlink.protocols import kettler, pm_csafe
from oarlink.sources import kettler_rfcomm, nordictrack_ifit, pm_usb, stale_links


async def until(true, what):
    for _ in range(400):
        if true():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"never: {what}")


def rowed(source, scenario):
    """Runs the source beside the scenario, and stops it as Oarlink does."""

    async def go():
        got = []
        task = asyncio.create_task(source.run(got.append))
        try:
            await scenario(got)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        assert not any(t.name in ("pm-usb", "kettler") for t in threading.enumerate())

    asyncio.run(go())


# ---------------------------------------------------------------------- a Concept2 monitor on USB


class Monitor:
    """A PM5 as /dev/hidraw0: it answers each question, until its cable is pulled."""

    O_RDWR = 0

    def __init__(self):
        self.plugged, self.silent, self.opened, self.closed, self.questions = True, False, 0, [], []

    def open(self, _path):
        if not self.plugged:
            raise PermissionError("not allowed")
        self.opened += 1
        return 40 + self.opened

    def write(self, _fd, data):
        if not self.plugged:
            raise OSError("no such device")
        self.questions.append(bytes(data))

    def read(self, _fd, _n):
        if self.questions[-1] == pm_csafe.request(pm_csafe.IDENTIFY):
            return b"\x01garbage that is no answer"
        return answer(stroke=4)

    def close(self, fd):
        self.closed.append(fd)


@pytest.fixture
def monitor(monkeypatch):
    made = Monitor()
    waits = SimpleNamespace(select=lambda r, _w, _x, _t: ([] if made.silent else r, [], []))
    monkeypatch.setattr(pm_usb, "os", made)
    monkeypatch.setattr(pm_usb, "select", waits)
    monkeypatch.setattr(pm_usb, "SEARCH_INTERVAL_S", 0.02)
    monkeypatch.setattr(pm_usb, "POLL_INTERVAL_S", 0.005)
    return made


def test_a_monitor_is_read_and_found_again_after_its_cable_was_out(monitor):
    source = pm_usb.PmUsbSource(find=lambda: "/dev/hidraw0", opener=monitor.open)

    async def scenario(got):
        await until(lambda: source.connected and got, "read")
        assert isinstance(got[0], Sample)
        monitor.plugged = False
        await until(lambda: not source.connected, "gone")
        monitor.plugged = True
        await until(lambda: source.connected, "back")
        monitor.silent = True  # there, but it says nothing any more
        await until(lambda: not source.connected, "given up")
        monitor.silent = False
        await until(lambda: source.connected, "back again")

    rowed(source, scenario)
    assert monitor.opened >= 3 and len(monitor.closed) == monitor.opened  # no opening left behind


def test_no_monitor_is_waited_for(monitor):
    paths = [None, None, "/dev/hidraw0"]
    source = pm_usb.PmUsbSource(find=lambda: paths.pop(0) if paths else "/dev/hidraw0", opener=monitor.open)

    async def scenario(got):
        await until(lambda: source.connected, "found")

    rowed(source, scenario)


def test_the_monitor_says_which_it_is(monkeypatch):
    source = pm_usb.PmUsbSource()
    values = {pm_csafe.GETVERSION: bytes([22, 2, 5, 0, 0, 0x5C, 0x01]), pm_csafe.GETSERIAL: b"430000001"}
    monkeypatch.setattr(source, "_ask", lambda _fd, _commands: SimpleNamespace(values=values))
    source._identify(0)
    assert source.name == "Concept2 PM5 (USB)"
    monkeypatch.setattr(source, "_ask", lambda _fd, _commands: None)
    source._identify(0)
    assert source.name == "Concept2 PM5 (USB)"


# ---------------------------------------------------------------------- Kettler Coach S


def coach_s(rower, valid=True):
    """The rower's side of the link."""
    buffer = bytearray()
    with contextlib.suppress(OSError):
        while data := rower.recv(4096):
            buffer += data
            for frame in kettler.consume(buffer):
                if frame.function == kettler.HANDSHAKE:
                    payload = kettler.handshake_for(b"\xab\xcd") if valid else b"\x00\x00\x00\x00"
                elif frame.function == kettler.ROWING_TELEMETRY:
                    payload = telemetry(5, 40, 150).payload
                else:
                    payload = b"\x00"
                rower.sendall(kettler.encode(frame.function, kettler.ANSWER, payload))


def test_the_coach_s_is_read_and_connected_to_again(monkeypatch):
    monkeypatch.setattr(kettler_rfcomm, "RETRY_S", 0.02)
    monkeypatch.setattr(kettler_rfcomm, "find_channel", lambda _address: 3)
    rowers, asked = [], []

    def connect(address, channel):
        asked.append((address, channel))
        if len(asked) == 1:
            raise OSError("host is down")  # not switched on yet
        ours, rower = socket.socketpair()
        rowers.append(rower)
        threading.Thread(target=coach_s, args=(rower, len(rowers) != 2), daemon=True).start()
        return ours

    source = kettler_rfcomm.KettlerSource("00:11:22:33:44:55", connect=connect)

    async def scenario(got):
        await until(lambda: source.connected and got, "read")
        rowers[0].shutdown(socket.SHUT_RDWR)
        await until(lambda: len(rowers) >= 3 and source.connected, "back, after an answer that is not valid")

    rowed(source, scenario)
    assert set(asked) == {("00:11:22:33:44:55", 3)}
    for rower in rowers:
        rower.close()


def test_the_coach_s_channel_is_looked_up(monkeypatch):
    out = ["Service Name: Serial Port\nProtocol:\n  Channel: 6\n"]

    def run(command, **_kw):
        assert command[-3:] == ["--bdaddr", "00:11", "SP"]
        if out[0] is None:
            raise subprocess.TimeoutExpired("sdptool", 20)
        return SimpleNamespace(stdout=out[0])

    monkeypatch.setattr(kettler_rfcomm.shutil, "which", lambda _name: "/usr/bin/sdptool")
    monkeypatch.setattr(kettler_rfcomm.subprocess, "run", run)
    assert kettler_rfcomm.find_channel("00:11") == 6
    for nothing in ("Failed to connect", None):
        out[0] = nothing
        assert kettler_rfcomm.find_channel("00:11") is None
    monkeypatch.setattr(kettler_rfcomm.shutil, "which", lambda _name: None)
    assert kettler_rfcomm.find_channel("00:11") is None


# ---------------------------------------------------------------------- NordicTrack's tablet


@pytest.fixture
def udp_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("address", ["", "192.0.2.7"])
def test_ifits_log_comes_in_over_the_network(udp_port, monkeypatch, address):
    """Also with an address but without the adb tool."""
    monkeypatch.setattr(nordictrack_ifit.shutil, "which", lambda _name: None)
    source = nordictrack_ifit.NordicTrackSource(address, udp_port)

    async def scenario(got):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:

            def told():
                s.sendto(b"Changed KPH 14.4\nChanged RPM 24\n", ("127.0.0.1", udp_port))
                return got

            await until(told, "a sample")
        assert source.connected and isinstance(got[0], Sample)

    rowed(source, scenario)


def test_ifits_log_is_read_with_adb_and_again_when_it_ends(udp_port, monkeypatch):
    commands, killed = [], []

    class Process:
        def __init__(self, lines):
            self.lines = lines
            self.stdout = self

        async def readline(self):
            if not self.lines and len(commands) >= 4:
                await asyncio.Event().wait()  # the second time it stays
            return self.lines.pop(0) if self.lines else b""

        def kill(self):
            killed.append(self)
            raise ProcessLookupError  # it had ended by itself

        async def wait(self):
            return 0

    async def create(*command, **_kw):
        commands.append(command)
        return Process([b"noise\n", b"Changed RPM 24\n"] if "logcat" in command else [])

    monkeypatch.setattr(nordictrack_ifit.shutil, "which", lambda _name: "adb")
    monkeypatch.setattr(nordictrack_ifit.asyncio, "create_subprocess_exec", create)
    monkeypatch.setattr(nordictrack_ifit, "RETRY_S", 0.02)
    source = nordictrack_ifit.NordicTrackSource(" 192.0.2.7 ", udp_port)

    async def scenario(got):
        await until(lambda: len(got) == 2 and source.connected, "read twice")

    rowed(source, scenario)
    assert commands[:2] == [("adb", "connect", "192.0.2.7:5555"), ("adb", "-s", "192.0.2.7:5555", "logcat")]
    assert commands[2:] == commands[:2] and len(killed) == 2


# ---------------------------------------------------------------------- links left behind in BlueZ

OURS, THEIRS = "F9:FA:97:00:00:01", "F9:FA:97:00:00:02"


@pytest.fixture
def bluez(monkeypatch):
    """The system bus with BlueZ on it. `fault`: what goes wrong."""

    def device(address, connected):
        return {stale_links.DEVICE: {"Address": address, "Connected": connected}}

    state = SimpleNamespace(let_go=[], fault=None, open=0, objects={
        "/org/bluez/hci0": {"org.bluez.Adapter1": {}},
        "/org/bluez/hci0/dev_1": device(OURS, True),
        "/org/bluez/hci0/dev_2": device(THEIRS, True),
        "/org/bluez/hci0/dev_3": device("F9:FA:97:00:00:03", False),
    })  # fmt: skip

    class Bus:
        def __init__(self, bus_type):
            assert bus_type == "system"

        async def connect(self):
            if state.fault == "no bus":
                raise ConnectionRefusedError
            state.open += 1
            return self

        async def call(self, message):
            if message.member == "GetManagedObjects":
                kind = "error" if state.fault == "no BlueZ" else "return"
                return SimpleNamespace(message_type=kind, body=[state.objects])
            assert (message.interface, message.member) == (stale_links.DEVICE, "Disconnect")
            state.let_go.append(message.path)

        def disconnect(self):
            state.open -= 1

    dbus = SimpleNamespace(
        BusType=SimpleNamespace(SYSTEM="system"),
        Message=lambda **kw: SimpleNamespace(**kw),
        MessageType=SimpleNamespace(ERROR="error"),
    )
    monkeypatch.setitem(sys.modules, "dbus_fast", dbus)
    monkeypatch.setitem(sys.modules, "dbus_fast.aio", SimpleNamespace(MessageBus=Bus))
    monkeypatch.setattr(stale_links, "sys", SimpleNamespace(platform="linux"))
    return state


def test_only_oarlinks_own_links_are_let_go(bluez):
    assert asyncio.run(stale_links.release({OURS, "F9:FA:97:00:00:03"})) == 1
    assert bluez.let_go == ["/org/bluez/hci0/dev_1"] and bluez.open == 0
    assert asyncio.run(stale_links.release(set())) == 0


@pytest.mark.parametrize("fault", ["no bus", "no BlueZ"])
def test_a_pi_without_bluetooth_still_starts(bluez, fault):
    bluez.fault = fault
    assert asyncio.run(stale_links.release({OURS})) == 0
    assert bluez.let_go == [] and bluez.open == 0

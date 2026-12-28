"""The SmartRow over Bluetooth from the search to letting go, with a pulley that is made up: connecting, a
link that drops, a rest, and the copy for the SmartRow app. (What it sends is in test_smartrow.py.)"""

import asyncio
import contextlib
from types import SimpleNamespace

import pytest

pytest.importorskip("bleak")

from oarlink.metrics import Sample
from oarlink.protocols import smartrow as proto
from oarlink.pulley import PulleyBridge
from oarlink.sources import ble_backend, smartrow_ble

ADDRESS, OTHER = "F9:FA:97:00:00:01", "F9:FA:97:00:00:02"
STREAM = b"c@@@BF  0  441F4\r"
GENERIC = "00001800-0000-1000-8000-00805f9b34fb"


def char(uuid, handle, *props):
    return SimpleNamespace(uuid=uuid, handle=handle, properties=list(props))


# in no fixed order, as BlueZ may give them
INFO = char("00002a24-0000-1000-8000-00805f9b34fb", 0x21, "read")
BROKEN = char("00002a25-0000-1000-8000-00805f9b34fb", 0x23, "read")
EXTRA = char("00001237-0000-1000-8000-00805f9b34fb", 0x14, "indicate", "write")
DATA = char(proto.NOTIFY_CHAR_UUID, 0x10, "notify", "read")
WRITE = char(proto.WRITE_CHAR_UUID, 0x0E, "write-without-response")
SERVICES = [
    SimpleNamespace(uuid="0000180a-0000-1000-8000-00805f9b34fb", handle=0x20, characteristics=[BROKEN, INFO]),
    SimpleNamespace(uuid=proto.SERVICE_UUID, handle=0x0D, characteristics=[EXTRA, DATA, WRITE]),
    SimpleNamespace(uuid=GENERIC, handle=0x01, characteristics=[char(GENERIC, 0x02, "read", "notify")]),
]


class Pulley:
    """A pulley in the air, as bleak shows it. Each connection is a Client."""

    def __init__(self):
        self.clients, self.refuse, self.silent = [], 0, False
        self.around = [ADDRESS]

    def client(self, device, disconnected_callback, **_kw):
        self.clients.append(Client(self, device, disconnected_callback))
        return self.clients[-1]


class Client:
    def __init__(self, pulley, device, dropped):
        self.pulley, self.address, self.dropped = pulley, device.address, dropped
        self.services, self.is_connected = SERVICES, False
        self.subscribed, self.written = {}, []

    async def connect(self):
        if self.pulley.refuse:
            self.pulley.refuse -= 1
            raise TimeoutError
        self.is_connected = True

    async def start_notify(self, which, callback):
        self.subscribed[getattr(which, "handle", which)] = callback

    async def read_gatt_char(self, which):
        if which is BROKEN:
            raise OSError("not permitted")
        return bytearray(b"SR")

    async def write_gatt_char(self, where, data, response):
        self.written.append((where, bytes(data), response))
        if bytes(data) == proto.POLL_COMMAND and not self.pulley.silent:  # it streams while it is asked to
            told = self.subscribed.get(DATA.handle) or self.subscribed[proto.NOTIFY_CHAR_UUID]
            told(DATA, bytearray(STREAM))

    async def disconnect(self):
        self.drop()

    def drop(self):
        self.is_connected = False
        self.dropped(self)

    @property
    def commands(self):
        return b"".join(d for where, d, _ in self.written if where == proto.WRITE_CHAR_UUID)


@pytest.fixture
def pulley(monkeypatch):
    made = Pulley()

    class Scanner:
        def __init__(self, found, **_kw):
            self.found = found

        async def start(self):
            for address in made.around:
                device = SimpleNamespace(address=address, name="SmartRow", details={})
                adv = SimpleNamespace(
                    service_uuids=[proto.SERVICE_UUID],
                    local_name="SmartRow",
                    manufacturer_data={1: b"x"},
                    rssi=-61,
                )
                asyncio.get_running_loop().call_soon(self.found, device, adv)

        async def stop(self):
            pass

    monkeypatch.setattr(ble_backend, "scanner_factory", lambda _radio: Scanner)
    monkeypatch.setattr(ble_backend, "client_factory", lambda _radio: made.client)
    for name, seconds in {
        "RETRY_DELAY_S": 0.02, "WRITE_GAP_S": 0.0, "POLL_INTERVAL_S": 0.05, "REST_CHECK_S": 0.02,
        "REST_HOLD_S": 0.05, "SILENCE_INIT_S": 0.1,
    }.items():  # fmt: skip
        monkeypatch.setattr(smartrow_ble, name, seconds)
    return made


async def until(true, what):
    for _ in range(400):
        if true():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"never: {what}")


def rowed(pulley, scenario, **kw):
    """Runs the source beside the scenario, and stops it as Oarlink does."""

    async def go():
        got = []
        source = smartrow_ble.SmartRowSource("hci0", **kw)
        task = asyncio.create_task(source.run(got.append))
        try:
            await scenario(source, got)
            assert not task.done()
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        assert not source.connected and not any(c.is_connected for c in pulley.clients)

    asyncio.run(go())


def test_it_is_found_started_and_read(pulley):
    async def scenario(source, got):
        await until(
            lambda: pulley.clients and proto.POLL_COMMAND in pulley.clients[0].commands[20:], "a poll"
        )
        assert source.connected and source.rssi == -61
        assert pulley.clients[0].commands.startswith(proto.INIT_COMMAND)
        assert any(isinstance(m, Sample) for m in got)

    rowed(pulley, scenario)


def test_a_link_that_drops_comes_back_without_a_reset_and_to_the_same_pulley(pulley):
    async def scenario(source, got):
        await until(lambda: source.connected and got, "connected")
        pulley.around = [OTHER, ADDRESS]  # the neighbour's is on the air as well now
        pulley.clients[0].drop()
        await until(lambda: len(pulley.clients) == 2 and source.connected, "connected again")
        await asyncio.sleep(0.2)
        again = pulley.clients[1]
        assert again.address == ADDRESS
        assert proto.INIT_COMMAND not in again.commands  # it would set the distance back to 0
        assert proto.POLL_COMMAND in again.commands

    rowed(pulley, scenario)


def test_a_pulley_that_stays_silent_after_a_drop_is_started_after_all(pulley):
    async def scenario(source, got):
        await until(lambda: source.connected and got, "connected")
        pulley.silent = True
        pulley.clients[0].drop()
        await until(
            lambda: len(pulley.clients) == 2 and proto.INIT_COMMAND in pulley.clients[1].commands, "an init"
        )

    rowed(pulley, scenario)


def test_a_connection_that_fails_is_tried_again(pulley, caplog):
    pulley.refuse = 2

    async def scenario(source, got):
        await until(lambda: source.connected and got, "connected")
        assert len(pulley.clients) == 3

    rowed(pulley, scenario)
    assert "TimeoutError" in caplog.text  # an error without words is named


def test_a_false_disconnect_is_ignored(pulley):
    """BlueZ said so on a cold boot, with the link still up."""

    async def scenario(source, got):
        await until(lambda: source.connected and got, "connected")
        pulley.clients[0].dropped(None)
        await asyncio.sleep(0.15)
        assert source.connected and len(pulley.clients) == 1

    rowed(pulley, scenario)


def test_an_idle_pulley_may_switch_off_and_is_looked_for_again(pulley):
    idle = [0.0]

    async def scenario(source, got):
        await until(lambda: source.connected and got, "connected")
        await asyncio.sleep(0.2)
        assert source.connected  # someone rows
        idle[0] = 999.0
        await until(lambda: source.resting, "a rest")
        assert not pulley.clients[0].is_connected
        idle[0] = 0.0
        await until(lambda: source.connected and not source.resting, "back after the rest")

    rowed(pulley, scenario, rest_after_s=0.05, idle_s=lambda: idle[0])


def test_the_copy_gets_the_pulleys_layout_and_all_it_says(pulley):
    bridge, to_app, attached = PulleyBridge(), [], [False]
    bridge.to_app = lambda handle, data: to_app.append((handle, data))
    bridge.app_attached = lambda: attached[0]
    idle = [0.0]

    async def scenario(source, got):
        await until(lambda: source.connected and got, "connected")
        client, layout = pulley.clients[0], bridge.snapshot
        assert (layout.address, layout.name, layout.manufacturer_data) == (ADDRESS, "SmartRow", {1: b"x"})
        table = [(c.handle, c.value) for s in layout.services for c in s.characteristics]
        assert table == [(0x0E, b""), (0x10, b"SR"), (0x14, b""), (0x21, b"SR"), (0x23, b"")]
        assert set(client.subscribed) == {0x10, 0x14}  # all that can speak, but not Bluetooth's own
        client.subscribed[0x14](EXTRA, bytearray(b"!"))
        assert to_app[0] == (0x10, STREAM) and to_app[-1] == (0x14, b"!")

        await until(lambda: proto.INIT_COMMAND in client.commands, "its own start")
        attached[0] = True  # the SmartRow app: what it writes goes on as it came
        idle[0] = 999.0
        bridge.from_app(0x0E, b"\rV@\r")
        bridge.from_app(0x14, b"ab")
        await until(lambda: (0x14, b"ab", True) in client.written, "the app's writes")
        theirs = [w for w in client.written if w[0] in (0x0E, 0x14)]
        assert theirs == [(0x0E, b"\rV@\r", False), (0x14, b"ab", True)]
        await asyncio.sleep(0.2)
        assert source.connected  # never let go of it while the app is there

        attached[0], idle[0] = False, 0.0
        client.drop()
        await until(lambda: len(pulley.clients) == 2 and source.connected, "connected again")
        assert bridge.snapshot is layout  # an iPhone remembers the layout

    rowed(pulley, scenario, bridge=bridge, rest_after_s=0.05, idle_s=lambda: idle[0])


def test_a_write_or_a_goodbye_that_fails_stops_nothing(pulley, monkeypatch, caplog):
    async def refuse(*_a, **_kw):
        raise OSError("busy")

    async def scenario(source, got):
        await until(lambda: source.connected and got, "connected")
        client = pulley.clients[0]
        with monkeypatch.context() as broken:
            broken.setattr(client, "write_gatt_char", refuse)
            await until(lambda: "Write to the pulley failed: OSError: busy" in caplog.text, "said")
        client.written.clear()
        await until(lambda: client.written, "the next write")
        with monkeypatch.context() as broken:
            broken.setattr(client, "disconnect", refuse)
            source.rest_after_s, source.idle_s = 0.01, lambda: 999.0
            await until(lambda: source.resting, "a rest")
        assert "Disconnecting from the pulley failed" in caplog.text
        client.is_connected = False

    rowed(pulley, scenario)

import asyncio
from typing import ClassVar

import pytest

from oarlink.radio import Adapter, pick, resolve

BUILTIN = Adapter("hci0", 0, "B8:27:EB:00:00:01", usb=False)
DONGLE = Adapter("hci1", 1, "A8:29:DC:00:00:03", usb=True)
DONGLE2 = Adapter("hci2", 2, "50:91:E3:00:11:22", usb=True)  # a lower MAC than DONGLE


def test_roles_by_bus_whatever_the_numbers():
    swapped = [Adapter("hci0", 0, DONGLE.mac, True), Adapter("hci1", 1, BUILTIN.mac, False)]
    c, p = resolve(swapped)
    assert (c.mac, p.mac) == (BUILTIN.mac, DONGLE.mac)


def test_explicit_name_and_mac():
    assert pick("p", [BUILTIN, DONGLE], "hci0", None, want_usb=True) is BUILTIN
    assert pick("p", [BUILTIN, DONGLE], None, DONGLE.mac.lower(), want_usb=False) is DONGLE


def test_missing_dongle_and_same_chip_are_errors():
    with pytest.raises(RuntimeError, match="USB dongle"):
        resolve([BUILTIN])
    with pytest.raises(RuntimeError, match="both"):
        resolve([BUILTIN, DONGLE], central="hci1", peripheral="hci1")


# ---------------------------------------------------------------- SmartRow source without a radio

pytest.importorskip("bleak")

from oarlink.metrics import Sample  # noqa: E402
from oarlink.protocols import smartrow as proto  # noqa: E402
from oarlink.sources.smartrow_ble import SmartRowSource  # noqa: E402


def drain(q):
    out = b""
    while not q.empty():
        out += q.get_nowait()
    return out


def test_v3_handshake_and_data():
    async def go():
        src = SmartRowSource("hci0")
        got = []
        src._notified(got.append, None, bytearray(b"\rSmartRow 'V3.10'\r"))
        assert drain(src._writes) == proto.CHALLENGE_REQUEST
        src._notified(got.append, None, bytearray(b"\rKEYLOCK=CBFF31C4\r"))
        assert drain(src._writes) == b"\rca63\r"  # sent one byte per write
        src._notified(got.append, None, bytearray(b"c@@@BF  0  441F4\r"))
        return src, got

    src, got = asyncio.run(go())
    assert any(isinstance(m, Sample) for m in got) and src.packets == 3


def test_init_only_at_the_first_connection():
    async def go():
        src = SmartRowSource("hci0")
        src._start_streaming(first=True)
        first = drain(src._writes)
        src._start_streaming(first=not src._initialised_once)
        return first, drain(src._writes)

    first, again = asyncio.run(go())
    assert first == proto.INIT_COMMAND and again == b""


def test_own_devices_are_skipped():
    from types import SimpleNamespace

    src = SmartRowSource("hci0", exclude_addresses=("F2:C0:57:00:00:10",))
    adv = SimpleNamespace(service_uuids=[proto.SERVICE_UUID])
    assert not src._matches(SimpleNamespace(address="f2:c0:57:00:00:10"), adv)
    assert src._matches(SimpleNamespace(address="F9:FA:97:00:00:01"), adv)


def test_radio_plans():
    from oarlink.radio import plan

    assert plan([BUILTIN, DONGLE]) == plan([DONGLE, BUILTIN])
    two = plan([BUILTIN, DONGLE])
    assert (two.central, two.peripheral, two.one_radio) == (BUILTIN, DONGLE, False)
    one = plan([BUILTIN])
    assert (one.central, one.peripheral, one.one_radio) == (None, BUILTIN, True)
    assert plan([]).peripheral is None
    pinned = plan([BUILTIN, DONGLE], central=DONGLE.mac.lower(), peripheral="hci0")
    assert (pinned.central, pinned.peripheral) == (DONGLE, BUILTIN)
    with pytest.raises(RuntimeError):
        plan([BUILTIN, DONGLE], central="hci0", peripheral="hci0")
    with pytest.raises(RuntimeError):
        plan([BUILTIN], peripheral="hci7")


def test_a_second_dongle_takes_the_cycling_profiles():
    from oarlink.radio import Adapter, plan

    p = plan([BUILTIN, DONGLE, DONGLE2])
    # the dongles in MAC order, whatever their hciN: the same roles after a reboot
    assert (p.central, p.peripheral, p.second) == (BUILTIN, DONGLE2, DONGLE)
    moved = [BUILTIN, Adapter("hci2", 2, DONGLE.mac, usb=True), Adapter("hci1", 1, DONGLE2.mac, usb=True)]
    assert (plan(moved).peripheral.mac, plan(moved).second.mac) == (DONGLE2.mac, DONGLE.mac)
    assert p.peripherals == [DONGLE2, DONGLE]
    assert plan([BUILTIN, DONGLE]).second is None
    assert plan([BUILTIN, DONGLE, DONGLE2], second="off").second is None
    pinned = plan([BUILTIN, DONGLE, DONGLE2], peripheral=DONGLE.mac, second="hci2")
    assert (pinned.peripheral, pinned.second) == (DONGLE, DONGLE2)
    with pytest.raises(RuntimeError):
        plan([BUILTIN, DONGLE, DONGLE2], peripheral="hci1", second="hci1")
    # a known good dongle (UB500) comes before an unknown one, whatever the MACs
    cheap = Adapter("hci1", 1, "00:1A:7D:DA:71:15", usb=True, usb_id="0a12:0001")
    ub500 = Adapter("hci2", 2, DONGLE.mac, usb=True, usb_id="2357:0604")
    assert (plan([BUILTIN, cheap, ub500]).peripheral, plan([BUILTIN, cheap, ub500]).second) == (ub500, cheap)
    # without a built-in radio: two dongles serve the apps; the rower must be an S4
    two = plan([DONGLE, DONGLE2])
    assert (two.central, two.peripheral, two.second, two.one_radio) == (None, DONGLE2, DONGLE, True)


def test_with_the_smartrow_app_attached_the_app_drives_the_pulley():
    from types import SimpleNamespace

    from oarlink.pulley import PulleyBridge

    async def go():
        bridge = PulleyBridge()
        to_app = []
        bridge.to_app = lambda handle, data: to_app.append((handle, data))
        attached = [True]
        bridge.app_attached = lambda: attached[0]
        src = SmartRowSource("hci0", bridge=bridge)
        char = SimpleNamespace(handle=0x10)
        src._notified(lambda m: None, char, bytearray(b"\rKEYLOCK=CBFF31C4\r"))
        src._start_streaming(first=True)
        quiet = drain(src._writes)  # no answer, no init: the app does that
        bridge.from_app(0x0E, b"\rca63\r")  # the app's answer goes to the pulley as it came
        forwarded = src._writes.get_nowait()
        attached[0] = False
        src._notified(lambda m: None, char, bytearray(b"\rKEYLOCK=CBFF31C4\r"))
        return quiet, forwarded, drain(src._writes), to_app, src._initialised_once

    quiet, forwarded, answer, to_app, initialised = asyncio.run(go())
    assert quiet == b"" and initialised
    assert (forwarded.handle, forwarded.data) == (0x0E, b"\rca63\r")
    assert answer == b"\rca63\r"  # the app let go: Oarlink answers again
    assert [h for h, _ in to_app] == [0x10, 0x10]


def test_the_stream_goes_on_when_the_app_polls_too_seldom():
    """24 Dec 2026: Rower.IQ polls every 4 to 7 s, and the pulley streams for 2.4 s after a poll."""
    from oarlink.pulley import PulleyBridge

    async def go():
        bridge = PulleyBridge()
        attached = [True]
        bridge.app_attached = lambda: attached[0]
        src = SmartRowSource("hci0", bridge=bridge)
        now = asyncio.get_running_loop().time
        seen = [src._may_poll(now() + 9)]  # the app has not started the stream: not Oarlink's to do
        bridge.from_app(0x0E, b"\rV@\r")
        seen.append(src._may_poll(now() + 9))
        bridge.from_app(0x0E, b"$")
        seen += [src._may_poll(now() + 0.5), src._may_poll(now() + 1.1)]
        attached[0] = False
        seen.append(src._may_poll(now()))
        attached[0] = True  # the next app
        seen.append(src._may_poll(now() + 9))
        return seen

    assert asyncio.run(go()) == [False, False, False, True, True, False]


def test_a_power_handle_is_no_pulley(monkeypatch):
    """It has the pulley's service and answers "SR-HANDLE V8.05": say so, and look on without it."""
    from types import SimpleNamespace

    from oarlink.sources import smartrow_ble

    address = "E1:00:00:00:00:01"

    class Client:
        address = "E1:00:00:00:00:01"
        is_connected = True
        services: ClassVar = []

        async def start_notify(self, _char, callback):
            callback(None, bytearray(b"\rSR-HANDLE V8.05\r"))

        async def write_gatt_char(self, *_a, **_k): ...

        async def disconnect(self):
            self.is_connected = False

    async def go():
        src = SmartRowSource("hci0")
        src.found_by_itself = True

        async def scan():
            return SimpleNamespace(address=address), SimpleNamespace()

        async def connect(_device):
            src._client = Client()
            return src._client

        monkeypatch.setattr(src, "_scan", scan)
        monkeypatch.setattr(src, "_connect", connect)
        with pytest.raises(smartrow_ble.PowerHandle):
            await asyncio.wait_for(src.run(lambda _m: None), 5)
        return src

    src = asyncio.run(go())
    assert "Power Handle" in src.problem and address in src.exclude_addresses and not src.connected

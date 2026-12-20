"""ANT+ outputs and strap on a fake openant node (no stick needed)."""

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("openant")

from oarlink.antstick import AntStick
from oarlink.metrics import Capabilities, Metrics, SessionState
from oarlink.outputs.ant import AntOutput
from oarlink.sources.heartrate_ant import AntHeartRateStrap


class FakeChannel:
    def __init__(self, node, ctype):
        self.node, self.ctype, self.sent, self.id_ = node, ctype, [], None
        self.id = len(node.channels)
        self.on_broadcast_tx_data = self.on_broadcast_data = None

    def set_id(self, number, dtype, trans):
        self.id_ = (number, dtype, trans)

    def enable_extended_messages(self, _on): ...
    def set_period(self, period):
        self.period = period

    def set_rf_freq(self, freq):
        self.freq = freq

    def set_search_timeout(self, _t): ...
    def open(self):
        self.opened = getattr(self, "opened", 0) + 1
        self.is_open = True

    def close(self):
        self.is_open = False

    def send_broadcast_data(self, payload):
        self.sent.append(list(payload))


class FakeNode:
    def __init__(self, fail_first=0):
        self.channels, self.key_calls, self.fail_first, self.stopped = [], 0, fail_first, False

    def set_network_key(self, _n, _k):
        self.key_calls += 1
        if self.key_calls <= self.fail_first:
            raise TimeoutError("Timed out while waiting for message")

    def new_channel(self, ctype, _net=0, _ext=None):
        ch = FakeChannel(self, ctype)
        self.channels.append(ch)
        return ch

    def remove_channel(self, ch):
        self.channels.remove(ch)

    def start(self): ...
    def stop(self):
        self.stopped = True


def metrics(**kw):
    base = dict(
        time=0.0,
        state=SessionState.ROWING,
        capabilities=Capabilities(),
        strokes=12,
        stroke_rate_spm=24.0,
        power_w=150.0,
        distance_m=100,
        elapsed_s=30,
    )
    base.update(kw)
    return Metrics(**base)


def test_stick_open_retries_a_timeout(monkeypatch):
    monkeypatch.setattr("oarlink.antstick.OPEN_RETRY_S", 0)
    nodes = []

    def factory():
        node = FakeNode(fail_first=1 if not nodes else 0)
        nodes.append(node)
        return node

    stick = AntStick(node_factory=factory)
    stick.open()
    assert len(nodes) == 2 and nodes[0].stopped and stick.node is nodes[1]


def test_stick_open_gives_up(monkeypatch):
    monkeypatch.setattr("oarlink.antstick.OPEN_RETRY_S", 0)
    stick = AntStick(node_factory=lambda: FakeNode(fail_first=99))
    with pytest.raises(RuntimeError, match="no usable ANT"):
        stick.open()


def test_fe_c_and_heart_rate_channels():
    node = FakeNode()
    stick = AntStick(node_factory=lambda: node)
    stick.open()
    out = AntOutput(stick, device_number=17305)
    asyncio.run(out.start())
    assert len(node.channels) == 1  # no heart rate yet: no HRM channel on the air
    out.update(metrics(heart_rate_bpm=130, heart_rate_source="ble_strap"))
    fe_ch, hrm_ch = node.channels
    assert fe_ch.id_ == (17305, 17, 5) and fe_ch.period == 8192 and fe_ch.freq == 57
    assert hrm_ch.id_ == (17306, 120, 5) and hrm_ch.period == 8070

    for _ in range(6):
        fe_ch.on_broadcast_tx_data(None)
        hrm_ch.on_broadcast_tx_data(None)
    pages = [p[0] for p in fe_ch.sent]
    assert pages[0] == 80  # openant's common page first
    assert {16, 22} <= set(pages)
    page22 = next(p for p in fe_ch.sent if p[0] == 22)
    assert page22[3:7] == [12, 24, 150, 0]
    assert any(p[7] == 130 for p in hrm_ch.sent)


def test_no_second_copy_of_an_ant_strap():
    # An open HRM channel stays on the air with nothing to say, and a receiver that takes the first
    # monitor it hears (the S4's) then shows no heart rate: with an ANT+ strap the channel stays shut.
    node = FakeNode()
    stick = AntStick(node_factory=lambda: node)
    stick.open()
    out = AntOutput(stick, device_number=1)
    asyncio.run(out.start())
    out.update(metrics(heart_rate_bpm=130, heart_rate_source="ant_strap"))
    out.update(metrics(heart_rate_bpm=None))
    assert len(node.channels) == 1 and out.hrm is None


def test_heart_rate_monitor_closes_when_an_ant_strap_takes_over():
    node = FakeNode()
    stick = AntStick(node_factory=lambda: node)
    stick.open()
    now = [0.0]
    out = AntOutput(stick, device_number=1, clock=lambda: now[0])
    asyncio.run(out.start())
    out.update(metrics(heart_rate_bpm=120, heart_rate_source="rower"))
    hrm_ch = node.channels[1]
    assert out.hrm_on and hrm_ch.is_open and hrm_ch.id_ == (2, 120, 5)
    now[0] = 5.0
    out.update(metrics(heart_rate_bpm=121, heart_rate_source="ant_strap"))
    assert out.hrm_on  # a short change of source does not switch it off at once
    now[0] = 16.0
    out.update(metrics(heart_rate_bpm=121, heart_rate_source="ant_strap"))
    assert not out.hrm_on and not hrm_ch.is_open
    now[0] = 20.0
    out.update(metrics(heart_rate_bpm=119, heart_rate_source="ble_strap"))
    # the same channel opened again, not a new one
    assert out.hrm_on and hrm_ch.is_open and hrm_ch.opened == 2 and len(node.channels) == 2


def test_ant_strap_hands_readings_to_the_loop():
    node = FakeNode()
    stick = AntStick(node_factory=lambda: node)
    stick.open()
    got = []

    async def go():
        strap = AntHeartRateStrap(stick, lambda bpm, t, src: got.append((bpm, src)))
        strap.start()
        strap._on_data(4, "heart_rate", SimpleNamespace(heart_rate=128))
        strap._on_data(4, "heart_rate", SimpleNamespace(heart_rate=0))
        await asyncio.sleep(0)
        return strap

    strap = asyncio.run(go())
    assert got == [(128, "ant_strap")] and strap.readings == 1
    assert node.channels[0].id_[1] == 120

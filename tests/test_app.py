"""The whole chain without radios: a replayed capture through App to a recording output."""

import asyncio

from captures import COMMODULE, SMARTROW_SNIFF2

from oarlink import status
from oarlink.app import App
from oarlink.metrics import Metrics, SessionState
from oarlink.protocols.ftms import Command
from oarlink.sources.replay import ReplaySource


class Recorder:
    name = "recorder"

    def __init__(self):
        self.updates: list[Metrics] = []
        self.started = self.stopped = False

    async def start(self):
        self.started = True

    def update(self, metrics):
        self.updates.append(metrics)

    async def stop(self):
        self.stopped = True


class Broken(Recorder):
    name = "broken"

    def update(self, metrics):
        raise RuntimeError("app gone")


def run_replay(path, kind, tmp_path, reset_at=None):
    source = ReplaySource(kind, path, speed=1e6, capture_time=True)
    rec = Recorder()
    app = App(source, [Broken(), rec], status_path=tmp_path / "status.json", tick_s=3600)
    if reset_at is not None:
        orig = app.emit

        def emit(msg):
            if app.latest is not None and app.latest.time < reset_at <= msg.time:
                app.handle_command(Command.RESET)
            orig(msg)

        source_run = source.run
        source.run = lambda _emit: source_run(emit)
    asyncio.run(app.run())
    return app, rec


def test_smartrow_replay_through_the_app(tmp_path):
    _app, rec = run_replay(SMARTROW_SNIFF2, "smartrow", tmp_path)
    assert rec.started and rec.stopped  # the broken output did not stop the chain
    last = rec.updates[-1]
    assert (last.distance_m, last.strokes) == (472, 44)
    assert sum(m.stroke_complete for m in rec.updates) == 43
    data = status.read(tmp_path / "status.json")
    assert data is not None and data["metrics"]["strokes"] == 44
    assert data["source"]["name"] == "replay:smartrow_sniff2.log"


def test_commodule_replay_through_the_app(tmp_path):
    _, rec = run_replay(COMMODULE, "ftms", tmp_path)
    last = rec.updates[-1]
    assert (last.distance_m, last.strokes, last.elapsed_s) == (319, 29, 126)
    assert last.power_w is not None  # learned from the rower's flags


def test_reset_from_an_app_mid_session(tmp_path):
    _app, rec = run_replay(SMARTROW_SNIFF2, "smartrow", tmp_path, reset_at=60)
    resets = [m for m in rec.updates if m.state is SessionState.WAITING and m.distance_m == 0]
    assert resets
    assert 0 < rec.updates[-1].distance_m < 472


def test_outputs_that_share_a_name_list_all_their_devices(tmp_path):
    class Ble(Recorder):
        name = "ble"

        def __init__(self, *labels):
            super().__init__()
            self.labels = labels

        def status(self):
            return {"sets": True, "devices": [{"label": label} for label in self.labels]}

    source = ReplaySource("smartrow", SMARTROW_SNIFF2, speed=1e6)
    app = App(source, [Ble("FTMS rower", "PM5"), Ble("CPS", "CSC")], tick_s=3600)
    devices = app.status_dict()["outputs"]["ble"]["devices"]
    assert [d["label"] for d in devices] == ["FTMS rower", "PM5", "CPS", "CSC"]

"""Reading a PM5: Oarlink's own PM5 (which ErgData and ErgZone take as one) is written, and read
back; the layouts are the interface definition's, so a real PM5 reads the same way."""

import datetime as dt

import pytest

from oarlink.metrics import Average, Capabilities, Counter, Live, Metrics, Sample, SessionState, StrokeEvent
from oarlink.metrics import StrokePhase as P
from oarlink.protocols import pm5_reader, pm5_workout
from oarlink.protocols.pm5 import Char, force_curve
from oarlink.protocols.pm5_reader import ForceCurve, Pm5Decoder

WHEN = dt.datetime(2026, 12, 20, 18, 0)
CAPS = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W, Live.STROKE_LENGTH_CM}),
    stroke_phases=True,
    force_curve=True,
)
CURVE = (100, 250, 400, 450, 420, 380, 300, 200, 120, 60, 30)


def m(t, strokes, distance, state=SessionState.ROWING, **kw):
    return Metrics(
        time=t,
        state=state,
        capabilities=CAPS,
        distance_m=distance,
        strokes=strokes,
        elapsed_s=t,
        energy_kcal=distance / 20,
        stroke_rate_spm=24.0,
        pace_s_per_500m=125.0,
        power_w=180.0,
        stroke_length_cm=140.0,
        heart_rate_bpm=131,
        **kw,
    )


def messages(multiplexed):
    """A PM5's notifications over three strokes, as (characteristic, data)."""
    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
    out = []

    def take(msgs):
        for msg in msgs:
            if multiplexed and msg.mux is not None:
                out.append((Char.MULTIPLEXED, msg.mux))
            elif not multiplexed and msg.direct is not None:
                out.append((msg.char, msg.direct))

    take(t.update(m(10.0, 0, 0.0, SessionState.WAITING)))
    for i in range(1, 4):
        start = 10.0 + 2.5 * i
        take(t.update(m(start - 1.5, i, 10.0 * i - 10, drive_start=True)))
        take(t.status())
        take(t.update(m(start - 0.7, i, 10.0 * i, recovery_start=True)))
        take(t.status())
        take(t.update(m(start, i, 10.0 * i, stroke_complete=True, force_curve_n=CURVE, work_j=550.0)))
        if multiplexed:
            out.extend((Char.MULTIPLEXED, chunk) for chunk in force_curve(CURVE, multiplexed=True))
        else:
            out.extend((Char.FORCE_CURVE, chunk) for chunk in force_curve(CURVE, multiplexed=False))
        take(t.status())
    return out


@pytest.mark.parametrize("multiplexed", [False, True])
def test_a_pm5_read_back(multiplexed):
    decoder = Pm5Decoder()
    got = []
    for i, (char, data) in enumerate(messages(multiplexed)):
        got.extend(decoder.feed(char, data, float(i)))
    samples = [g for g in got if isinstance(g, Sample)]
    events = [g for g in got if isinstance(g, StrokeEvent)]

    def last(kind, key):
        return [getattr(s, kind)[key] for s in samples if key in getattr(s, kind)][-1]

    assert last("counters", Counter.STROKES) == 3
    assert last("counters", Counter.DISTANCE_M) == pytest.approx(30.0)
    assert last("counters", Counter.ELAPSED_S) > 0
    assert last("counters", Counter.ENERGY_KCAL) == pytest.approx(30 / 20, abs=1)
    assert last("live", Live.STROKE_RATE_SPM) == 24
    assert last("live", Live.PACE_S_PER_500M) == pytest.approx(125.0)
    assert last("live", Live.POWER_W) == 180
    assert last("live", Live.STROKE_LENGTH_CM) == pytest.approx(140.0)
    assert [s.heart_rate_bpm for s in samples if s.heart_rate_bpm][-1] == 131
    phases = [e.phase for e in events]
    assert phases.count(P.DRIVE_START) >= 2 and phases.count(P.RECOVERY_START) >= 2
    complete = [e for e in events if e.phase is P.STROKE_COMPLETE]
    assert len(complete) == 3
    assert complete[-1].force_curve_n == pytest.approx(CURVE, abs=3)  # through whole lbs
    assert complete[-1].work_j == pytest.approx(550.0)
    if not multiplexed:
        assert any(Average.AVG_POWER_W in s.averages for s in samples)


def test_force_curve_waits_for_all_chunks_and_drops_a_broken_one():
    chunks = force_curve(CURVE, multiplexed=False)
    assert len(chunks) == 2
    fc = ForceCurve()
    assert fc.feed(chunks[0]) is None
    assert fc.feed(chunks[1]) == pytest.approx(CURVE, abs=3)
    assert fc.feed(chunks[1]) is None  # a chunk out of order: ignored
    fc2 = ForceCurve()
    assert fc2.feed(chunks[1]) is None  # its start was missed
    assert fc2.feed(chunks[0]) is None
    assert fc2.feed(chunks[1]) is not None


def test_short_or_unknown_messages_are_ignored():
    d = Pm5Decoder()
    assert d.feed(Char.GENERAL_STATUS, b"\x00" * 5, 0.0) == []
    assert d.feed(Char.STROKE_DATA, b"\x00" * 10, 0.0) == []
    assert d.feed(Char.MULTIPLEXED, b"", 0.0) == []
    assert d.feed(Char.LOGGED_WORKOUT, b"\x00" * 20, 0.0) == []
    assert pm5_reader.additional_status(bytes(17)).heart_rate_bpm is None  # 0: no heart rate


def test_the_ble_source_sets_the_rate_and_subscribes():
    import asyncio
    from types import SimpleNamespace

    from oarlink.protocols import pm5
    from oarlink.sources.pm5_ble import SUBSCRIBE, Pm5Source, is_pm5

    adv = SimpleNamespace(service_uuids=[pm5.uuid(Char.DISCOVERY_SERVICE)], local_name=None)
    assert is_pm5(SimpleNamespace(name=None), adv)
    assert is_pm5(SimpleNamespace(name=None), SimpleNamespace(service_uuids=[], local_name="PM5 431234567"))
    assert not is_pm5(
        SimpleNamespace(name="Oarlink"), SimpleNamespace(service_uuids=[], local_name="Oarlink")
    )

    class Client:
        def __init__(self):
            self.written, self.notify = [], {}

        async def read_gatt_char(self, uuid):
            return {pm5.uuid(Char.MODEL): b"PM5", pm5.uuid(Char.SERIAL): b"431234567"}.get(uuid, b"")

        async def write_gatt_char(self, uuid, data, response):
            self.written.append((uuid, bytes(data)))

        async def start_notify(self, uuid, callback):
            self.notify[uuid] = callback

    got = []

    async def main():
        source = Pm5Source("hci0")
        client = Client()
        await source.subscribe(client, got.append)
        assert client.written == [(pm5.uuid(Char.SAMPLE_RATE), bytes([3]))]
        assert set(client.notify) == {pm5.uuid(c) for c in SUBSCRIBE}
        status = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
        status.update(m(10.0, 0, 0.0, SessionState.WAITING))
        client.notify[pm5.uuid(Char.GENERAL_STATUS)](None, bytearray(status.general_status().direct))

    asyncio.run(main())
    assert any(isinstance(g, Sample) and Counter.ELAPSED_S in g.counters for g in got)

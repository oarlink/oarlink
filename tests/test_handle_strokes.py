"""The strokes a phone on the handle times: found in made-up rowing, the phone any way round, live."""

import asyncio
import math
import random
import statistics
from typing import ClassVar

import pytest

from oarlink import handle as handle_mod
from oarlink import session_views
from oarlink.handle import HandleSensor
from oarlink.handle_strokes import HandleStrokes
from oarlink.recording import Recorder
from oarlink.settings import from_dict

DRIVE, RECOVERY = 1.1, 2.0


def rowing(strokes, way=(0.5, -0.3, 0.81), hz=60, start=100.0, drive=DRIVE, recovery=RECOVERY, noise=0.3):
    """(t, ax, ay, az) of a handle going 1.4 m out and back, each way as half a sine of speed."""
    rnd = random.Random(1)
    size = math.sqrt(sum(w * w for w in way))
    out = []
    period = drive + recovery
    for i in range(int(strokes * period * hz)):
        t = i / hz
        at = t % period
        if at < drive:
            a = 1.4 * math.pi**2 / (2 * drive**2) * math.cos(math.pi * at / drive)
        else:
            a = -1.4 * math.pi**2 / (2 * recovery**2) * math.cos(math.pi * (at - drive) / recovery)
        out.append((start + t, *(a * w / size + rnd.gauss(0, noise) + 0.1 for w in way)))
    return out


def timed(samples):
    h = HandleStrokes()
    return [s for x in samples for s in h.add(*x)]


@pytest.mark.parametrize("way", [(1, 0, 0), (-1, 0, 0), (0, 0, 1), (0.5, -0.3, 0.81), (-0.5, 0.3, -0.81)])
@pytest.mark.parametrize("hz", [60, 100])
def test_strokes_any_way_round(way, hz):
    found = timed(rowing(20, way, hz))
    assert len(found) >= 14  # it learns the direction first, and a stroke needs the one after it
    late = found[3:]
    assert all(s.drive_s == pytest.approx(DRIVE, abs=0.12) for s in late)
    assert all(s.recovery_s == pytest.approx(RECOVERY, abs=0.12) for s in late)
    assert all((s.catch - 100.0 + 0.5) % (DRIVE + RECOVERY) < 1.0 for s in late)  # at the real catch


def test_no_strokes_in_a_phone_that_lies_still_or_is_carried():
    rnd = random.Random(2)
    assert not timed([(i / 60, *(rnd.gauss(0, 0.05) for _ in range(3))) for i in range(3600)])
    carried = [(i / 60, *(rnd.gauss(0, 1.5) for _ in range(3))) for i in range(3600)]
    assert len(timed(carried)) <= 2


@pytest.mark.parametrize("still_s", [0, 5])
def test_strapping_the_phone_on_hides_no_strokes(still_s):
    """Hard swings before the row counted as the usual speed of a drive, so slower strokes were passed
    over for as long as the row lasted."""
    row = rowing(20)
    for seed in range(8):
        rnd = random.Random(seed)
        waves = [
            [(rnd.uniform(0.3, 2.2), rnd.uniform(0, 6.3), rnd.gauss(0, 6)) for _ in range(5)]
            for _ in range(3)
        ]
        swung = [
            (i / 60, *(sum(a * math.sin(2 * math.pi * f * i / 60 + p) for f, p, a in w) for w in waves))
            for i in range(1200)
        ]
        rest = [(20 + i / 60, 0.1, 0.1, 0.1) for i in range(60 * still_s)]
        begin = 20 + still_s
        found = timed(swung + rest + [(t - 100 + begin, *xyz) for t, *xyz in row])
        good = [s for s in found if s.catch > begin and s.drive_s == pytest.approx(DRIVE, abs=0.15)]
        assert len(good) >= 9, (seed, len(good))


def test_a_pause_is_no_stroke():
    first = rowing(10)
    end = first[-1][0]
    still = [(end + i / 60, 0.1, 0.1, 0.1) for i in range(1, 600)]
    again = rowing(10, start=still[-1][0] + 1 / 60)
    found = timed(first + still + again)
    assert all(s.next_catch - s.catch < 4 for s in found)
    assert any(s.catch > again[0][0] for s in found)


def test_a_gap_starts_again():
    first = rowing(10)
    found = timed(first + rowing(10, start=first[-1][0] + 5))
    assert found and all(s.next_catch - s.catch < 4 for s in found)


# ------------------------------------------------------------------ the sensor


def feed(sensor, samples, step=12):
    for i in range(0, len(samples), step):
        part = [list(s) for s in samples[i : i + step]]
        now = part[-1][0]
        sensor.add_browser(now, part, received_wall=now, received_mono=now)


def test_the_live_bar_and_the_sessions_figures():
    h = HandleSensor()
    samples = rowing(25)
    feed(h, samples)
    end = samples[-1][0]
    bar = h.rhythm(end)
    assert bar["source"] == "phone"
    assert bar["drive_s"] == pytest.approx(DRIVE, abs=0.1) and bar["ratio"] == pytest.approx(1.8, abs=0.25)
    assert 1.5 < bar["aim"] < 2.6
    assert h.rhythm(end + 20) is None  # you stopped
    whole = h.summary(samples[0][0], end)
    assert whole["strokes"] >= 19 and whole["spm"] == pytest.approx(19.4, abs=0.5)
    assert h.summary(end + 100, end + 200) is None


def seat_of(factor, start=100.0):
    """A seat that goes `factor` times as far as the handle in each drive, 45 cm at most."""

    def window(a, b):
        out = []
        for k in range(int(a * 100), int(b * 100) + 1):
            at = (k / 100 - start) % (DRIVE + RECOVERY)
            gone = 70 * (1 - math.cos(math.pi * at / DRIVE)) if at < DRIVE else 0.0
            out.append((k / 100, 60.0 - min(45.0, gone * factor)))
        return out

    return window


@pytest.mark.parametrize("factor", [0.8, 1.2])
def test_the_rowing_style_factor(factor):
    h = HandleSensor()
    h.seat = seat_of(factor)
    samples = rowing(40)
    feed(h, samples)
    got = h.summary(samples[0][0], samples[-1][0])
    assert got["style_pct"] == pytest.approx(factor * 100, abs=8) and got["style_strokes"] >= 30
    assert statistics.median(s.length_cm for s in h.strokes) == pytest.approx(140, abs=5)
    # without a seat sensor, or with one that sends nothing, there is none
    for seat in (None, lambda a, b: []):
        h = HandleSensor()
        h.seat = seat
        feed(h, samples)
        assert "style_pct" not in h.summary(samples[0][0], samples[-1][0])


def test_the_other_route_takes_over():
    h = HandleSensor()
    first = rowing(8)
    feed(h, first)
    n, t0 = len(h.strokes), first[-1][0] + 3
    for s in rowing(12, start=t0):
        h.add_phyphox([s[0] - t0], ([s[1]], [s[2]], [s[3]]), received_mono=s[0])
    assert len(h.strokes) > n + 5


def test_phyphox_paused_and_started_again():
    """Its clock counts only while it measures: after a pause the samples were up to 30 s early
    (24 Dec 2026)."""
    h = HandleSensor()

    def poll(t, mono):
        h.add_phyphox([t], ([1.0], [0.0], [0.0]), received_mono=mono)

    for i in range(20):
        poll(i * 0.1, 50.0 + i * 0.1)
    for i in range(20, 40):  # 12 s later on the Pi, 0.1 s later in phyphox
        poll(i * 0.1, 62.0 + i * 0.1)
    assert h.since(0)[-1][1] == pytest.approx(62.0 + 3.9)
    late = [r[1] for r in h.since(0) if r[0] > 20]
    assert sum(t < 60 for t in late) <= 3  # the first polls, until it is sure
    # one slow answer is no pause
    poll(4.0, 66.0 + 0.9)
    assert h.since(0)[-1][1] == pytest.approx(66.0)


def test_phyphox_cleared_or_paused_is_told_by_itself():
    """Polls a made-up phyphox: measuring, paused, and its data cleared (it counts from 0 again)."""
    answers = [
        ("a", True, [0.0, 0.1]),
        ("a", False, []),
        ("a", True, [0.2]),
        ("b", True, []),
        ("b", True, [0.0, 0.1]),
    ]
    asked = []

    class Answer:
        def __init__(self, data):
            self.data = data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def __await__(self):
            async def done():
                return self

            return done().__await__()

        async def json(self, content_type=None):
            return self.data

    class Http:
        buffers: ClassVar = [{"name": n} for n in ("acc_time", "accX", "accY", "accZ")]

        def get(self, url, timeout=None):
            if "/get?" not in url:
                return Answer({"buffers": self.buffers})
            asked.append(url.split("acc_time=")[1].split("&")[0])
            if not answers:
                raise OSError("gone")
            session, measuring, ts = answers.pop(0)
            buf = {n: {"buffer": [1.0] * len(ts)} for n in ("accX", "accY", "accZ")}
            return Answer(
                {
                    "buffer": {"acc_time": {"buffer": ts}, **buf},
                    "status": {"session": session, "measuring": measuring},
                }
            )

    h = HandleSensor()
    restarts = []
    h.phyphox_restarted = lambda: restarts.append(1)

    async def go():
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(handle_mod, "PHYPHOX_LOST_S", 0.3)
            await handle_mod.poll_phyphox(Http(), "http://phone", h)

    pytest.importorskip("aiohttp")
    asyncio.run(go())
    assert len(restarts) == 2  # after the pause, and after the clearing
    assert asked[4] == "-1.0"  # from the start again


def test_a_phone_that_stopped_is_told_apart_from_none(monkeypatch):
    h = HandleSensor()
    assert not h.status()["stopped"]
    clock = [1000.0]
    monkeypatch.setattr(handle_mod.time, "monotonic", lambda: clock[0])
    h.add_browser(1000.0, [[1000.0, 0, 0, 0]], 1000.0, 1000.0)
    assert h.status()["connected"] and not h.status()["stopped"]
    clock[0] += 30
    assert h.status()["stopped"] and not h.status()["connected"]
    clock[0] += 3600
    assert not h.status()["stopped"]


# ------------------------------------------------------------------ settings and the session


def test_it_no_longer_needs_the_raw_data():
    assert from_dict({"handle": {"enabled": True}}).handle.enabled


def test_saved_and_shown_with_the_session(tmp_path):
    figures = {
        "strokes": 40, "spm": 20.0, "drive_s": 1.1, "recovery_s": 1.9, "ratio": 1.73, "source": "phone",
    }  # fmt: skip
    asked = []
    rec = Recorder(tmp_path, phone_rhythm=lambda a, b: asked.append((a, b)) or figures)
    rec._first_stroke_time = 50.0
    assert rec._phone(120.0) == {"phone_rhythm": figures} and asked == [(50.0, 170.0)]
    record = {"id": "x", "started_at": 0, "ended_at": 120, "totals": {}, "phone_rhythm": figures}
    line = session_views.view(record)["findings"][-1]
    assert "phone on the handle, 40 strokes at 20 a minute" in line and "aim 1:2.2" in line
    # a rower or seat sensor that timed it goes first
    own = {**record, "coach": {"rhythm": {"easy": {"ratio": 2.0}}, "findings": ["x"]}}
    assert session_views.view(own)["findings"] == ["x"]
    both = {**own, "phone_rhythm": {**figures, "style_pct": 112}}
    assert [x[:27] for x in session_views.view(both)["findings"]] == ["x", "Rowing style factor 112 %: "]


# ------------------------------------------------------------------ the phone's own screen


def test_the_phone_shows_the_handle_and_the_seat_over_the_whole_stroke():
    h = HandleSensor()
    h.seat = seat_of(0.3)
    assert h.drawing() is None
    feed(h, rowing(12))
    got = h.drawing()
    drive = DRIVE / (DRIVE + RECOVERY)
    top = 1.4 * math.pi / (2 * DRIVE)  # half a sine over 1.4 m
    assert len(got["handle"]) == len(got["seat"]) == 61
    assert max(got["handle"]) == pytest.approx(top, abs=0.2)
    assert got["handle"].index(max(got["handle"])) / 60 == pytest.approx(drive / 2, abs=0.05)
    assert abs(got["handle"][0]) < 0.3 and abs(got["handle"][-1]) < 0.3  # it stands still at the catch
    assert min(got["handle"]) == pytest.approx(-1.4 * math.pi / (2 * RECOVERY), abs=0.2)
    seat = [v for v in got["seat"] if v is not None]
    assert max(seat) == pytest.approx(0.3 * top, abs=0.1)
    assert got["easy_handle"] is None and got["easy_seat"] is None  # nobody said it was Easy


def test_your_easy_stroke_is_there_after_a_few_and_stays_easy():
    easy = [True]
    h = HandleSensor()
    h.easy = lambda: easy[0]
    feed(h, rowing(15))
    kept = h.drawing()["easy_handle"]
    assert max(kept) == pytest.approx(2.0, abs=0.2) and h.drawing()["seat"] is None
    easy[0] = False  # a harder effort is drawn against it, and is no part of it
    feed(h, rowing(15, start=200.0, drive=0.8, recovery=1.6))
    got = h.drawing()
    assert got["easy_handle"] == kept and max(got["handle"]) > 2.5


def test_a_seat_that_is_heard_half_the_time_is_drawn_where_it_was():
    whole = seat_of(0.3)
    h = HandleSensor()
    h.seat = lambda a, b: [r for r in whole(a, b) if (r[0] - 100.0) % (DRIVE + RECOVERY) < 2.2]
    feed(h, rowing(12))
    seat = h.drawing()["seat"]
    assert seat[5] is not None and seat[55] is None
    h.seat = lambda a, b: [r for r in whole(a, b) if (r[0] - 100.0) % (DRIVE + RECOVERY) < 1.0]
    feed(h, rowing(12, start=200.0))
    assert h.drawing()["seat"] is None


def test_the_count_goes_on_when_the_oldest_strokes_are_let_go(monkeypatch):
    """The phone draws a stroke when the count has changed: at 10,000 it stood still for good."""
    monkeypatch.setattr(handle_mod, "STROKES_KEPT", 5)
    h = HandleSensor()
    feed(h, rowing(15))
    before = h.status()["strokes"]
    assert len(h.strokes) == 5 < before == h.timed
    feed(h, rowing(5, start=100.0 + 15 * (DRIVE + RECOVERY)))
    assert h.status()["strokes"] > before


def test_a_reading_that_is_no_number_does_not_stop_the_strokes():
    h = HandleSensor()
    now = 1000.0
    feed(h, [(now - 0.02, math.nan, 1, 2), (now - 0.01, 1, math.inf, 2), (now, 1, 2, 3)])
    assert h.seq == 1
    feed(h, rowing(12, start=now + 10))
    assert h.timed > 5

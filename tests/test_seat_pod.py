"""The Quiske pod as seat sensor: accelerometer samples to seat positions (seat_pod.PodTrack)."""

import asyncio
import itertools
import math
import random
import struct
from pathlib import Path

import pytest

from oarlink import phases
from oarlink.seat_pod import BACK_CM, DT, G_CMS2, PodSeatSensor, PodTrack, parse
from oarlink.settings import Settings

DATA = Path(__file__).parent / "data" / "quiske_seat_2026-12-13.csv"
TRAVEL = 65.0
TILT_G = -0.16  # gravity along x: the pod is not quite level


def _ease(f):
    """0 to 1 with zero speed and acceleration at both ends."""
    return f - math.sin(2 * math.pi * f) / (2 * math.pi)


def _sine(f):
    """0 to 1 along half a cosine: the turn at each end as sharp as at a real catch."""
    return (1 - math.cos(math.pi * f)) / 2


def stroke_profile(
    strokes=3, rest=1.0, recovery=1.6, drive=0.9, at_front=False, lead=None, ease=_ease, slide=None
):
    """(time, position cm forward of the back stop) every 0.01 s, and each stroke's catch and
    legs-flat times. The seat rests at the back (or the front), then out and back."""
    pts, events, t = [], [], 0.0
    slide = slide or ease  # how the recovery goes, when it differs from the drive

    def run(duration, frm, to, ease=ease):
        nonlocal t
        n = round(duration / 0.01)
        for k in range(n):
            pts.append((t, frm + (to - frm) * ease(k / n)))
            t += 0.01

    if at_front:
        run(rest, TRAVEL, TRAVEL)
        for _ in range(strokes):
            events.append((t, t + drive))
            run(drive, TRAVEL, 0.0)
            run(0.5, 0.0, 0.0)
            run(recovery, 0.0, TRAVEL)
            run(rest, TRAVEL, TRAVEL)
        return pts, events
    run(rest if lead is None else lead, 0.0, 0.0)
    for _ in range(strokes):
        run(recovery, 0.0, TRAVEL, slide)
        events.append((t, t + drive))
        run(drive, TRAVEL, 0.0)
        run(rest, 0.0, 0.0)
    return pts, events


def accelerations(pts):
    """The x acceleration (g) the pod would read: the position's second derivative plus the tilt,
    and a little noise."""
    out = []
    for i, (t, _) in enumerate(pts):
        a, b, c = (pts[min(max(j, 0), len(pts) - 1)][1] for j in (i - 1, i, i + 1))
        acc = (a - 2 * b + c) / 0.01**2 / G_CMS2
        out.append((t, TILT_G + acc + 0.004 * math.sin(i * 1.7)))
    return out


def track(samples):
    out = []
    t = PodTrack(lambda time, cm: out.append((time, cm)))
    for time, g in samples:
        t.feed(time, g)
    return t, out


def test_strokes_become_seat_positions():
    pts, _ = stroke_profile()
    t, out = track(accelerations(pts))
    assert t.strokes == 3 and t.lost == 0
    cms = [cm for _, cm in out]
    assert min(cms) == pytest.approx(BACK_CM, abs=1.0)
    assert max(cms) == pytest.approx(BACK_CM + TRAVEL, abs=2.0)
    times = [time for time, _ in out]
    assert max(b - a for a, b in itertools.pairwise(times)) < 0.015  # evenly spaced, no gaps


def test_phases_time_the_stroke_from_the_pod_as_from_the_true_positions():
    pts, events = stroke_profile()
    _, out = track(accelerations(pts))
    truth = [(t, BACK_CM + p) for t, p in pts]
    catch, legs = events[1]
    args = (catch + 0.05, legs + 0.3, events[0][1] + 0.3, None)
    found, expected = phases.stroke_events(out, *args), phases.stroke_events(truth, *args)
    assert found is not None and expected is not None
    assert found["catch"] == pytest.approx(expected["catch"], abs=0.02)
    assert found["legs"] == pytest.approx(expected["legs"], abs=0.02)
    assert found["peak_v"] == pytest.approx(expected["peak_v"], rel=0.05)


def test_missing_samples_are_filled_in():
    """Gaps like the 13 Dec recording's (up to 0.43 s while rowing)."""
    samples = accelerations(stroke_profile()[0])
    holey = [s for i, s in enumerate(samples) if not 230 <= i < 255 and not 520 <= i < 540]
    t, out = track(holey)
    assert t.strokes == 3
    assert max(cm for _, cm in out) == pytest.approx(BACK_CM + TRAVEL, abs=5.0)


def test_a_late_burst_is_spread_back():
    """Samples that arrive together after a delay are put back at the sampling interval."""
    samples = accelerations(stroke_profile()[0])
    late = [(max(t, 2.0) if 1.7 <= t < 2.0 else t, g) for t, g in samples]
    t, out = track(late)
    assert t.strokes == 3
    assert max(cm for _, cm in out) == pytest.approx(BACK_CM + TRAVEL, abs=3.0)


def test_a_long_gap_loses_that_stroke_only():
    samples = accelerations(stroke_profile(strokes=4)[0])
    holey = [s for i, s in enumerate(samples) if not 300 <= i < 380]  # 0.8 s gone in the 2nd stroke
    t, _ = track(holey)
    assert t.lost == 1 and t.why == {"gap": 1}
    assert t.strokes == 3  # the strokes after it start from a rest: they are fine


def even_slide(u):
    """Off gently, then an even speed, then slowing: a calm recovery."""
    a = 0.2
    v = 1 / (1 - a)
    if u < a:
        return v * u * u / (2 * a)
    if u > 1 - a:
        return 1 - v * (1 - u) ** 2 / (2 * a)
    return v * (u - a / 2)


def test_an_even_slide_forward_is_not_a_rest():
    """At an even speed the pod reads what it reads at rest (22 Dec 2026)."""
    for recovery in (1.2, 1.5, 1.8):
        pts, _ = stroke_profile(strokes=8, recovery=recovery, rest=0.8, slide=even_slide)
        t, out = track(accelerations(pts))
        assert (t.strokes, t.lost) == (8, 0), recovery
        assert max(cm for _, cm in out) == pytest.approx(BACK_CM + TRAVEL, abs=4.0)
        # the slide itself, halfway: where the seat really was
        at = dict((round(x, 2), cm) for x, cm in out)
        for when, cm in pts[200:]:
            if round(when, 2) in at:
                assert at[round(when, 2)] == pytest.approx(BACK_CM + cm, abs=8.0)


def test_a_slow_slide_that_shakes_is_not_a_rest():
    """A rolling seat shakes (17-55 mg on 22 Dec 2026), a parked one doesn't (1-4 mg)."""
    rng = random.Random(1)
    pts, _ = stroke_profile(strokes=8, recovery=2.4, rest=0.8, slide=even_slide)
    place = {round(t, 2): cm for t, cm in pts}
    shaken = []
    for t, g in accelerations(pts):
        moving = abs(place.get(round(t + 0.01, 2), 0.0) - place.get(round(t, 2), 0.0)) > 0.1
        shaken.append((t, g + (rng.gauss(0, 0.015) if moving else 0.0)))
    track_, out = track(shaken)
    assert (track_.strokes, track_.lost) == (8, 0)
    assert max(cm for _, cm in out) == pytest.approx(BACK_CM + TRAVEL, abs=8.0)


def test_a_pause_at_the_front_where_the_pod_reads_differently():
    """22 Dec 2026: 3 s still at the front, 0.05 g off the level at the back: it went unseen and the
    calculated place drifted out of range."""
    samples = []
    for line in DATA.with_name("pod_front_pause_2026-12-22.csv").read_text(encoding="ascii").splitlines():
        if not line.startswith("#"):
            when, g = line.split(",")
            samples.append((float(when), float(g)))
    _, out = track(samples)
    paused = [cm for when, cm in out if 25.8 <= when <= 26.5]
    assert len(paused) > 50 and max(paused) - min(paused) < 6.0
    assert BACK_CM + 38 <= sum(paused) / len(paused) <= BACK_CM + 78


def test_the_strokes_after_a_pause_at_the_front_are_kept():
    """23 Dec 2026: the slide to the pause came out as there and back, and the two strokes rowed on
    from it without a rest at the back were lost."""
    samples = []
    path = DATA.with_name("pod_front_pause_2026-12-23.csv")
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.startswith("#"):
            when, g = line.split(",")
            samples.append((float(when), float(g)))
    t, out = track(samples)
    assert t.lost == 0
    times = [when for when, _ in out if when > 6]
    assert max(b - a for a, b in itertools.pairwise(times)) < 0.05

    def reach(a, b):
        cms = [cm - BACK_CM for when, cm in out if a <= when <= b]
        return round(min(cms)), round(max(cms))

    assert reach(17.0, 21.0) == (70, 70)  # still in front, not at the back
    low, high = reach(22.0, 23.5)  # the drive from the pause ends at the back stop ...
    assert abs(low) <= 2
    low, high = reach(22.5, 25.5)  # ... and the stroke rowed on from it has its whole travel
    assert 62 <= high - low <= 78


def test_a_wrong_rest_level_does_not_last():
    """23 Dec 2026: between two rows the rest level had drifted by some 0.05 g (nobody on the seat);
    of the next row half the strokes went untimed. Wrong either way, it is right again in a few."""
    samples = []
    for line in DATA.read_text(encoding="ascii").splitlines():
        if not line.startswith("#"):
            when, g = line.split(",")
            samples.append((float(when), float(g)))
    right, _ = track(samples)
    assert right.rest_level is not None
    for wrong in (-0.12, -0.05, 0.05, 0.12):
        t = PodTrack(lambda time, cm: None)
        t.rest_level, t.forward = right.rest_level + wrong, right.forward
        for when, g in samples:
            t.feed(when, g)
        assert t.strokes >= right.strokes, wrong
        assert t.rest_level == pytest.approx(right.rest_level, abs=0.01), wrong


def test_a_long_stop_does_not_teach_the_rest_level():
    """Off the seat the pod reads a little differently, for minutes on end."""
    pts, _ = stroke_profile(strokes=4)
    samples = accelerations(pts)
    end = samples[-1][0]
    away = [(end + 0.01 * i, TILT_G + 0.025 * min(1.0, i / 500)) for i in range(1, 6000)]
    t, _ = track(samples + away)
    assert t.rest_level == pytest.approx(TILT_G, abs=0.01)


def test_connected_again_starts_afresh():
    t, _ = track(accelerations(stroke_profile()[0]))
    forward = t.forward
    assert t.rest_level is not None and forward is not None
    t.restart()
    fresh = vars(PodTrack(t.emit))
    kept = {"forward", "strokes", "lost", "why"}  # the way it is mounted; the counts are for the log
    assert t.forward == forward
    assert {k: v for k, v in vars(t).items() if k not in kept} == {
        k: v for k, v in fresh.items() if k not in kept
    }


def test_resting_at_the_front():
    pts, _ = stroke_profile(at_front=True, rest=1.5)
    t, out = track(accelerations(pts))
    assert t.strokes >= 3
    cms = [cm for _, cm in out]
    assert max(cms) - min(cms) == pytest.approx(TRAVEL, abs=3.0)


def test_the_13_december_recording():
    """30 s of rowing with the pod on the seat: every stroke with a seat travel of about 68 cm."""
    samples = []
    for line in DATA.read_text(encoding="ascii").splitlines():
        if not line.startswith("#"):
            t, g = line.split(",")
            samples.append((float(t), float(g)))
    t, out = track(samples)
    assert t.strokes >= 7  # all but the first, which began before the recording
    tops, i = [], 0
    while i < len(out):
        if out[i][1] > BACK_CM + 10:
            j = i
            while j < len(out) and out[j][1] > BACK_CM + 1:
                j += 1
            tops.append(max(cm for _, cm in out[i:j]) - BACK_CM)
            i = j
        else:
            i += 1
    assert len(tops) == t.strokes
    assert all(60 <= top <= 78 for top in tops)


def test_parse_and_readings():
    raw = bytes([0x03, 0x04]) + struct.pack("<hhh", 4096, 0, -8192)
    assert parse(raw) == pytest.approx(0.5)
    assert parse(bytes([0x03, 0x05, 0, 0, 0, 0, 0, 0])) is None
    sensor = PodSeatSensor(None)
    pts, _ = stroke_profile(strokes=1)
    for time, g in accelerations(pts):
        sensor.on_data(bytes([0x03, 0x04]) + struct.pack("<hhh", round(g * 8192), 0, 0), now=time)
    rows = sensor.since(0)
    assert rows and rows[0][0] == 1 and rows[-1][0] == sensor.seq
    assert sensor.since(sensor.seq) == []
    assert not sensor.connected and sensor.port is None


def test_pod_settings():
    s = Settings()
    s.coach.seat_sensor = "pod"
    s.coach.seat_pod_address = "D8:E2:E9:00:00:01"
    s.validate()
    s.coach.seat_pod_address = "not a mac"
    with pytest.raises(ValueError, match="seat_pod_address"):
        s.validate()


def test_strokes_without_a_rest():
    """A high stroke rate, no pause at the back: worked out from one drive's end to the next."""
    pts, events = stroke_profile(strokes=10, rest=0.0, recovery=1.0, drive=0.7, lead=1.0, ease=_sine)
    t, out = track(accelerations(pts))
    assert t.strokes >= 7
    assert t.why == {}
    late = [cm for time, cm in out if time > events[2][0]]
    assert max(late) - min(late) == pytest.approx(TRAVEL, abs=3.0)
    truth = [(time, BACK_CM + p) for time, p in pts]
    catch, legs = events[5]
    args = (catch + 0.05, legs + 0.2, events[4][1] + 0.2, None)
    found, expected = phases.stroke_events(out, *args), phases.stroke_events(truth, *args)
    assert found is not None and expected is not None
    assert found["catch"] == pytest.approx(expected["catch"], abs=0.03)
    assert found["legs"] == pytest.approx(expected["legs"], abs=0.03)


def test_strokes_without_a_rest_leave_no_gaps():
    """21 Dec 2026: rowing on without a pause at the back left a gap of about 0.4 s every stroke
    (the samples after a cycle's end, which came in while it was being worked out)."""
    pts, events = stroke_profile(strokes=10, rest=0.0, recovery=1.4, drive=0.8, lead=1.0, ease=_sine)
    _, out = track(accelerations(pts))
    times = [time for time, _ in out if time > events[2][0]]
    assert max(b - a for a, b in itertools.pairwise(times)) < 0.015


def test_the_last_stroke_before_a_rest_is_kept():
    """21 Dec 2026: the stroke between the last cycle and a pause at the back was dropped (a gap
    of about 1.8 s each time); now it is closed by the rest: still, at the back stop."""
    pts, events = stroke_profile(strokes=6, rest=0.0, recovery=1.0, drive=0.7, lead=1.0, ease=_sine)
    end = pts[-1][0]
    pts += [(end + 0.01 * (k + 1), 0.0) for k in range(150)]  # then a pause at the back
    t, out = track(accelerations(pts))
    times = [time for time, _ in out if time > events[2][0]]
    assert max(b - a for a, b in itertools.pairwise(times)) < 0.015
    assert t.why == {}
    last = [cm for time, cm in out if events[-1][0] - 1.0 < time < events[-1][1]]
    assert max(last) - min(last) == pytest.approx(TRAVEL, abs=15.0)
    assert out[-1][1] == pytest.approx(BACK_CM, abs=0.5)


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class _Hub:
    """A scan hub that hears the given advertisements, or nothing."""

    def __init__(self, *heard):
        self.heard = heard

    async def find(self, matcher):
        for device, adv in self.heard:
            if matcher(device, adv):
                return device, adv
        await asyncio.Event().wait()


class _Device:
    def __init__(self, address):
        self.address = address


class _Adv:
    def __init__(self, *uuids):
        self.service_uuids = list(uuids)


def _sleepy_pod(clock, idle_s=10.0, hub=None):
    """A pod sensor whose connection is a task that runs until cancelled: (sensor, runs)."""
    sensor = PodSeatSensor("hci0", hub=hub or _Hub(), clock=clock, idle_s=idle_s)
    runs = []

    async def run():
        runs.append("connected")
        try:
            await asyncio.Event().wait()
        finally:
            runs.append("rested")

    sensor._run = run
    return sensor, runs


def _stroke_samples(keep=lambda i: True):
    """Ten strokes with a rest at the back, 100 samples a second; keep says which arrive."""
    out, t = [], 0.0
    shape = [0.0] * 60 + [0.12] * 60 + [-0.12] * 60 + [-0.5] * 25 + [0.0] * 20 + [0.5] * 25
    for i in range(10 * len(shape)):
        if keep(i):
            out.append((t, shape[i % len(shape)]))
        t += DT
    return out


def test_no_position_when_too_many_samples_are_missing():
    """26 Dec 2026: with a third missing the pod gave strokes of 95 cm and more, the lidar 65."""
    seen = {}
    for name, keep in (("all", lambda i: True), ("two thirds", lambda i: i % 9 not in (2, 5, 6))):
        track = PodTrack(lambda t, cm: None)
        for t, g in _stroke_samples(keep):
            track.feed(t, g)
        seen[name] = track
    assert seen["all"].strokes >= 8
    assert seen["two thirds"].strokes == 0 and seen["two thirds"].why.get("gap", 0) >= 5


def test_a_pod_that_is_hardly_heard_is_told_until_it_is_heard_well():
    sensor = PodSeatSensor(None)
    message = bytes([0x03, 0x04, 0, 0, 0, 0, 0, 0])
    for i in range(3200):
        if i % 3:
            sensor.on_data(message, now=i * 0.01)
    assert sensor.problem and "67%" in sensor.problem
    for i in range(3200, 9800):
        sensor.on_data(message, now=i * 0.01)
    assert sensor.problem is None


def test_the_pod_connects_only_once_rowing_starts():
    async def main():
        clock = _Clock()
        sensor, runs = _sleepy_pod(clock)
        sensor.start()
        await asyncio.sleep(0)
        assert runs == []  # started, but the rower hasn't moved
        sensor.wake()
        sensor.wake()  # every drive wakes it: still one connection
        await asyncio.sleep(0)
        assert runs == ["connected"]
        sensor.stop()
        await asyncio.sleep(0)
        assert runs == ["connected", "rested"]

    asyncio.run(main())


def test_the_pod_rests_when_the_rowing_stops_and_wakes_again():
    async def main():
        clock = _Clock()
        sensor, runs = _sleepy_pod(clock, idle_s=0.05)
        sensor.start()
        sensor.wake()
        await asyncio.sleep(0)
        clock.t = 0.04
        sensor.wake()  # still rowing: the idle time starts again
        clock.t = 0.08
        await asyncio.sleep(0.02)
        assert runs == ["connected"]
        clock.t = 0.2  # no drive for longer than idle_s
        await asyncio.sleep(0.1)
        assert runs == ["connected", "rested"]
        sensor.wake()  # rowing again
        await asyncio.sleep(0)
        assert runs == ["connected", "rested", "connected"]
        sensor.stop()
        await asyncio.sleep(0)

    asyncio.run(main())


def test_no_wake_without_a_radio_or_after_stop():
    async def main():
        sensor = PodSeatSensor(None, clock=_Clock())
        sensor.start()
        sensor.wake()
        assert sensor._task is None
        clock = _Clock()
        sensor, runs = _sleepy_pod(clock)
        sensor.wake()  # not started yet
        sensor.start()
        sensor.stop()
        sensor.wake()  # stopped
        await asyncio.sleep(0)
        assert runs == []

    asyncio.run(main())


def test_the_coach_wakes_the_pod_on_a_drive(tmp_path):
    from oarlink.metrics import Capabilities, Metrics, SessionState
    from oarlink.outputs.coach import CoachOutput

    out = CoachOutput(sessions_dir=tmp_path, seat_sensor="off")
    woken = []

    class Seat:
        def wake(self):
            woken.append(1)

    out.pod = Seat()
    out.update(Metrics(time=1.0, state=SessionState.WAITING, capabilities=Capabilities()))
    assert woken == []  # no drive: the rower is parked
    out.update(Metrics(time=2.0, state=SessionState.ROWING, capabilities=Capabilities(), drive_start=True))
    assert woken == [1]


def test_at_start_oarlink_listens_for_the_pod_without_connecting():
    from oarlink.seat_pod import SERVICE

    async def main():
        other = (_Device("AA:AA:AA:AA:AA:AA"), _Adv("0000180d-0000-1000-8000-00805f9b34fb"))
        pod = (_Device("D1:2B:3C:4D:5E:6F"), _Adv(SERVICE.upper()))
        sensor, runs = _sleepy_pod(_Clock(), hub=_Hub(other, pod))
        assert sensor.port is None  # still looking
        sensor.start()
        await asyncio.sleep(0.01)  # wait_for runs the search in a task of its own on Python 3.11
        assert runs == []  # heard, not connected
        assert sensor.seen == "D1:2B:3C:4D:5E:6F"
        assert sensor.port == "pod D1:2B:3C:4D:5E:6F, resting until you row"
        sensor.stop()

    asyncio.run(main())


def test_a_pod_that_is_not_there_is_reported(caplog):
    async def main():
        sensor, runs = _sleepy_pod(_Clock())
        sensor.look_s = 0.01
        sensor.start()
        await asyncio.sleep(0.05)
        assert sensor.port == "pod not found"
        assert "Seat pod: not heard" in caplog.text
        sensor.wake()  # rowing: it is looked for again by connecting
        await asyncio.sleep(0)
        assert runs == ["connected"]
        sensor.stop()
        await asyncio.sleep(0)

    asyncio.run(main())


def test_a_pinned_pod_address_ignores_other_pods():
    from oarlink.seat_pod import SERVICE

    sensor = PodSeatSensor("hci0", hub=_Hub(), address="d1:2b:3c:4d:5e:6f")
    assert sensor._is_pod(_Device("D1:2B:3C:4D:5E:6F"), _Adv(SERVICE))
    assert not sensor._is_pod(_Device("D1:2B:3C:4D:5E:70"), _Adv(SERVICE))


def test_the_pods_copy_is_never_taken_for_the_pod():
    """19 Dec: with no address set, Oarlink took its own copy for the Quiske app as the pod."""
    from oarlink.outputs.pod_copy import DEFAULT_ADDRESS as COPY
    from oarlink.seat_pod import SERVICE

    sensor = PodSeatSensor("hci0", hub=_Hub(), exclude=lambda: {COPY.lower()})
    assert not sensor._is_pod(_Device(COPY), _Adv(SERVICE))
    assert sensor._is_pod(_Device("D8:E2:E9:00:00:01"), _Adv(SERVICE))


def test_the_pods_samples_are_saved_and_give_the_same_positions_again(tmp_path, caplog):
    """21 Dec 2026: the samples the track got are saved beside the session (<id>.pod.csv), so a
    session's seat positions can be worked out again and the radio's gaps told from the track's."""
    import logging

    from oarlink.seat_pod import PodSamplesWriter

    pod = PodSeatSensor(None)
    pts, _ = stroke_profile()
    samples = accelerations(pts)
    for t, g in samples:
        pod.samples.add(t, g)
        pod.track.feed(t, g)
    writer = PodSamplesWriter(str(tmp_path), pod.samples)
    assert writer.update(("2026-12-21T090000", samples[0][0] + 1.0)) == len(samples)
    lines = (tmp_path / "2026-12-21T090000.pod.csv").read_text().splitlines()
    assert lines[0] == "t,x_g" and len(lines) == len(samples) + 1
    again = [(float(t), float(g)) for t, g in (line.split(",") for line in lines[1:])]
    _, first = track(samples)
    _, second = track(again)
    shift = samples[0][0] + 1.0  # t in the file counts from the first stroke
    by_time = {round(t + shift, 2): cm for t, cm in second}
    matched = [(cm, by_time[round(t, 2)]) for t, cm in first if round(t, 2) in by_time]
    assert len(matched) >= len(first) - 3  # times rounded to the ms
    assert max(abs(a - b) for a, b in matched) < 0.5
    with caplog.at_level(logging.INFO, logger="oarlink.seat_pod"):
        pod.log_tracking()
    assert "3 strokes worked out, 0 lost" in caplog.text
    assert pod.track.strokes == 0


def test_a_stroke_rowed_on_from_a_rest_is_kept():
    """Test day 6 (22 Dec 2026), 20 s of it: at 259.8 s a stroke went on without a rest at the back.
    That first stroke was dropped (a gap of 1.7 s) and the seat coming to rest after the next one
    counted as a lost stroke."""
    path = DATA.with_name("pod_seat_2026-12-22.csv")
    rows = [line.split(",") for line in path.read_text(encoding="ascii").splitlines()[1:]]
    t, out = track([(float(a), float(b)) for a, b in rows])
    assert t.lost == 0
    times = [a for a, _ in out if a > 5]
    assert max(b - a for a, b in itertools.pairwise(times)) < 0.05
    top = max(cm for a, cm in out if 9.8 < a < 11.5) - BACK_CM
    assert 60 <= top <= 80  # as far as the strokes around it

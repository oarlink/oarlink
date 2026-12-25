"""Force curves of other rowers than the SmartRow: with more points (a PM5, a flywheel sensor) and without
a unit (the SkillRow)."""

import asyncio
import math
from types import SimpleNamespace

import pytest

from oarlink import coach_history, curves, fit
from oarlink.coach import FORCE_SAMPLES, SAMPLE_CM, back_share, cut_off, drive_end, on_samples, peak_position
from oarlink.metrics import Capabilities, Live, Metrics, SessionState, StrokePhase
from oarlink.outputs.coach import CoachOutput
from oarlink.protocols import skillrow
from oarlink.protocols.pm5_workout import Pm5Tracker
from oarlink.recording import COLUMNS, Recorder
from oarlink.sources import ftms_ble

RELATIVE = Capabilities(force_curve=True, force_relative=True)


def drive(points, peak=500, skew=1.0):
    return tuple(round(peak * math.sin(math.pi * ((i + 1) / (points + 1)) ** skew)) for i in range(points))


@pytest.mark.parametrize("points", [12, 20, 48, 60, 91])
@pytest.mark.parametrize("skew", [0.8, 1.0, 1.3])
def test_the_whole_drive_counts_whatever_the_number_of_points(points, skew):
    curve = drive(points, skew=skew)
    got = on_samples(curve, 130)
    assert len(got) == FORCE_SAMPLES and not cut_off(got)
    assert abs((drive_end(got) + 1) * SAMPLE_CM - 130) < 2 * SAMPLE_CM  # its length along the handle's way
    assert back_share(got) == pytest.approx(back_share(curve), abs=0.03)
    assert peak_position(got) == pytest.approx(peak_position(curve), abs=5)
    assert max(got) == pytest.approx(500, abs=8)


def test_a_pulley_curve_stays_as_it_is_and_odd_ones_do_no_harm():
    pulley = [0, 128, 240, *[300] * 21]
    assert on_samples(pulley, 110) == pulley
    assert on_samples([], 130) == [0] * FORCE_SAMPLES
    assert on_samples([0] * 40, 130) == [0] * FORCE_SAMPLES
    assert on_samples([5, 9, 0], None)[:3] == [5, 9, 0]
    assert on_samples([900, *[1] * 40], 130)[0] == 900
    assert sum(v > 0 for v in on_samples(drive(50), None)) == 20
    assert not cut_off(on_samples(drive(50), 190))  # a very long stroke still ends


def session(points, relative=False):
    rows = [[n * 3.0, n * 10.0, n + 1, 20.0, 150, 120.0, 130, 130] for n in range(100)]
    record = {"columns": COLUMNS, "rows": rows, "source": "Concept2 PM5",
              "force_curves": {str(n): list(drive(points)) for n in range(100)}}  # fmt: skip
    return {**record, "force_relative": True} if relative else record


def test_a_saved_pm5_session_is_read_over_the_whole_drive():
    row = fit.strokes(session(50))[5]
    assert len(row["force_n"]) == FORCE_SAMPLES and peak_position(row["force_n"]) == pytest.approx(50, abs=3)
    quarters = curves.for_page(fit.strokes(session(50)), [])["quarters"]
    assert 45 <= quarters[0]["peak_at_pct"] <= 55


def test_the_recorder_keeps_the_distance_between_the_points(tmp_path):
    recorder = Recorder(tmp_path, min_strokes=1)
    caps = Capabilities(force_curve=True)
    base = {"state": SessionState.ROWING, "capabilities": caps, "power_w": 150.0, "stroke_length_cm": 160.0}
    recorder.update(Metrics(time=0.0, state=SessionState.WAITING, capabilities=caps))
    for n in range(1, 4):
        recorder.update(Metrics(time=2.5 * n, strokes=n, distance_m=10.0 * n, **base))
        by = {"force_curve_n": drive(36), "force_curve_cm": 2.963 if n > 1 else None}
        done = Metrics(time=2.5 * n + 1, strokes=n, distance_m=10.0 * n, stroke_complete=True, **by, **base)
        recorder.update(done)
    record = recorder._record(True)
    assert set(record["force_curves"]) == {"0", "1", "2"}
    assert record["force_curve_cm"] == {"1": 2.963, "2": 2.963}
    by_length, by_distance = (drive_end(r["force_n"]) + 1 for r in fit.strokes(record)[:2])
    assert (by_length, by_distance) == (23, 18)  # 107 cm of points, not the 160 cm of the drive


def test_the_fit_file_gives_no_newtons_of_a_force_without_a_unit():
    known, unknown = (fit._stroke_fields(fit.strokes(session(50, relative))[5]) for relative in (False, True))
    assert {6, 7, 17, 60} <= set(known)
    assert 17 in unknown and not {6, 7, 60, 90, 91, 92} & set(unknown)


def row_with(out, n, watts, t=0.0, strokes=0, caps=RELATIVE, points=40, length=None):
    for _ in range(n):
        t, strokes = t + 2.5, strokes + 1
        out.update(
            Metrics(
                time=t,
                state=SessionState.ROWING,
                capabilities=caps,
                strokes=strokes,
                distance_m=10.0 * strokes,
                stroke_complete=True,
                force_curve_n=drive(points, watts / 2),
                power_w=float(watts),
                stroke_rate_spm=24.0,
                stroke_length_cm=length,
            )
        )
    return t, strokes


def numbers(found, key):
    if isinstance(found, dict):
        return [v for k, v in found.items() if k == key] + [
            x for v in found.values() for x in numbers(v, key)
        ]
    return [x for v in found for x in numbers(v, key)] if isinstance(found, list) else []


def test_the_coach_judges_the_shape_and_names_no_newtons():
    out = CoachOutput(weight_kg=80)
    t, n = row_with(out, 90, 120)
    assert 60 < out.page_state()["force_scale"]["top"] < 150  # a scale of its own, not a pulley's 1000 N
    t, n = row_with(out, 60, 240, t, n)
    row_with(out, 40, 120, t, n)
    summary = out.summary(0.0)
    assert summary["force_relative"] and len(summary["intervals"]) == 1
    assert summary["intervals"][0]["finish_pct"] is not None
    assert numbers(summary, "peak_n") and set(numbers(summary, "peak_n")) == {None}
    assert summary["kleshnev"]["avg_force_n"] is None and summary["kleshnev"]["force_var_pct"] is not None
    words = " ".join(summary["findings"])
    assert " N " not in words and " cm" not in words
    assert summary["fresh_easy"]["force_relative"]


def test_an_easy_stroke_in_newtons_is_no_reference_for_one_without():
    newtons = {"curve": on_samples(drive(24, 600)), "back_share": 0.45, "length_cm": 120.0}
    out = CoachOutput()
    out.coach.reference = lambda: dict(newtons)
    out.coach.reset()
    assert out.coach.saved_ref
    row_with(out, 1, 120)
    assert out.coach.saved_ref is None and out.coach.strokes_total == 1
    row_with(out, 1, 120, 3000.0, 0, Capabilities(force_curve=True), length=120.0)
    assert out.coach.saved_ref  # back on the other rower, in a new session


def test_a_half_read_easy_stroke_of_an_older_version_is_no_reference(monkeypatch):
    fresh = {"curve": list(drive(50))[:24], "back_share": 0.7}
    coach = {"fresh_easy": fresh, "id": "a", "source": "Concept2 PM5"}
    monkeypatch.setattr(coach_history, "_records", lambda *_a: iter([dict(coach)]))
    assert coach_history.latest_fresh_easy(None, 0.0) is None
    coach["source"] = "SmartRow"  # a stroke longer than the pulley's samples: still that rower's own
    assert coach_history.latest_fresh_easy(None, 0.0)["curve"] == fresh["curve"]


def test_apps_get_no_curve_without_a_unit():
    m = Metrics(time=1.0, state=SessionState.ROWING, capabilities=RELATIVE, strokes=1, distance_m=5.0,
                stroke_complete=True, force_curve_n=(1, 2))  # fmt: skip
    t = Pm5Tracker()
    t.update(Metrics(time=0.0, state=SessionState.ROWING, capabilities=RELATIVE))
    t.update(m)
    assert t.force_curve_due(m) == () and t._force_n == ()


def test_the_skillrow_sends_a_stroke_in_parts():
    c = skillrow.ForceCurve()
    assert c.force(bytes([0, *range(10)]), 1.0) is None
    assert c.force(bytes([1, 9, 8, 7]), 1.1) is None
    event = c.stroke_end(b"\x01", 1.2)
    assert event.phase is StrokePhase.STROKE_COMPLETE and event.force_curve_n == (*range(10), 9, 8, 7)
    assert c.stroke_end(b"\x01", 1.3) is None  # once
    c.force(bytes([0, *[5] * 10]), 2.0)  # no message at the end: the next stroke's start closes it
    assert c.force(bytes([0, *[6] * 10]), 4.0).force_curve_n == (5,) * 10
    assert c.force(bytes([2, *[7] * 10]), 4.1) is None  # a part lost: no half curve
    assert c.stroke_end(b"\x01", 4.2) is None
    assert c.force(b"", 5.0) is None


class Client:
    def __init__(self, uuids, refuse=False):
        class Services(list):
            def get_characteristic(self, uuid):
                return next((c for s in self for c in s.characteristics if c.uuid == uuid), None)

        chars = [SimpleNamespace(uuid=u, handle=i) for i, u in enumerate(uuids)]
        self.services = Services([SimpleNamespace(uuid=ftms_ble.SERVICE_UUID, characteristics=chars)])
        self.notify, self.refuse, self.is_connected = {}, refuse, True

    async def start_notify(self, char, callback):
        uuid = getattr(char, "uuid", char)
        if self.refuse and uuid == skillrow.FORCE_UUID:
            raise OSError("not permitted")
        self.notify[uuid] = callback


@pytest.mark.parametrize("kind", ["skillrow", "refuses", "other"])
def test_an_ftms_rower_with_the_force_service(kind):
    uuids = [ftms_ble.ROWER_DATA_UUID]
    if kind != "other":
        uuids += [skillrow.FORCE_UUID, skillrow.STROKE_END_UUID]

    async def main():
        client, got = Client(uuids, kind == "refuses"), []
        source = ftms_ble.FtmsSource("hci0")

        async def run(on_connected):
            await on_connected(client)

        source.link.run = run
        await source.run(got.append)
        client.notify[ftms_ble.ROWER_DATA_UUID](None, bytearray([0, 0, 44, 7, 0]))
        if kind == "skillrow":
            client.notify[skillrow.FORCE_UUID](None, bytearray([0, *drive(10, 80)]))
            client.notify[skillrow.STROKE_END_UUID](None, bytearray([1]))
        source._starting.cancel()
        return source.capabilities, got

    caps, got = asyncio.run(main())
    assert Live.STROKE_RATE_SPM in caps.live
    assert caps.force_curve == caps.force_relative == (kind == "skillrow")
    assert len(got) == (2 if kind == "skillrow" else 1)

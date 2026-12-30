"""The coach in Oarlink: fed by Metrics, saved with the session, and read back as the next
row's Easy reference. (The coach's own judgements: tests/test_srb_*.py, SmartRowBridge's tests.)"""

import asyncio
import math
from pathlib import Path

from oarlink import coach_history, coach_report, recording
from oarlink.coach import FINISH_CUE_STROKES, findings
from oarlink.metrics import Capabilities, Metrics, SessionState
from oarlink.outputs.coach import CoachOutput

DRIVE = 18  # samples with force; 24 in all, as the SmartRow


def curve(peak, skew=1.0):
    """A drive of DRIVE samples; skew < 1 moves the force towards the catch (less finish)."""
    out = [peak * math.sin(math.pi * ((i + 1) / (DRIVE + 1)) ** skew) for i in range(DRIVE)]
    return tuple(round(v) for v in out) + (0,) * (24 - DRIVE)


class Rower:
    """Metrics as the session manager makes them for a SmartRow: drive start, recovery start
    (the drive flag), then the completed stroke with its force curve."""

    def __init__(self, *outputs):
        self.outputs = outputs
        self.t, self.strokes, self.distance = 1000.0, 0, 0.0

    def metrics(self, **kw):
        return Metrics(
            time=self.t,
            state=SessionState.ROWING,
            capabilities=Capabilities(),
            strokes=self.strokes,
            distance_m=self.distance,
            **kw,
        )

    def row(self, n, watts, spm=24.0, skew=1.0, length=120.0):
        period = 60 / spm
        for _ in range(n):
            for o in self.outputs:
                o.update(self.metrics(drive_start=True))
            self.t += period / 3
            for o in self.outputs:
                o.update(self.metrics(recovery_start=True))
            self.t += 0.4
            self.strokes += 1
            self.distance += 10.0
            m = self.metrics(
                stroke_complete=True,
                force_curve_n=curve(4 * watts, skew),
                power_w=float(watts),
                stroke_rate_spm=spm,
                stroke_length_cm=length,
            )
            for o in self.outputs:
                o.update(m)
            self.t += period * 2 / 3 - 0.4


def test_waits_for_a_force_curve():
    out = CoachOutput()
    assert (
        out.status()["waiting"]
        == "for strokes with a force curve (SmartRow, Concept2, SkillRow, flywheel sensor)"
    )
    out.update(Metrics(time=1.0, state=SessionState.ROWING, capabilities=Capabilities(), strokes=1))
    assert out.strokes_seen == 0


def test_an_effort_through_metrics():
    out = CoachOutput(ftp_w=185)
    r = Rower(out)
    out.clock = lambda: r.t
    r.row(200, 105)  # past the warm-up and the fresh Easy stroke
    assert out.status()["mode"] == "steady" and out.status()["intensity"] == "Easy"
    stroke = out.coach.stroke_log[-1]
    assert stroke[8] > 0 and stroke[9] > 0  # the drive flag's on and off times reached the coach
    cues = []
    for _ in range(30):
        r.row(1, 150, skew=0.7)
        cues.append(out.status()["cue"])
    assert out.status()["mode"] == "interval" and cues.count("STRONGER FINISH") == FINISH_CUE_STROKES
    r.row(20, 105)
    assert out.status()["intervals"] == 1 and out.status()["last"]["intensity"] == "Moderate"


def test_stronger_finish_is_a_short_reminder_once_per_effort():
    out = CoachOutput(ftp_w=185)
    r = Rower(out)
    out.clock = lambda: r.t

    def cues(n, watts, skew=1.0):
        seen = []
        for _ in range(n):
            r.row(1, watts, skew=skew)
            state = out.coach.state(r.t)
            seen.append((state.get("live") or state)["cue"])
        return seen

    r.row(200, 105)
    first = cues(40, 150, skew=0.7)
    start = first.index("finish")
    assert first[start : start + FINISH_CUE_STROKES] == ["finish"] * FINISH_CUE_STROKES
    later = first[start + FINISH_CUE_STROKES :]
    assert "finish" not in later and "good" not in later  # still fading: quiet, not LOOKS GOOD
    assert "good" in cues(20, 150)  # the finish is back
    assert "finish" not in cues(20, 150, skew=0.7)  # and fades again: not said twice in one effort
    cues(25, 105)
    (effort,) = [i.as_dict() for i in out.coach.intervals]
    assert effort["finish_low_strokes"] > 2 * FINISH_CUE_STROKES
    assert cues(30, 150, skew=0.7).count("finish") == FINISH_CUE_STROKES  # the next effort: a new reminder


def test_a_reminder_that_started_stays_for_its_strokes():
    """25 Dec 2026, on the rower: the average dipped below the line for two strokes, so the cue
    flashed by, was missed, and had had its turn for the rest of the row."""
    out = CoachOutput(ftp_w=185)
    r = Rower(out)
    out.clock = lambda: r.t
    r.row(200, 105)
    seen = []
    while "finish" not in seen and len(seen) < 60:
        r.row(1, 105, skew=0.7)
        seen.append(out.coach.state(r.t)["cue"])
    for skew in [1.2] * 5 + [1.0] * 20:  # at once a strong finish, then the usual one
        r.row(1, 105, skew=skew)
        seen.append(out.coach.state(r.t)["cue"])
    start = seen.index("finish")
    assert seen[start : start + FINISH_CUE_STROKES] == ["finish"] * FINISH_CUE_STROKES
    assert seen.count("finish") == FINISH_CUE_STROKES and seen[-1] == "good"


def test_easy_rowing_gets_the_short_reminder_too():
    out = CoachOutput(ftp_w=185)
    r = Rower(out)
    out.clock = lambda: r.t
    r.row(200, 105)
    seen = []
    for _ in range(60):
        r.row(1, 105, skew=0.7)
        seen.append(out.coach.state(r.t)["cue"])
    assert seen.count("finish") == FINISH_CUE_STROKES and seen[-1] != "good"


def test_the_summary_tells_a_finish_that_dropped_for_a_while():
    out = CoachOutput(ftp_w=185)
    r = Rower(out)
    r.row(200, 105)
    r.row(30, 150)
    r.row(20, 105)
    effort = {**out.coach.intervals[0].as_dict(), "rating": "good", "finish_low_strokes": 14}
    assert "The finish dropped for a while in I1 (14 of" in " ".join(findings([effort]))
    assert "dropped for a while" not in " ".join(findings([{**effort, "finish_low_strokes": 2}]))


def test_saved_with_the_session_and_read_back_next_time(tmp_path: Path):
    wall = 1_800_000_000.0
    out = CoachOutput(ftp_w=185, sessions_dir=tmp_path)
    rec = recording.Recorder(tmp_path, wall_clock=lambda: wall + r.t, coach_summary=out.summary)
    r = Rower(out, rec)
    out.clock = lambda: r.t
    r.row(200, 105)
    r.row(30, 150, skew=0.7)
    r.row(20, 105)
    asyncio.run(rec.stop())
    (session_id,) = recording.list_ids(tmp_path)
    record = recording.read(tmp_path, session_id)
    assert record["version"] == recording.VERSION and record["rows"][0][-1] == 120.0  # length_cm
    summary = record["coach"]
    (effort,) = summary["intervals"]
    assert effort["intensity"] == "Moderate" and effort["rating"] == "short"
    assert 0 < effort["started_at_s"] < record["rows"][-1][0]
    assert summary["fresh_easy"]["strokes"] >= 60 and summary["findings"]
    text = coach_report.report(record)
    assert text.startswith(coach_report.FIRST_LINE) and "I1 Moderate" in text

    ref = coach_history.latest_fresh_easy(tmp_path, now=wall + r.t + 3600)
    assert ref is not None and ref["session"] == session_id
    nxt = CoachOutput(ftp_w=185, sessions_dir=tmp_path)
    assert nxt.coach.baseline is not None and nxt.coach.saved_ref["session"] == session_id


class FakeIntervals:
    def __init__(self, answers):
        self.answers = list(answers)

    def configured(self):
        return True

    async def rowing_settings(self, _http):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_ftp_w_prime_and_zones_from_intervals_icu(monkeypatch):
    from oarlink.outputs import coach as coach_output

    monkeypatch.setattr(coach_output, "SETTINGS_RETRY_S", 0)
    found = {
        "ftp": 190.0,
        "w_prime": 19300.0,
        "max_hr": 182,
        "hr_zones": {"tops": [130, 150], "names": ["Z1", "Z2"]},
    }
    out = CoachOutput(intervals=FakeIntervals([OSError("offline"), found]))
    asyncio.run(out._read_settings())
    assert (out.coach.ftp, out.coach.w_prime) == (190.0, 19300.0)
    assert out.coach.hr_zones == {"tops": [130, 150], "names": ["Z1", "Z2"], "max_hr": 182}
    fixed = CoachOutput(ftp_w=170, intervals=FakeIntervals([found]))
    asyncio.run(fixed._read_settings())
    assert fixed.coach.ftp == 170 and fixed.coach.w_prime == 19300.0  # a set FTP stays


def test_intervals_icu_is_read_again_after_a_day_but_not_during_a_session(monkeypatch):
    from oarlink.outputs import coach as coach_output

    monkeypatch.setattr(coach_output, "WORKOUT_CHECK_S", 0.001)
    now = [1000.0]
    first = {"ftp": 190.0, "w_prime": 19000.0, "max_hr": 180, "hr_zones": None}
    later = {"ftp": 205.0, "w_prime": 20000.0, "max_hr": 185, "hr_zones": None}
    icu = FakeIntervals([first, OSError("offline"), later])
    monkeypatch.setattr(coach_output, "SETTINGS_RETRY_S", 0)
    out = CoachOutput(intervals=icu, clock=lambda: now[0])

    async def turns():
        for _ in range(100):
            await asyncio.sleep(0.001)

    async def run():
        await out.start()
        await turns()
        assert out.coach.ftp == 190.0 and out.numbers()["hr_zone_tops"][-1] == 180
        now[0] += 3600
        await turns()
        assert len(icu.answers) == 2  # not yet
        now[0] += coach_output.INTERVALS_AGAIN_S
        out.coach.strokes_total, out.coach.last_time = 50, now[0] - 60  # a rest between efforts
        await turns()
        assert len(icu.answers) == 2 and out.coach.ftp == 190.0
        now[0] += 3600
        await turns()
        assert not icu.answers and out.coach.w_prime == 20000.0
        assert out.numbers()["hr_zone_tops"][-1] == 185  # the zones worked out from the maximum too
        out.new_session()
        assert out.coach.ftp == 205.0
        assert len(out._tasks) == 2  # the one that read before is not kept
        await out.stop()

    asyncio.run(run())


def test_what_was_read_during_a_session_waits_for_its_end(monkeypatch):
    from oarlink.outputs import coach as coach_output

    monkeypatch.setattr(coach_output, "WORKOUT_CHECK_S", 0.001)
    now = [1000.0]
    out = CoachOutput(intervals=FakeIntervals([{"w_prime": 20000.0}]), clock=lambda: now[0])
    out.apply_intervals({"w_prime": 19000.0})
    out.coach.strokes_total, out.coach.last_time = 50, 1000.0

    async def run():
        reading = asyncio.create_task(out._read_settings())
        await asyncio.sleep(0.05)
        assert out.coach.w_prime == 19000.0 and not reading.done()
        now[0] += 3600
        await asyncio.wait_for(reading, 5)
        assert out.coach.w_prime == 20000.0

    asyncio.run(run())

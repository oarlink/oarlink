"""The coach after its code review of 14 Dec 2026 (specs: code-review-coach-2026-12-14.md)."""

from test_coach import Rower

from oarlink import coach as coach_mod
from oarlink import recording
from oarlink.outputs.coach import CoachOutput

WALL = 1_800_000_000.0


def test_coach_and_recording_split_sessions_at_the_same_pause():
    assert coach_mod.NEW_SESSION_S == recording.END_AFTER_S


def test_a_pause_of_three_minutes_gives_two_separate_summaries(tmp_path):
    out = CoachOutput(ftp_w=185, sessions_dir=tmp_path)
    rec = recording.Recorder(tmp_path, wall_clock=lambda: WALL + r.t, coach_summary=out.summary)
    r = Rower(out, rec)
    out.clock = lambda: r.t
    r.row(150, 105)
    r.row(40, 190)
    r.row(60, 105)
    r.t += 180  # before: the coach went on, and the second session carried the first one's effort too
    r.row(150, 105)
    r.row(40, 190)
    r.row(20, 105)
    rec.finish()
    first, second = (recording.read(tmp_path, i) for i in recording.list_ids(tmp_path))
    assert second["coach"]["strokes"] == second["totals"]["strokes"] == 210
    assert [i["index"] for i in second["coach"]["intervals"]] == [1]
    assert all(i["started_at_s"] >= 0 for i in first["coach"]["intervals"] + second["coach"]["intervals"])


def test_an_efforts_name_and_its_zone_agree_after_easy_drifts():
    out = CoachOutput()  # no FTP: the zones come from Easy rowing, set after the warm-up
    r = Rower(out)
    out.clock = lambda: r.t
    r.row(120, 100)  # warm-up and Easy: the zones are set from about 100 W
    c = out.coach
    assert c.bands_easy_w is not None
    r.row(150, 115)  # Easy creeps up (not an effort: under steady + 20 %)
    assert c.steady_power() > c.bands_easy_w + 10
    bands = c.state(r.t)["power_bands"]
    for w in range(60, 260, 5):
        zone = next(name for name, lo, hi in bands if (lo is None or w >= lo) and (hi is None or w < hi))
        assert c.intensity(w) == zone, w


def test_kept_their_shape_only_when_nothing_else_was_seen():
    from oarlink import coach_report

    good = {
        "index": 1,
        "intensity": "Moderate",
        "power_w": 150,
        "duration_s": 60,
        "rating": "good",
        "length_delta_cm": 0,
    }
    stalled = {**good, "index": 2, "transition": True, "stall_pct": 40}
    assert coach_report.coach_line({"intervals": [good]}).endswith("it kept its shape.")
    line = coach_report.coach_line({"intervals": [good, stalled]})
    assert "kept" not in line and "the force stalled after the peak in I2" in line
    record = {
        "id": "2026-12-14T080000",
        "started_at": WALL,
        "totals": {},
        "coach": {"intervals": [good, stalled]},
    }
    assert coach_report.note_for(record)["name"].endswith("2 efforts, 1 to look at")


def test_an_ftp_that_arrives_while_rowing_waits_for_the_next_session():
    out = CoachOutput()
    r = Rower(out)
    out.clock = lambda: r.t
    r.row(60, 100)
    out.apply_intervals({"ftp": 200.0})
    assert out.coach.ftp is None  # the zones don't move mid-row
    r.row(5, 100)
    assert out.coach.ftp is None
    r.t += coach_mod.NEW_SESSION_S + 10
    r.row(1, 100)  # the next session
    assert out.coach.ftp == 200.0 and out.ftp_from == "intervals.icu"


def test_an_ftp_before_rowing_is_used_at_once():
    out = CoachOutput()
    out.apply_intervals({"ftp": 200.0})
    assert out.coach.ftp == 200.0


def test_no_seat_file_comes_back_for_a_discarded_session(tmp_path):
    from oarlink.seat import SeatWriter

    class Sensor:
        def __init__(self):
            self.rows = []

        def since(self, seq, mono_from=float("-inf")):
            return [r for r in self.rows if r[0] > seq and r[1] >= mono_from]

    sensor = Sensor()
    writer = SeatWriter(str(tmp_path), sensor)
    sensor.rows.append((1, 100.0, 50, 500))
    assert writer.update(("2026-12-14T080000", 100.0)) == 1
    path = writer.path("2026-12-14T080000")
    (tmp_path / "discarded").mkdir()
    path.replace(tmp_path / "discarded" / path.name)  # Discard moves it
    sensor.rows.append((2, 101.0, 49, 500))
    assert writer.update(("2026-12-14T080000", 100.0)) == 0  # the second before the page's Discard reached it
    assert not path.exists()


def test_the_saved_rows_are_read_off_the_event_loop_and_kept(tmp_path, monkeypatch):
    import asyncio

    from oarlink import coach_history

    reads = []
    real = coach_history.latest_fresh_easy

    def counting(directory, *a, **k):
        reads.append(directory)
        return real(directory, *a, **k)

    monkeypatch.setattr(coach_history, "latest_fresh_easy", counting)
    out = CoachOutput(sessions_dir=tmp_path)
    folder = {"key": (1.0, 1)}  # the folder's state (its mtime lags on some file systems)
    out._sessions_key = lambda: folder["key"]
    reads.clear()  # (building the coach read them once, at Oarlink's start: not between strokes)

    async def go():
        await out._refresh_history()  # as start() does: in a thread
        out.coach.reset()  # a new coach session: the copy, no read
        out.coach.reset()
        await out._refresh_history()  # nothing new saved: no read
        folder["key"] = (2.0, 1)  # a session added
        await out._refresh_history()  # read again

    asyncio.run(go())
    assert len(reads) == 2


def _trace(minutes, hr_from, hr_to, watts=120.0, every_s=2.5):
    n = int(minutes * 60 / every_s)
    return [(k * every_s, round(hr_from + (hr_to - hr_from) * k / n), watts) for k in range(n)]


def test_heart_rate_drift_needs_twenty_minutes_of_steady_rowing():
    short = coach_mod.heart_rate_summary(_trace(25, 120, 130), [], 120.0)  # 15 min after the warm-up
    assert short["drift_pct"] is None
    long = coach_mod.heart_rate_summary(_trace(45, 120, 130), [], 120.0)
    assert long["drift_pct"] is not None and long["drift_minutes"] >= 20
    line = coach_mod.heart_rate_findings(long, [])[-1]
    assert "over" in line and "minutes of steady rowing" in line


def test_heart_rate_drift_bands():
    for hr_to, words in ((122, "in step with power"), (140, "(5-10%)"), (165, "(over 10%)")):
        hr = coach_mod.heart_rate_summary(_trace(50, 120, hr_to), [], 120.0)
        assert words in coach_mod.heart_rate_findings(hr, [])[-1], (hr_to, hr["drift_pct"])


def _within(*power_pct, workout=None, **extra):
    """The line on what moved within efforts of 240 s, 300 s apart, whose power fell this much."""
    efforts = [
        {
            "index": k + 1,
            "started_at_s": 300 * k,
            "intensity": "Challenging",
            "power_w": 190,
            "duration_s": 240,
            "rating": "good",
            "length_delta_cm": 0,
            "over": {
                "slipped": ["power fell"],
                "held": False,
                "built": False,
                "change": {"power_pct": pct, "peak_pct": -6.0, "spm": 0.0, "stall_pts": 0},
                "thirds": [{"stall_pct": 0}] * 3,
            },
            **extra,
        }
        for k, pct in enumerate(power_pct)
    ]
    lines = coach_mod.findings(efforts, workout)
    return " ".join(x for x in lines if "first third to" in x).replace("\u2212", "-")


def test_a_clear_fade_in_power_gets_a_word_on_pacing():
    text = _within(-12.0, -7.0)
    assert "I1 power -12%; I2 power -7%. A clear fade in power in I1: at an even pace" in text
    assert "even pace" not in _within(-7.0)  # told, without advice: elite races start this fast
    many = _within(*[-12.0] * 5, -7.0)
    assert "6 of 6 efforts faded" in many and "A clear fade in power in 5 of 6 efforts: " in many
    assert "even pace" not in _within(-12.0, no_reference=True)  # as the other lines on a fade


def test_no_word_on_pacing_when_the_workout_steps_down():
    def plan(*steps):
        return {"steps": [{"start_s": a, "end_s": b, "target_w": w} for a, b, w in steps]}

    down = _within(-12.0, workout=plan((0, 120, 210), (120, 240, 180), (240, 300, 90)))
    assert "I1 power -12%" in down and "even pace" not in down
    # One step for the whole effort, and the Easy step after it that the effort just touches
    assert "even pace" in _within(-12.0, workout=plan((0, 235, 210), (235, 300, 90)))
    assert "even pace" in _within(-12.0, workout=plan((0, 240, None)))  # no target: no step down


# ---------------------------------------------------------------------- the curve's shape (E2, E3)


def test_fullness_of_a_rectangle_and_a_triangle():
    rectangle = [400] * 20 + [0] * 4
    triangle = [40 * k for k in range(11)] + [40 * k for k in range(9, -1, -1)] + [0] * 3
    assert coach_mod.fullness(rectangle) == 100.0
    assert 45 <= coach_mod.fullness(triangle) <= 55
    assert coach_mod.fullness([0] * 24) is None
    assert coach_mod.fullness([100] * 24) is None  # cut off: the drive runs past the last sample


def test_catch_build_is_the_travel_to_half_the_peak():
    curve = [0, 100, 200, 300, 400, 400, 300, 200, 100, 0] + [0] * 14  # half (200) at sample 2
    assert coach_mod.catch_cm(curve) == round(2 * coach_mod.SAMPLE_CM, 1)
    quicker = [0, 300, 400, 400, 300, 200, 100, 0] + [0] * 16  # half between samples 0 and 1
    assert coach_mod.catch_cm(quicker) < coach_mod.catch_cm(curve)
    assert coach_mod.catch_cm([0] * 24) is None


def test_kleshnevs_force_points_as_share_of_the_drive():
    """A30/A70 (the force reaching 30 and 70 % of its peak) and D70/D30 (the drive left once it falls
    below them), as % of the drive (Kleshnev, The Biomechanics of Rowing, 2.5.2)."""
    triangle = [40 * k for k in range(11)] + [40 * k for k in range(9, -1, -1)] + [0] * 3  # drive: 0-19
    points = coach_mod.force_points(triangle)
    assert points["rise30_pct"] == round(3 / 19 * 100, 1)  # 120 N, 30 % of 400, at sample 3
    assert points["rise70_pct"] == round(7 / 19 * 100, 1)
    assert points["fall70_pct"] == round((19 - 13) / 19 * 100, 1)  # last at 280 N: sample 13
    assert points["fall30_pct"] == round((19 - 17) / 19 * 100, 1)
    front = [0, 300, 500, 600, 600, 560, 500, 440, 380, 300, 220, 140, 60, 0] + [0] * 10
    assert coach_mod.force_points(front)["rise70_pct"] < points["rise70_pct"]  # front-loaded: sooner
    assert coach_mod.force_points([0] * 24) == dict.fromkeys(points)
    assert coach_mod.force_points([100] * 24)["rise70_pct"] is None  # cut off: not read
    assert set(points) <= set(coach_mod.stroke_shape(triangle))


def test_old_sessions_get_the_shape_from_their_saved_curves():
    from oarlink import session_views

    curve = [
        96,
        160,
        208,
        256,
        304,
        336,
        352,
        384,
        400,
        400,
        416,
        416,
        416,
        416,
        384,
        368,
        336,
        304,
        272,
        208,
        144,
        96,
        0,
        0,
    ]  # a real SmartRow stroke (smartrow_sniff2.log)
    old = {
        "intervals": [
            {
                "index": 1,
                "strokes": 40,
                "duration_s": 120,
                "finish_pct": 0,
                "power_w": 180,
                "rating": "good",
                "curve": curve,
                "steady_curve": curve,
            }
        ],
        "fresh_easy": {"curve": curve, "length_cm": 120, "back_share": 0.5},
    }
    view = dict(old)
    session_views.add_shape(view)
    assert 60 < view["easy_shape"]["fullness_pct"] < 75 and 5 < view["easy_shape"]["catch_cm"] < 20
    assert view["intervals"][0]["fullness_pct"] == view["easy_shape"]["fullness_pct"]
    assert view["easy_shape"]["rise70_pct"] is not None
    assert view["intervals"][0]["rise70_pct"] == view["easy_shape"]["rise70_pct"]
    point = session_views.session_point(old)
    assert point["easy_fullness_pct"] == point["effort_fullness_pct"] == view["easy_shape"]["fullness_pct"]
    assert point["easy_catch_cm"] == view["easy_shape"]["catch_cm"]


def test_an_effort_carries_its_shape():
    out = CoachOutput(ftp_w=185)
    r = Rower(out)
    out.clock = lambda: r.t
    r.row(150, 105)
    r.row(40, 190)
    r.row(20, 105)
    i = out.coach.session_summary()["intervals"][0]
    assert i["fullness_pct"] is not None and i["catch_cm"] is not None
    assert i["steady_fullness_pct"] is not None


def test_dips_count_hollows_not_slopes():
    smooth = [0, 100, 200, 300, 400, 400, 300, 200, 100, 0] + [0] * 14
    hollow = [0, 100, 200, 400, 200, 400, 300, 200, 100, 0] + [0] * 14  # a dip of 200 N at sample 4
    assert coach_mod.dips(smooth) == 0.0
    assert coach_mod.dips(hollow) == round((200 - 16) / sum(hollow) * 100, 2)  # less the 16 N step
    stall = [0, 160, 320, 400, 400, 336, 320, 304, 224, 160, 64, 0] + [0] * 12  # steep, flat, steep
    assert coach_mod.dips(stall) > 0
    slow_catch = [0, 16, 48, 112, 208, 336, 400, 352, 256, 128, 0] + [0] * 13  # convex rise: not a dip
    assert coach_mod.dips(slow_catch) == 0.0
    assert coach_mod.dips([0] * 24) is None


def test_every_saved_session_gets_its_dips_from_the_stroke_curves():
    from oarlink import session_views

    smooth = [0, 100, 200, 300, 400, 400, 300, 200, 100, 0] + [0] * 14
    hollow = [0, 100, 200, 400, 200, 400, 300, 200, 100, 0] + [0] * 14
    rows = [[t, 0, 0, 24, 150, 130, 0, 120] for t in range(0, 400, 2)]  # a stroke every 2 s
    curves = {str(k): (hollow if 300 <= rows[k][0] <= 340 else smooth) for k in range(len(rows))}
    record = {
        "columns": ["t", "distance_m", "strokes", "spm", "power_w", "pace_s", "heart_rate", "length_cm"],
        "rows": rows,
        "force_curves": curves,
        "coach": {"intervals": [{"index": 1, "started_at_s": 300.0, "duration_s": 40.0, "strokes": 20}]},
    }
    view = session_views.view(record)
    assert view["intervals"][0]["dips_pct"] > 0  # the effort's strokes have the hollow
    assert view["easy_shape"]["dips_pct"] == 0.0  # Easy (after 2 minutes, away from the effort) does not

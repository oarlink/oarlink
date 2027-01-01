# SPDX-License-Identifier: GPL-3.0-only
"""Getting fitter (fitness.py): the answer on Progress, and the proposals for FTP and maximum heart rate."""

import pytest
from test_coach_page import rowed_session

from oarlink import fitness, session_views
from oarlink.outputs.coach import CoachOutput
from oarlink.session_views import SessionViews, progress_findings

NOW = 1_800_000_000.0
DAY = 86400


def point(days_ago, best20=None, **more):
    bests = {"power_w": {"1200": best20}} if best20 else None
    return {"started_at": NOW - days_ago * DAY, "bests": bests, "distance_m": 5000, **more}


def ftp(points, **numbers):
    return next((p for p in fitness.proposals(points, numbers, NOW) if p["key"] == "ftp_w"), None)


def test_a_better_twenty_minutes_proposes_an_ftp():
    p = ftp([point(3, 200), point(10, 190)], ftp_w=170, ftp_from="settings")
    assert p["value"] == 190 and p["button"] == "Use 190 W" and "not 170 W" in p["text"]
    assert ftp([point(3, 200)], ftp_w=186) is None  # 190 is under 3 % more
    assert ftp([point(43, 200)], ftp_w=170) is None  # too long ago
    assert ftp([point(3, 200)], ftp_w=170, ftp_next_w=190) is None  # taken already, from the next session
    assert ftp([point(3)], ftp_w=170) is None


def test_a_number_of_intervals_icu_is_changed_there():
    p = ftp([point(3, 200)], ftp_w=170, ftp_from="intervals.icu")
    assert p["button"] is None and "intervals.icu" in p["note"]


def test_without_an_ftp_only_hard_work_proposes_one():
    assert ftp([point(3, 110, steady_power_w=100)]) is None
    assert ftp([point(3, 170, steady_power_w=100)])["value"] == 162
    assert ftp([point(3, 170)]) is None  # nothing to judge it by


def test_a_maximum_heart_rate_that_was_passed():
    def high(points, **numbers):
        return fitness.proposals(points, numbers, NOW)

    (p,) = high([point(3, hr_high=186), point(9, hr_high=183)], max_hr=180, max_hr_from="settings")
    assert (p["key"], p["value"], p["button"]) == ("max_hr", 186, "Use 186 bpm")
    assert high([point(3, hr_high=180)], max_hr=180) == []
    assert high([point(3, hr_high=186)]) == []  # none set: nothing was passed
    assert high([point(100, hr_high=186)], max_hr=180) == []
    (p,) = high([point(3, hr_high=186)], max_hr=180, max_hr_from="intervals.icu")
    assert p["button"] is None


def rows(*parts, every=2.0):
    """(seconds, bpm) parts, a stroke every two seconds."""
    out, t = [], 0.0
    for seconds, bpm in parts:
        for _ in range(int(seconds / every)):
            out.append({"t": t, "heart_rate": bpm})
            t += every
    return out


def test_a_heart_rate_counts_when_held():
    assert fitness.held_heart_rate(rows((60, 150), (30, 172), (60, 160))) == 172
    assert fitness.held_heart_rate(rows((60, 150), (10, 210), (60, 160))) == 160  # the strap
    assert fitness.held_heart_rate(rows((60, 150), (60, 240))) == 150
    assert fitness.held_heart_rate(rows((60, None), (10, 150))) is None
    pause = [*rows((14, 170)), {"t": 60.0, "heart_rate": 170}, {"t": 70.0, "heart_rate": 170}]
    assert fitness.held_heart_rate(pause) is None  # not held over the pause
    assert fitness.held_heart_rate([]) is None


def fitter(n=9, **ends):
    points = []
    for i in range(n):
        at = {k: a + (b - a) * i / (n - 1) for k, (a, b) in ends.items()}
        points.append(point(60 - i, at.pop("best20", None), **at))
    return fitness.fitter(points, session_views._trend)


def test_fitter():
    up = fitter(watts_per_beat=(1.0, 1.2), hr_recovery=(20, 30), best20=(150, 180))
    assert up["verdict"] == "You are getting fitter." and len(up["lines"]) == 3
    assert fitter(watts_per_beat=(1.0, 1.0))["verdict"].startswith("About as fit")
    assert fitter(watts_per_beat=(1.2, 1.0))["verdict"].startswith("Not fitter")
    assert fitter(watts_per_beat=(1.2, 1.0), hr_recovery=(20, 30))["verdict"].startswith("Some signs")
    assert fitter(best20=(180, 150))["verdict"].startswith("About as fit")  # easier rows, not a loss
    assert fitter(n=5, watts_per_beat=(1.0, 1.2)) is None  # too few to say
    assert fitter() is None


def test_peak_force_goes_by_the_rower_used_last():
    points = [point(9, source="PM5", effort_peak_n=900), point(8, source="SmartRow", effort_peak_n=500),
              point(7, source="SmartRow", effort_peak_n=600), point(6, source="PM5")]  # fmt: skip
    session_views._one_rowers_force(points)
    assert [p.get("effort_peak_n") for p in points] == [None, 500, 600, None]
    assert "Peak force in efforts went from about 500 N to 600 N." in progress_findings(points, None, NOW)


def test_the_numbers_of_a_saved_session(tmp_path):
    rowed_session(tmp_path)
    (p,) = SessionViews(tmp_path).progress()["sessions"]
    assert p["easy_peak_n"] > 100 and p["effort_peak_n"] >= p["easy_peak_n"]
    assert "source" in p and "hr_high" in p


def test_where_the_maximum_heart_rate_came_from():
    assert CoachOutput(max_hr=190).numbers()["max_hr_from"] == "settings"
    c = CoachOutput()
    assert c.numbers()["max_hr_from"] is None
    c.apply_intervals({"max_hr": 180})
    assert c.numbers()["max_hr_from"] == "intervals.icu"


@pytest.mark.parametrize("person", ["1", "guest"])
def test_the_page_gets_the_proposals(tmp_path, person):
    from oarlink import settings as settings_mod
    from oarlink.web.sessions import Sessions

    s = settings_mod.Settings()
    s.people.current = person
    web = Sessions(
        lambda: {"outputs": {"coach": {"ftp_w": 100}}}, s, tmp_path / "settings.toml", lambda: None
    )
    assert web._coach_numbers() == ({"ftp_w": 100} if person == "1" else None)
    assert fitness.proposals_now([], None) == []

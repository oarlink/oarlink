# SPDX-License-Identifier: GPL-3.0-only
"""Peloton's own band edges, and what a light push does to the Easy reference.

After madooroy's issue #5 (SmartRowBridge commit 6961f40, GPL-3.0): the edges, the light push and the
effort that sags are its tests, in Oarlink's form. The slow warm-up, the steps and the cool-down
came up between the two projects there (SmartRowBridge 5ab2e86 to 7926a66)."""

import random

import pytest
from test_srb_coach import Rower

from oarlink import coach
from oarlink.peloton.calendar import BAND_PCT

# Peloton's row targets, watts: where Easy, Moderate and Challenging start, Challenging's middle, Max
LEVELS = {
    10: (171, 278, 340, 383, 449), 9: (136, 219, 270, 302, 350), 8: (108, 175, 219, 249, 286),
    7: (89, 145, 179, 203, 236), 6: (71, 117, 142, 163, 188), 5: (57, 92, 115, 130, 149),
    4: (46, 75, 92, 104, 120), 3: (36, 58, 71, 81, 94),
}  # fmt: skip


@pytest.mark.parametrize("level", LEVELS)
def test_the_edges_are_pelotons(level):
    easy, moderate, challenging, middle, top = LEVELS[level]
    for watts, edge in zip((easy, moderate, challenging, top), coach.FTP_BOUNDS_PCT, strict=True):
        assert 100 * watts / middle == pytest.approx(edge, abs=2)


def test_a_step_in_the_calendar_has_the_coachs_name():
    c = coach.IntervalCoach(ftp=200)
    for name, pct in BAND_PCT.items():
        assert c.intensity(200 * pct / 100) == name


@pytest.mark.parametrize("rest", [12, 40])
@pytest.mark.parametrize("push", [118, 130])
def test_a_light_push_does_not_hide_the_efforts_after_it(push, rest):
    r = Rower(ftp=185)  # Moderate from 133 W
    r.row(200, 100)
    for watts in (push, 136, 140, 146):
        r.row(30, watts)
        r.row(rest, 100)
    r.row(120, 140)
    r.row(40, 100)
    assert [round(i.power_w) for i in r.coach.intervals] == [136, 140, 146, 140]
    assert r.coach.steady_power() == pytest.approx(100, abs=1)


@pytest.mark.parametrize(("warm_up", "easy"), [(80, 110), (85, 105), (95, 118)])
def test_a_slow_warm_up_does_not_stay_the_easy_reference(warm_up, easy):
    r = Rower(ftp=185)
    r.row(60, warm_up)
    r.row(130, easy)
    assert r.coach.steady_power() == pytest.approx(easy, abs=1)
    assert r.coach.baseline is not None  # and the fresh Easy stroke is learned from it
    r.row(30, 160)
    r.row(40, easy)
    assert [round(i.power_w) for i in r.coach.intervals] == [160]


@pytest.mark.parametrize("steps", [(118, 132), (125,), (118, 125, 132)])
@pytest.mark.parametrize("warm_up", [60, 200])
def test_steps_up_in_a_class_do_not_hide_the_efforts_after_them(warm_up, steps):
    """madooroy, issue #5: two steps taken as Easy climbed into Moderate."""
    r = Rower(ftp=185)
    r.row(warm_up, 100)
    for watts in steps:
        r.row(60, watts)
    for watts in (136, 140, 146):
        r.row(30, watts)
        r.row(30, 100)
    assert [round(i.power_w) for i in r.coach.intervals] == [136, 140, 146]


def test_a_cool_down_is_not_the_easy_reference():
    """madooroy, issue #5."""
    r = Rower(ftp=185)
    r.row(100, 100)
    r.row(30, 150)
    r.row(30, 100)
    r.row(80, 120)
    assert r.coach.steady_power() == pytest.approx(100, abs=1)
    r.row(30, 134)
    r.row(20, 100)
    assert len(r.coach.intervals) == 2


def test_easy_comes_down_again_after_a_push_taken_for_it():
    r = Rower(ftp=250)
    r.row(100, 112)
    r.row(50, 150)
    assert r.coach.steady_power() == pytest.approx(150, abs=1)
    r.row(120, 115)  # under 80 % of 150 W
    assert r.coach.steady_power() == pytest.approx(115, abs=1)


@pytest.mark.parametrize("seed", range(10))
def test_a_warm_up_and_efforts_with_noise(seed):
    random.seed(seed)
    r = Rower(ftp=200)  # Moderate from 144 W
    for n, watts in ((80, 90), (120, 115), (30, 155), (30, 110), (50, 136), (30, 150), (30, 110), (30, 152)):
        for _ in range(n):
            r.row(1, watts + random.gauss(0, 4))
    r.row(40, 110)
    assert len(r.coach.intervals) == 3
    assert r.coach.steady_power() == pytest.approx(110, abs=5)


def test_an_effort_that_sags_is_still_moderate():
    r = Rower(ftp=185)
    r.row(200, 100)
    r.row(10, 137)
    r.row(40, 128)  # under Moderate's 133 W, and still the effort
    assert r.state()["live"]["intensity"] == "Moderate"
    r.row(40, 100)
    assert [i.intensity for i in r.coach.intervals] == ["Moderate"]


def test_without_an_ftp_an_effort_is_at_least_moderate():
    r = Rower()
    r.row(200, 100)
    r.row(30, 127)  # an effort, just short of where Moderate starts against Easy (1.31 x)
    r.row(40, 100)
    assert [i.intensity for i in r.coach.intervals] == ["Moderate"]

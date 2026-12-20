"""The seat's technique measures (technique.py), on the synthetic seat of the phases tests."""

import math

import pytest
from test_srb_phases import BACK, FRONT, seat_readings, stroke_plan

from oarlink import coach_report, phases, technique


def log_rows(plan, readings):
    """Stroke-log rows as the coach builds them, with the seat's top speed in the drive."""
    rows, prev_off, prev_legs = [], None, None
    for s in plan:
        rec_t = s["off"] + 0.4
        seen = [r for r in readings if r[0] <= rec_t]
        ev = phases.stroke_events(seen, s["on"], s["off"], prev_off, prev_legs) or {}
        rows.append(
            (
                rec_t,
                0,
                110.0,
                60 / 3.4,
                0,
                120,
                (0,) * 24,
                0.0,
                s["off"] - s["on"],
                0.0,
                s["on"],
                s["off"],
                ev.get("catch", 0.0),
                ev.get("legs", 0.0),
                ev.get("knees_before") or 0.0,
                0.0,
                0.0,
                ev.get("peak_v", 0.0),
                ev.get("peak_t", 0.0),
            )
        )
        prev_off, prev_legs = s["off"], ev.get("legs")
    return rows


def test_targets_match_the_quiske_guide_at_20_spm():
    # The guide's example for 20-24 spm (Easy): rhythm < 33 %, legs rhythm < 25 %, legs stopped > 38 %
    assert technique.target("rhythm", 20, "easy") == pytest.approx(33.25)
    assert technique.target("legs_rhythm", 20, "easy") == pytest.approx(24.5)
    assert technique.target("legs_stopped", 20, "easy") == pytest.approx(38.0)
    # Challenging, at 20 spm: rhythm 31.25 % (the guide: "32 % or less"), legs stopped 40 %
    assert technique.target("rhythm", 20, "challenging") == pytest.approx(31.25)
    assert technique.target("legs_stopped", 20, "challenging") == pytest.approx(40.0)
    assert technique.target("style", 28, "easy") == pytest.approx(33.1)
    assert technique.target("legs_speed", 20, "easy") == pytest.approx(1.06)


def test_grades_have_a_margin_and_a_direction():
    assert technique.grade("rhythm", 30, 20) == "good"
    assert technique.grade("rhythm", 35, 20) == "near"  # within 3 points over 33.25
    assert technique.grade("rhythm", 37, 20) == "off"
    assert technique.grade("legs_stopped", 39, 20) == "good"
    assert technique.grade("legs_stopped", 35, 20) == "near"  # within 4 points under 38
    assert technique.grade("legs_stopped", 33, 20) == "off"
    assert technique.grade("legs_speed", 1.0, 20) == "near"  # 1.06 - 0.17 < 1.0
    with pytest.raises(ValueError):
        technique.target("seat_timing", 20)


def test_the_peak_speed_of_the_legs_is_found_in_the_drive():
    plan = stroke_plan(n=4)
    rows = log_rows(plan, seat_readings(plan))
    row = rows[2]
    # the synthetic push eases in and out (a half cosine over 0.9 s): top speed in its middle
    expected_v = (FRONT - BACK) * math.pi / (2 * 0.9)
    assert row[phases.I_PEAK_V] == pytest.approx(expected_v, rel=0.08)
    assert row[phases.I_PEAK_T] - row[phases.I_CATCH] == pytest.approx(0.45, abs=0.06)


def test_each_stroke_measured_against_the_next_catch():
    plan = stroke_plan(n=6)  # period 3.4 s: legs 0.9, body 0.25, parked 1.2
    rows = log_rows(plan, seat_readings(plan))
    m = technique.stroke(rows[2], rows[3])
    assert m["spm"] == pytest.approx(60 / 3.4, rel=0.03)
    assert m["rhythm"] == pytest.approx(100 * 1.15 / 3.4, abs=2.5)
    assert m["legs_rhythm"] == pytest.approx(100 * 0.9 / 3.4, abs=2.5)
    assert m["legs_stopped"] == pytest.approx(100 * (0.25 + 1.2) / 3.4, abs=3)
    assert m["style"] == pytest.approx(100 * 0.45 / 1.15, abs=6)
    assert m["legs_speed"] == pytest.approx(1.08, abs=0.1)
    assert technique.stroke(None, rows[0]) is None
    no_seat = rows[3][:12] + (0.0,) * 7
    assert technique.stroke(rows[2], no_seat) is None


def test_session_summary_names_what_to_work_on():
    plan = stroke_plan(n=16, legs=0.7, body=0.2, parked=1.4)  # a sharp drive, a long swing
    rows = log_rows(plan, seat_readings(plan))
    pairs = [(rows[i - 1], rows[i]) for i in range(1, len(rows))]
    s = technique.summarise(pairs, "easy")
    assert s["strokes"] >= technique.MIN_STROKES
    m = s["measures"]
    assert m["rhythm"]["grade"] == "good" and m["rhythm"]["good_pct"] == 100
    assert m["legs_stopped"]["grade"] == "good"
    # the synthetic legs peak at 39 % of the drive, over the 33.1 % aim: style comes after rhythm and swing
    assert m["style"]["grade"] == "off"
    assert s["focus"] == "style"
    text = technique.line(s)
    assert text.startswith("Technique (easy, ") and "Work on: style." in text
    assert technique.summarise(pairs[:5]) is None


def test_live_needs_recent_strokes():
    plan = stroke_plan(n=8)
    rows = log_rows(plan, seat_readings(plan))
    live = technique.live(rows, rows[-1][0] + 1, "moderate")
    assert live["level"] == "moderate" and set(live["measures"]) >= {"rhythm", "legs_rhythm", "style"}
    assert technique.live(rows, rows[-1][0] + 60) is None


def test_the_report_carries_the_technique_line():
    plan = stroke_plan(n=16)
    rows = log_rows(plan, seat_readings(plan))
    s = technique.summarise([(rows[i - 1], rows[i]) for i in range(1, len(rows))])
    record = {"started_at": 1_800_000_000, "coach": {"strokes": 16, "technique": s}}
    assert technique.line(s) in coach_report.report(record)

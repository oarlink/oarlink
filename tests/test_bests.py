"""Bests so far and steadiness (session_views.session_bests, steadiness, new_bests, overall_bests).

Ported from SmartRowBridge's tests/test_bests.py (GPL-3.0, commit 2ae3c23)."""

import random

import pytest

from oarlink import session_views as sv


def row(minutes=30, speed=4.0, power=150, every=3.0, curve=None, jitter=0.0, burst=None):
    """Synthetic strokes: steady speed and power, optionally a faster burst (start_s, end_s, speed, power)."""
    rnd = random.Random(1)
    out, t, d = [], 0.0, 0.0
    base = curve or [0, 100, 250, 400, 480, 450, 350, 200, 80]
    while t <= minutes * 60:
        sp, pw = speed, power
        if burst and burst[0] <= t < burst[1]:
            sp, pw = burst[2], burst[3]
        c = [max(0.0, v + rnd.uniform(-jitter, jitter) * 480) for v in base]
        out.append({"t": round(t, 2), "distance_m": round(d), "power_w": pw, "force_n": c})
        t += every
        d += sp * every
    return out


def test_times_and_power():
    b = sv.session_bests(row())
    assert b["time_s"]["500"] == pytest.approx(125.0, abs=1.0)  # 500 m at 4 m/s
    assert b["time_s"]["5000"] == pytest.approx(1250.0, abs=2.0)
    assert b["power_w"]["1200"] == 150


def test_best_stretch_found_inside_the_row():
    b = sv.session_bests(row(burst=(600, 720, 5.0, 300)))
    assert b["time_s"]["500"] == pytest.approx(102.0, abs=3.0)  # mostly inside the faster 2 minutes
    assert b["power_w"]["60"] == 300


def test_short_row_has_no_long_bests():
    b = sv.session_bests(row(minutes=4))
    assert "500" in b["time_s"] and "2000" not in b["time_s"] and "1200" not in b["power_w"]


def test_distance_reset_splits():
    strokes = row(minutes=5) + [{**s, "t": s["t"] + 400} for s in row(minutes=5)]
    assert "2000" not in sv.session_bests(strokes)["time_s"]  # never across the reset


def test_identical_curves_score_100():
    assert sv.steadiness(row(), 150) == 100.0


def test_uneven_curves_score_lower():
    steady, uneven = sv.steadiness(row(jitter=0.02), 150), sv.steadiness(row(jitter=0.10), 150)
    assert steady > uneven and uneven < 100


def test_only_easy_strokes_and_enough_of_them():
    assert sv.steadiness(row(), None) is None
    assert sv.steadiness(row(minutes=2), 150) is None  # under 30 pairs after the first minute
    assert sv.steadiness(row(power=300), 150) is None  # none near the steady power


def test_last_row_beats_earlier():
    pts = [
        {"id": "a", "started_at": 1, "bests": {"time_s": {"500": 120.0}, "power_w": {"60": 250}}},
        {"id": "b", "started_at": 2, "bests": {"time_s": {"500": 110.5}, "power_w": {"60": 240}}},
    ]
    assert sv.new_bests(pts) == ["500 m in 1:50.5"]
    over = sv.overall_bests(pts)
    assert over["time_s"]["500"]["id"] == "b" and over["power_w"]["60"]["id"] == "a"


def test_long_distances_once_rowed():
    half = sv.session_bests(row(minutes=90))["time_s"]  # 21.6 km at 4 m/s
    assert half["6000"] == pytest.approx(1500, abs=2) and half["10000"] == pytest.approx(2500, abs=2)
    assert half["21097"] == pytest.approx(5274, abs=3) and "42195" not in half


def test_long_bests_in_words():
    def point(name, at, times):
        return {"id": name, "started_at": at, "bests": {"time_s": times}}

    before = {"10000": 2700.0, "21097": 6000.0, "42195": 12600.0}
    after = {"10000": 2579.6, "21097": 5999.7 - 60, "42195": 12245.0}
    assert sv.new_bests([point("a", 1, before), point("b", 2, after)]) == [
        "10 km in 43:00", "half marathon in 1:39:00", "marathon in 3:24:05"
    ]  # fmt: skip


def test_first_row_sets_no_new_best():
    assert sv.new_bests([{"id": "a", "started_at": 1, "bests": {"time_s": {"500": 1}}}]) == []


def test_a_saved_session_view_has_its_bests():
    rows = row(minutes=10)
    record = {
        "columns": ["t", "distance_m", "power_w"],
        "rows": [[s["t"], s["distance_m"], s["power_w"]] for s in rows],
        "force_curves": {str(k): s["force_n"] for k, s in enumerate(rows)},
        "coach": {"steady_power_w": 150, "intervals": []},
    }
    v = sv.view(record)
    assert v["bests"]["time_s"]["500"] == pytest.approx(125.0, abs=1.0) and v["steadiness"] == 100.0

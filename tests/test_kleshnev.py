"""Kleshnev's numbers for the session summary (kleshnev.py)."""

from __future__ import annotations

import pytest

from oarlink import kleshnev


def row(t, dist, power=140.0, spm=24.0, length=127, drive=0.9, peak=500):
    curve = tuple([0, peak // 2, peak, peak // 2, 0])
    return (t, dist, power, spm, 120, length, curve, drive)


def easy_log(n=80, dt=2.5):
    # strokes after the warm-up (rhythm.WARMUP_S) count as Easy rowing
    return [
        row(i * dt, i * 10, spm=24 + (0.5 if i % 2 else -0.5), peak=500 + (20 if i % 3 else -20))
        for i in range(n)
    ]


def test_handle_drag_factor_work_and_variation():
    k = kleshnev.session_numbers(easy_log(), [], weight_kg=80)
    assert k["hdf"] == pytest.approx(140 / (1.27 / 0.9) ** 3, abs=0.1)
    assert k["work_per_stroke_j"] == 350  # 140 W x 60 / 24
    assert 1.5 < k["rate_var_pct"] < 2.5 and k["force_var_pct"] is not None
    # Kleshnev's 3.5-5 N/kg is the average force over the drive, not the peak
    assert k["avg_force_n"] < k["peak_force_n"]
    assert k["force_per_kg"] == pytest.approx(k["avg_force_n"] / 80, abs=0.01)
    # the same work per stroke at 28/min: 350 x 28 / 60 W
    assert k["at_rate"]["28"]["power_w"] == round(350 * 28 / 60)
    lines = kleshnev.findings(k)
    assert any("Handle drag factor" in x for x in lines) and any("N per kg" in x for x in lines)


def test_the_drive_timed_with_the_seat_gives_the_handle_drag_factor():
    log = [(*r[:7], 0.0) for r in easy_log()]  # no rower sends a drive time itself
    assert kleshnev.session_numbers(log, [])["hdf"] is None
    k = kleshnev.session_numbers(log, [], drives={r[0]: 0.9 for r in log})
    assert k["hdf"] == pytest.approx(140 / (1.27 / 0.9) ** 3, abs=0.1)


def test_a_pause_does_not_count_as_variation():
    log = easy_log()
    even = kleshnev.session_numbers(log, [])["rate_var_pct"]
    log[60] = row(log[60][0], log[60][1], spm=8)
    assert kleshnev.session_numbers(log, [])["rate_var_pct"] == pytest.approx(even, abs=0.1)


def test_the_legs_share_comes_from_the_seat_travel():
    log = easy_log()
    travel = {r[0]: 43.0 for r in log}
    assert kleshnev.session_numbers(log, [], travel)["legs_share_pct"] == pytest.approx(
        43 / 127 * 100, abs=0.1
    )
    assert kleshnev.session_numbers(log, [])["legs_share_pct"] is None


def test_a_2k_test_gets_its_splits_rate_and_weight_correction():
    # 2,000 m in 200 strokes of 10 m, the first 500 m faster
    log, t = [], 0.0
    for i in range(201):
        log.append(row(t, i * 10, spm=32))
        t += 1.8 if i < 50 else 2.0
    k = kleshnev.session_numbers(log, [], weight_kg=80)
    test = k["test"]
    assert test["distance_m"] == 2000 and test["suits_spm"] == 34
    assert test["splits_pct"][0] < 0 < test["splits_pct"][1]
    assert test["weight_corrected_s"] == pytest.approx(test["time_s"] / (80 / 122.5) ** 0.222, abs=0.2)
    assert any("Winners rowed" in x for x in kleshnev.findings(k))

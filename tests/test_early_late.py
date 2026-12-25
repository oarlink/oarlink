"""A long row's first minutes against its last (early_late.py)."""

import pytest

from oarlink import early_late


def row(minutes=35, late=None, pause_at=None, period=3.0, **first):
    """Stroke-log rows: `first` figures, and `late` from between the two windows on."""
    out, t = [], 1000.0
    for k in range(int(minutes * 60 / period)):
        now = {"power": 140, "spm": 20.0, "hr": 140, "length": 135.0, "peak": 500, **first}
        if late and k * period > minutes * 33:
            now.update(late)
        force = tuple(round(now["peak"] * (1 - abs(i - 12) / 14)) for i in range(26))
        out.append((t, k * 10.0, now["power"], now["spm"], now["hr"], now["length"], force))
        t += period
        if pause_at and abs(k * period - pause_at * 60) < period / 2:
            t += 600
    return out


def test_a_stroke_that_held():
    found = early_late.compare(row())
    assert found["verdict"] == "held" and found["same_power"]
    [line] = early_late.findings(found)
    assert line == (
        "The last 15 minutes against minutes 3 to 18, at about the same power (140 and 140 W): "
        "your stroke held, peak force +0% (500 to 500 N), stroke rate 20.0 to 20.0."
    )


def test_a_stroke_that_faded():
    found = early_late.compare(row(late={"peak": 440, "spm": 21.8, "hr": 156}))
    assert found["verdict"] == "faded" and found["faded"] == ["lighter, quicker strokes"]
    assert found["change"]["peak_pct"] == pytest.approx(-12.0)
    assert found["change"]["hr_per_watt_pct"] == pytest.approx(11.4, abs=0.1)
    [line] = early_late.findings(found, efforts=3)
    assert (
        "your stroke faded" in line and "(500 to 440 N)" in line and "The intervals don't show this" in line
    )
    [line] = early_late.findings(found, newtons=False)
    assert " N)" not in line and "intervals" not in line


def test_not_compared():
    assert early_late.compare(row(minutes=25)) is None  # too short
    assert early_late.compare([]) is None
    # the end at another power: the figures, no verdict and nothing said
    found = early_late.compare(row(late={"power": 152}), 145)
    assert found and found["verdict"] is None and early_late.findings(found) == []
    assert early_late.findings(None) == []
    # ten minutes of pause in the first quarter of an hour
    assert early_late.compare(row(minutes=40, pause_at=8)) is None


def test_intervals_dont_move_what_is_compared():
    """Half the strokes are efforts: those near the Easy power are taken."""
    log = [(*r[:2], 240, *r[3:]) if (k // 40) % 2 else r for k, r in enumerate(row(minutes=45, period=2.5))]
    found = early_late.compare(log, 140)
    assert found["early"]["power_w"] == 140 == found["late"]["power_w"]


def test_without_heart_rate_or_length():
    found = early_late.compare(row(hr=0, length=0))
    assert found["change"]["hr_per_watt_pct"] is None and found["change"]["length_cm"] is None

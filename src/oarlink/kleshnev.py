# SPDX-License-Identifier: GPL-3.0-only
"""Numbers after Valery Kleshnev, *The Biomechanics of Rowing* (2nd ed.), for the session summary.

Proposals C, D, E, H, I and J of the comparison with the coach (21 Dec 2026); B (the force
curve's features) is in coach.py, and F and G (catch and finish timing) wait for a sensor on the
body. His numbers come from rowing on the water and from ergometers with a damper: on a WaterRower
they are a guide, not a verdict, and the summary says so.

- C, Handle Drag Factor (his 2.6): power / (stroke length / drive time)^3, how heavy the handle
  feels. Boats: about 86 for a single, 72 for a double, 47 for an eight; a low rate feels heavier.
- D, variation (3.3.3): stroke rate SD / mean, about 1 % for the best, 4-5 % for beginners;
  handle force 6-13 %; strokes outside 2 SD are left out, as he does. Average force over the drive
  per kg of body weight: about 3.5-5 N/kg on the water (3.3.2), some 25 % more on an ergometer (5.1).
- E, the legs' share of the stroke length (3.3.2, 5.1): seat travel / stroke length; 34-35 % on the
  water. On a fixed ergometer he gives a leg drive 4-6 % longer and a stroke 11-12 % shorter: about
  40 % (our conversion).
- H, weight-corrected time (5.2): time / (weight / 122.5 kg)^k, k 0.222 for 2 and 5 km, 0.25 for
  1 km, 0.33 for 500 m (Concept2 uses the same formula).
- I, work per stroke (2.2.1, 2.6.3, 7.3): power = work per stroke x rate / 60. At the same work
  per stroke a higher rate gives more power; the pace that goes with it is worked out with
  Concept2's pace and power relation (watts = 2.8 / (pace per metre)^3).
- J, a 2 km piece (7.4): winners' 500 m splits about +3, -1, -2, 0 % against their average (more
  even now: +2, -1, -1.5, +0.5); and the rate that suits a distance (8.1): 500 m about 40/min,
  2 km 34, 5 km 31, 6 km 30, 20 km 27.
"""

from __future__ import annotations

import statistics
from typing import Any

from . import rhythm

I_TIME, I_DIST, I_POWER, I_SPM, I_LENGTH, I_FORCE, I_DRIVE = 0, 1, 2, 3, 5, 6, 7
HEAVY_WEIGHT_KG = 122.5
WEIGHT_EXPONENT = {500: 0.33, 1000: 0.25, 2000: 0.222, 5000: 0.222}
WINNERS_2K = (3.0, -1.0, -2.0, 0.0)  # % per 500 m against the average pace (Kleshnev 7.4)
RATE_FOR = {500: 40, 2000: 34, 5000: 31, 6000: 30, 20000: 27}  # strokes/min (Kleshnev 8.1)
MIN_STROKES = 20  # fewer Easy strokes: no numbers


def _median(xs: list[float]) -> float | None:
    return float(statistics.median(xs)) if xs else None


def _cv_pct(xs: list[float]) -> float | None:
    if len(xs) < MIN_STROKES:
        return None
    m, sd = statistics.fmean(xs), statistics.pstdev(xs)
    xs = [x for x in xs if abs(x - m) <= 2 * sd]  # a pause or a missed stroke is not his variation
    m = statistics.fmean(xs)
    return round(statistics.pstdev(xs) / m * 100, 1) if m else None


def hdf(row: tuple[Any, ...], drives: dict[float, float] | None = None) -> float | None:
    """Handle Drag Factor of one stroke: W / (m/s)^3, from its power, length and drive time (the
    rower's own, or else the one timed with the seat sensor: `drives`, by the stroke's time)."""
    power, length_cm = row[I_POWER], row[I_LENGTH]
    drive_s = row[I_DRIVE] or (drives or {}).get(row[I_TIME])
    if not power or not length_cm or not drive_s or drive_s <= 0:
        return None
    speed = length_cm / 100 / drive_s
    return power / speed**3 if speed > 0 else None


def average_force(row: tuple[Any, ...]) -> float | None:
    """The mean force over the drive, N (the samples are evenly spaced along the handle's way)."""
    from .coach import drive_end

    force = row[I_FORCE]
    return float(statistics.fmean(force[: drive_end(force) + 1])) if force and max(force) > 0 else None


def work_per_stroke(row: tuple[Any, ...]) -> float | None:
    """J per stroke, from power and rate."""
    return row[I_POWER] * 60 / row[I_SPM] if row[I_POWER] and row[I_SPM] else None


def pace_for_power(watts: float) -> float:
    """s per 500 m for a power, Concept2's relation."""
    return float(500 * (2.8 / watts) ** (1 / 3))


def weight_corrected(time_s: float, distance_m: int, weight_kg: float) -> float | None:
    k = WEIGHT_EXPONENT.get(distance_m)
    if not k or not weight_kg:
        return None
    return float(time_s / (weight_kg / HEAVY_WEIGHT_KG) ** k)


def _within(log: list[tuple[Any, ...]], start_s: float, end_s: float) -> list[tuple[Any, ...]]:
    t0 = log[0][I_TIME]
    return [r for r in log if start_s <= r[I_TIME] - t0 <= end_s]


def split_shares(
    log: list[tuple[Any, ...]], distance_m: int = 2000, split_m: int = 500
) -> list[float] | None:
    """Each 500 m's pace against the average, %, when the log is one continuous piece of about
    distance_m (the session's distance from its first stroke)."""
    if len(log) < 20:
        return None
    d0 = log[0][I_DIST]
    total = log[-1][I_DIST] - d0
    if not distance_m * 0.98 <= total <= distance_m * 1.03:
        return None
    times = []
    for k in range(1, distance_m // split_m + 1):
        mark = d0 + k * split_m
        row = next((r for r in log if r[I_DIST] >= mark), log[-1])
        times.append(row[I_TIME])
    starts = [log[0][I_TIME], *times[:-1]]
    splits = [b - a for a, b in zip(starts, times, strict=True)]
    mean = statistics.fmean(splits)
    return [round((s / mean - 1) * 100, 1) for s in splits] if mean else None


def session_numbers(
    log: list[tuple[Any, ...]],
    intervals: list[dict[str, Any]],
    seat_travel: dict[float, float] | None = None,
    weight_kg: float = 0.0,
    drives: dict[float, float] | None = None,
    newtons: bool = True,
) -> dict[str, Any] | None:
    """Kleshnev's numbers for a session: Easy rowing, and each effort's handle drag factor. Without
    `newtons` (a rower whose force has no unit) no forces, only how much the peak varies."""
    if not log:
        return None
    easy = [r for _, r in rhythm.easy_pairs(log, intervals)]
    if len(easy) < MIN_STROKES:
        easy = list(log)  # a short or all-effort session: all strokes
    out: dict[str, Any] = {}
    h = [x for r in easy if (x := hdf(r, drives))]
    out["hdf"] = round(statistics.median(h), 1) if h else None
    out["rate_var_pct"] = _cv_pct([r[I_SPM] for r in easy if r[I_SPM]])
    peaks = [max(r[I_FORCE]) for r in easy if r[I_FORCE]]
    out["force_var_pct"] = _cv_pct(peaks)
    peak = _median(peaks) if newtons else None
    out["peak_force_n"] = round(peak) if peak else None
    mean = _median([x for r in easy if (x := average_force(r))]) if newtons else None
    out["avg_force_n"] = round(mean) if mean else None
    out["force_per_kg"] = round(mean / weight_kg, 2) if mean and weight_kg else None  # the average force
    if seat_travel:
        shares = [
            seat_travel[r[I_TIME]] / r[I_LENGTH] * 100
            for r in easy
            if r[I_TIME] in seat_travel and r[I_LENGTH]
        ]
        out["legs_share_pct"] = round(statistics.median(shares), 1) if len(shares) >= MIN_STROKES else None
    else:
        out["legs_share_pct"] = None
    wps = [x for r in easy if (x := work_per_stroke(r))]
    spm = _median([r[I_SPM] for r in easy if r[I_SPM]])
    if wps and spm:
        w = _median(wps)
        assert w is not None
        out["work_per_stroke_j"] = round(w)
        out["at_rate"] = {
            str(rate): {"power_w": round(w * rate / 60), "pace_s": round(pace_for_power(w * rate / 60), 1)}
            for rate in (20, 24, 28, 32)
        }
        out["easy_spm"] = round(spm, 1)
    efforts = []
    for i in intervals:
        if "started_at_s" not in i:
            continue
        rows = _within(log, i["started_at_s"], i["started_at_s"] + i["duration_s"])
        hs = [x for r in rows if (x := hdf(r, drives))]
        efforts.append({"index": i.get("index"), "hdf": round(statistics.median(hs), 1) if hs else None})
    out["efforts"] = efforts
    total_m = log[-1][I_DIST] - log[0][I_DIST]
    time_s = log[-1][I_TIME] - log[0][I_TIME]
    for dist in (500, 1000, 2000, 5000):
        if dist * 0.98 <= total_m <= dist * 1.03:
            out["test"] = {
                "distance_m": dist,
                "time_s": round(time_s, 1),
                "weight_corrected_s": round(c, 1)
                if (c := weight_corrected(time_s, dist, weight_kg))
                else None,
                "spm": round(statistics.fmean([r[I_SPM] for r in log if r[I_SPM]]), 1),
                "suits_spm": RATE_FOR.get(dist),
                "splits_pct": split_shares(log, dist) if dist == 2000 else None,
            }
            break
    return out


def findings(k: dict[str, Any] | None) -> list[str]:
    """The session summary's lines (they say the norms come from rowing on the water)."""
    if not k:
        return []
    lines = []
    if k.get("hdf"):
        lines.append(
            f"Handle drag factor {k['hdf']:.0f} in Easy rowing: how heavy the handle feels; Kleshnev gives "
            "about 86 for a single, 72 for a double and 47 for an eight (lower rates feel heavier)."
        )
    if k.get("rate_var_pct") is not None:
        line = (
            f"Stroke rate varied {k['rate_var_pct']:.1f} % in Easy rowing "
            "(Kleshnev: about 1 % for the best, 4-5 % for beginners)"
        )
        if k.get("force_var_pct") is not None:
            line += f"; peak force {k['force_var_pct']:.0f} % (his range 6-13 %)"
        lines.append(line + ".")
    if k.get("force_per_kg") and k.get("avg_force_n"):
        lines.append(
            f"Average force over the drive {k['avg_force_n']} N, {k['force_per_kg']:.1f} N per kg "
            "(Kleshnev: 3.5-5 on the water, some 25 % more on an ergometer)."
        )
    if k.get("legs_share_pct"):
        lines.append(
            f"The legs give {k['legs_share_pct']:.0f} % of the stroke length "
            "(Kleshnev: about a third on the water; by his figures some 40 % on a fixed ergometer)."
        )
    if k.get("work_per_stroke_j") and k.get("at_rate"):
        r = k["at_rate"]
        lines.append(
            f"Work per stroke {k['work_per_stroke_j']} J at {k['easy_spm']:.0f}/min. "
            f"The same strokes at 24/min would give {r['24']['power_w']} W ({_pace(r['24']['pace_s'])}), "
            f"at 28/min {r['28']['power_w']} W ({_pace(r['28']['pace_s'])})."
        )
    t = k.get("test")
    if t:
        line = f"{t['distance_m']} m in {_clock(t['time_s'])} at {t['spm']:.0f}/min"
        if t.get("suits_spm"):
            line += f" (Kleshnev's rate for this distance: about {t['suits_spm']}/min)"
        if t.get("weight_corrected_s"):
            line += f"; weight-corrected {_clock(t['weight_corrected_s'])}"
        lines.append(line + ".")
        if t.get("splits_pct"):
            s = ", ".join(f"{x:+.1f}" for x in t["splits_pct"])
            lines.append(
                f"500 m splits against your average: {s} %. "
                "Winners rowed about +3, -1, -2, 0 % (now more even: +2, -1, -1.5, +0.5)."
            )
    return lines


def _pace(s: float) -> str:
    return f"{int(s // 60)}:{s % 60:04.1f}/500 m"


def _clock(s: float) -> str:
    return f"{int(s // 60)}:{s % 60:04.1f}"

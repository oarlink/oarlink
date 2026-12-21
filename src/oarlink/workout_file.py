# SPDX-License-Identifier: GPL-3.0-only
"""A FIT workout file from the next session Claude's report suggests (open point 12, 21 Dec 2026).

Claude gives the steps as minutes in one of the session's power zones (Recovery, Easy, Moderate,
Challenging, Max: coach.intensity_bands, saved with each session as power_bands), with a stroke
rate if it matters. Each step becomes a FIT workout step with that zone's watts as its target and
the rate as its second target; workout.read_fit reads it back as any workout from intervals.icu.
Put in the workouts folder, it starts with the next stroke (workout.py).
"""

from __future__ import annotations

from typing import Any

from .fit import FILE_ID, FitWriter

FILE_WORKOUT = 5
SPORT_ROWING, SUB_SPORT_INDOOR_ROWING = 15, 14
DUR_TIME = 0
TARGET_POWER, TARGET_CADENCE = 4, 3
INTENSITY = {"Recovery": 1, "Easy": 0, "Moderate": 0, "Challenging": 0, "Max": 0}  # 1: rest, 0: active
OPEN_TOP = 1.3  # the Max zone has no top: up to 30 % above its floor
OPEN_FLOOR = 0.7  # Recovery has no floor: from 70 % of its top


def zone_watts(bands: list[list[Any]], zone: str) -> tuple[int, int] | None:
    for name, lo, hi in bands:
        if name == zone:
            if lo is None and hi is None:
                return None
            low = lo if lo is not None else hi * OPEN_FLOOR
            high = hi if hi is not None else lo * OPEN_TOP
            return round(low), round(high)
    return None


def workout_file(name: str, steps: list[dict[str, Any]], bands: list[list[Any]], serial: int = 1) -> bytes:
    """The FIT workout: steps of {"minutes", "zone", "spm" (0: free), "note"}."""
    usable = [s for s in steps if (s.get("minutes") or 0) > 0]
    if not usable:
        raise ValueError("no steps with a duration")
    w = FitWriter()
    w.add(FILE_ID, type=FILE_WORKOUT, manufacturer=255, product=1, serial_number=serial)
    w.add(
        26,
        sport=SPORT_ROWING,
        sub_sport=SUB_SPORT_INDOOR_ROWING,
        num_valid_steps=len(usable),
        wkt_name=name[:31],
    )
    for i, step in enumerate(usable):
        watts = zone_watts(bands, step.get("zone", ""))
        spm = int(step.get("spm") or 0)
        label = f"{step.get('zone', '')} {step.get('note', '')}".strip()[:31]
        w.add(
            27,
            message_index=i,
            wkt_step_name=label or None,
            duration_type=DUR_TIME,
            duration_value=round(float(step["minutes"]) * 60_000),
            target_type=TARGET_POWER if watts else 2,  # 2: open
            target_value=0 if watts else None,
            custom_target_value_low=1000 + watts[0] if watts else None,
            custom_target_value_high=1000 + watts[1] if watts else None,
            intensity=INTENSITY.get(step.get("zone", ""), 0),
            secondary_target_type=TARGET_CADENCE if spm else None,
            secondary_custom_target_value_low=spm - 1 if spm else None,
            secondary_custom_target_value_high=spm + 1 if spm else None,
        )
    return w.to_bytes()

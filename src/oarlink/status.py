# SPDX-License-Identifier: GPL-3.0-only
"""A small status file for whatever wants to show what Oarlink is doing (the web page).

Once a second, and right after each stroke, Oarlink writes /run/oarlink/status.json (in
RAM, so no SD card wear). Readers never talk to Oarlink directly, and Oarlink does not
depend on anyone reading it. After SmartRowBridge's status.py (GPL-3.0).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .metrics import Metrics

DEFAULT_PATH = Path("/run/oarlink/status.json")
VERSION = 1


@dataclass
class Status:
    source: str
    source_connected: bool
    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def build(status: Status, metrics: Metrics | None, now: float | None = None) -> dict[str, Any]:
    m: dict[str, Any] | None = None
    if metrics is not None:
        m = {
            "state": metrics.state.value,
            "distance_m": round(metrics.distance_m, 1),
            "strokes": metrics.strokes,
            "elapsed_s": round(metrics.elapsed_s, 1),
            "energy_kcal": round(metrics.energy_kcal, 1),
            "stroke_rate_spm": metrics.stroke_rate_spm,
            "pace_s_per_500m": metrics.pace_s_per_500m,
            "power_w": metrics.power_w,
            "avg_power_w": _round(metrics.avg_power_w),
            "avg_pace_s_per_500m": _round(metrics.avg_pace_s_per_500m),
            "heart_rate_bpm": metrics.heart_rate_bpm,
            "heart_rate_source": metrics.heart_rate_source,
            "temperature_c": metrics.temperature_c,
            "force_curve_n": list(metrics.force_curve_n),
        }
    return {
        "version": VERSION,
        "time": time.time() if now is None else now,
        "source": {"name": status.source, "connected": status.source_connected},
        "outputs": status.outputs,
        "metrics": m,
    }


def write(path: Path, data: dict[str, Any]) -> None:
    """Replace the file in one step, so a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None

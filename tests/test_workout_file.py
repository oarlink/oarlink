"""The next workout from Claude's report as a FIT workout file (workout_file.py)."""

from __future__ import annotations

from oarlink import workout
from oarlink.workout_file import workout_file

BANDS = [
    ["Recovery", None, 104],
    ["Easy", 104, 159],
    ["Moderate", 159, 212],
    ["Challenging", 212, 268],
    ["Max", 268, None],
]


def test_it_reads_back_as_a_workout(tmp_path):
    steps = [
        {"minutes": 10, "zone": "Easy", "spm": 0, "note": "warm up"},
        {"minutes": 4, "zone": "Challenging", "spm": 26, "note": ""},
        {"minutes": 2, "zone": "Recovery", "spm": 0, "note": ""},
        {"minutes": 0, "zone": "Easy", "spm": 0, "note": "no duration: left out"},
    ]
    path = tmp_path / "next.fit"
    path.write_bytes(workout_file("Next: 4 min Challenging", steps, BANDS))
    w = workout.read_fit(str(path))
    assert w.name == "Next: 4 min Challenging" and len(w.steps) == 3
    first, hard, rest = w.steps
    assert (first.kind, first.length) == ("time", 600) and (first.low_w, first.high_w) == (104, 159)
    assert (hard.low_w, hard.high_w) == (212, 268) and (hard.spm_low, hard.spm_high) == (25, 27)
    assert rest.high_w == 104 and rest.low_w == round(104 * 0.7)

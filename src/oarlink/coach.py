# SPDX-License-Identifier: GPL-3.0-only
"""Interval coach: finds harder efforts automatically and judges their force curves.

Ported whole from SmartRowBridge's coach.py (GPL-3.0, commit 7053228): what follows is its own
description, and its thresholds and calibration notes are kept as they were. "The pulley" is the
SmartRow pulley; "the screens" are SmartRowBridge's (in Oarlink: the web page).
What changed for Oarlink: the stroke comes from the session manager's Metrics (outputs/coach.py
builds the StrokeCurve), the saved Easy stroke and what is learned from past rows come from
Oarlink's saved sessions (coach_history.py), and planned workouts are read without fit-tool.

Fed one StrokeCurve per completed stroke (outputs/coach.py).

- Steady state: a rolling reference of your normal rowing (power, stroke length and
  the average force curve), learned from the last STEADY_WINDOW steady strokes.
- Interval detection: an effort starts when the median power of the last few strokes
  rises well above the steady reference, and ends when it falls back. Short bursts
  are ignored, and the strokes just after an effort (recovery) never teach the
  steady reference.
- Live cue, during an effort: compares the last few strokes' curve shape with your
  steady curve, and says what to do in two words, naming a part of the stroke, never a
  muscle: STRONGER FINISH ("finish") when less of the force comes in the back half of the
  drive than in steady rowing, EARLIER PUSH ("legs") when the force builds later in the
  drive, LONGER STROKES ("length") when strokes get clearly shorter, BETTER TRANSITION
  ("transition") when the force stalls just after the peak on several of the last few strokes
  (see stall_at), otherwise LOOKS GOOD.
  (The internal names are kept so saved sessions still read.)
- Summary, after each effort: its average curve, peak force, stroke length, finish
  share and where the force peaks (and how consistently), and how even its strokes were
  (consistency), all against the Easy rowing just before it (the last LOCAL_EASY Easy
  strokes). Not against the fresh Easy stroke from the start of the row: your Easy stroke
  itself changes over a row (Oct 2026: its finish down 3-16 % from the first minutes to the
  last), and against the early stroke an effort late in the row read as a -15 % finish when
  it held the shape you were rowing at the time (-2 to -4 %). That change is reported on its
  own (easy_drift), and the fresh stroke still coaches the Easy rowing. Also logged, so it lands in the session record. Summaries describe (a late
  push, a fading finish); only the live cues instruct.

The pulley measures the total force on the strap, and different causes look alike (an
early arm pull, for one, can pass for a strong push off the catch), so nothing here says
which muscles did what: a cue flags a change against your own steady rowing, and a video
of the effort shows what changed. (Thanks to Jaap van Ekris, Open Rowing Monitor.)

Stroke power is work x rate / 60 for that stroke. The pulley's own instantaneous
power lags a stroke behind, which would blur where an effort starts and ends.

The force samples are taken at fixed distances along the stroke (about every 5.8 cm of
handle travel), not at fixed times: across 2,952 real strokes the last sample with force
tracks stroke length (correlation 0.97: about sample 17 at 100 cm, 20 at 120 cm), not
stroke rate. So every shape measure works on the stroke's own drive, from the catch to
its last sample with force (drive_end): a shorter stroke then shows as LONGER STROKES
only, not also as a weaker finish. (An earlier version split every stroke at sample 12;
on a 45-minute session three efforts with strokes 2-3 % shorter then read as a -15 %
finish, when against their own length their finish was within 1 % of steady.)

Calibrated on six real sessions (2,952 strokes, 15 efforts):
- finish: the back-half share varies about 6.6 % from stroke to stroke; efforts ranged
  from -9 % to +4 % against steady. Thresholds: cue below -12 %, summary colours at
  -5 % and -12 %.
- push: the centre of force (as % of the drive) varies about 2 % from stroke to stroke;
  no effort's average moved more than 2.3 % from steady. The cue sits at 3 % later,
  untested on a real late stroke so far.
- peak spread: where each stroke's force peaks (the centre of the samples within 10 % of
  its maximum, so a flat top doesn't jump about), as % of the drive, and its standard
  deviation over the interval: 2-5 % in these sessions. Suggested by Jaap van Ekris, who
  found the peak's stroke-to-stroke variability telling in his own rowing.
- transition: a stall just after the peak, where the force stops falling for a sample or more and
  then drops again (stall_at). Spotted by Jaap van Ekris on a chart of one effort's strokes; none of
  the single-number measures moved, and averaged curves smooth it away, so it is counted stroke
  by stroke. Over five sessions it sat at the same place every day (about 70 cm of handle travel,
  85-90 % of peak force): on 3-6 % of Easy strokes, and up to 46 % of an effort's (Oct 29, I5).
  Coaching sources put dips like this at a handover (legs to back, or back to arms). Kleshnev (The
  Biomechanics of Rowing, 2nd ed., 4.1.6) puts the legs-to-back handover at the "transition point",
  knees about square and the handle over the feet: open the body from there, not before, as body and
  legs working at once make the thigh muscles pull against each other; his case studies show such a
  stroke with a hump in its force curve (3.1.4). The cue's advice follows him. The pulley reports force in 16 N steps, which is coarse here: the drops
  around a stall are two or three steps. Checked against each stroke's own smooth fit (a degree-4
  polynomial, rounded to 16 N): in efforts that finds 0-4 % stalls against 9-46 % in the real strokes,
  so those are real; in Easy rowing (less force, so coarser steps) 7 % against 6 % real, rounding
  only. So BETTER TRANSITION is an effort cue; Easy rowing gets none.
- consistency (also after Jaap van Ekris: smoothness and consistency are what matter): how
  much each stroke's curve (scaled to its own peak) differs from the one before (RMS over the
  drive), against the same in the Easy rowing before the effort, plus the spread of stroke
  length and any clearly short strokes. Over five sessions (21 efforts) efforts ran 0.72-1.20x
  their Easy rowing; the two flagged (1.68x and 1.90x, length spread 15 and 12 cm against 2-4)
  each had a couple of strokes cut 30-40 cm short and uneven power. A deliberately eased finish
  (Oct 29, I3) did not show in the finish measure against the Easy rowing before it (-3 %, as
  an ordinary Moderate effort that day): with 24 samples a stroke can change in ways the curve
  can't separate from normal effort-to-effort variation.

Stroke length is judged as a percentage of the steady stroke, so tall and short rowers
are treated alike. CoachSettings holds what a rower may want to change (how much harder
an effort must be, the longest effort to count, and how readily the cues speak up);
its defaults are the calibrated values. These all came from one rower's sessions.
"""

from __future__ import annotations

import copy
import logging
import math
import statistics
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .protocols.smartrow import FORCE_SAMPLES as FORCE_SAMPLES

log = logging.getLogger(__name__)


@dataclass
class StrokeCurve:
    """One completed stroke: its force curve plus the metrics current when it finished (as
    SmartRowBridge's protocol.StrokeCurve). Times are the session manager's clock (Metrics.time)."""

    time: float
    force_n: list[int] = field(default_factory=list)  # FORCE_SAMPLES values, catch -> finish
    power_w: float = 0.0
    stroke_rate_spm: float = 0.0
    stroke_length_cm: float = 0.0
    work_j: float = 0.0
    stroke_count: int = 0
    heart_rate_bpm: int = 0  # 0 = none
    distance_m: float = 0.0
    drive_s: float = 0.0  # drive time when the source measures it; 0 = not measured
    flag_drive_s: float = 0.0  # how long the pulley's drive flag was on; 0 = none
    flag_recovery_s: float = 0.0  # flag off from the previous drive to this one; 0 = none
    flag_on_t: float = 0.0  # when the flag went on and off, on the same clock as time; 0 = none
    flag_off_t: float = 0.0
    flag_on_prev_t: float = 0.0
    flag_off_prev_t: float = 0.0


# The live cues as shown (the internal names are what the saved sessions keep).
CUES = {
    "finish": "STRONGER FINISH",
    "legs": "EARLIER PUSH",
    "length": "LONGER STROKES",
    "transition": "BETTER TRANSITION",
    "good": "LOOKS GOOD",
}

STEADY_WINDOW = 60  # strokes in the steady reference
STEADY_MIN = 30  # steady strokes needed before efforts are detected
POWER_RECENT = 30  # the steady power reference is the median of this many recent steady strokes,
#                    so it keeps up with a warm-up that ramps over the first minute or two
SMOOTH = 5  # median of this many strokes decides start and end
RECOVERY_STROKES = 12  # after an effort, not used for the steady reference
# A slow warm-up, then the row's real pace (_warm_up_hold): in the first WARM_HOLD_WINDOW_S of a row, with
# an FTP, rowing a little over Easy for WARM_HOLD_S is the real Easy; WARM_HOLD_GAP_S without it starts again.
WARM_HOLD_WINDOW_S, WARM_HOLD_S, WARM_HOLD_GAP_S = 600.0, 120.0, 10.0
EASY_RATIO = 0.80  # strokes this far below steady (easy paddling) are ignored too
GAP_S = 10.0  # no stroke for this long ends an effort
END_CONFIRM = 3  # an effort ends after this many strokes in a row below its end (one dip doesn't end it)
END_GAP_MIN_W, END_GAP_PCT = 8.0, 6.0  # with an FTP: an effort ends at least this far below where it starts
# No stroke for this long starts over, unless told otherwise (IntervalCoach.new_session_s): as long as
# Oarlink's recording waits before it closes a session (sessions.pause_min). SmartRowBridge had 300 s; with 120 s for the recording a pause of 2 to 5
# minutes put two saved sessions' efforts in the second one's summary (code review, 14 Dec 2026).
NEW_SESSION_S = 120.0
LEAD_GAP_S, LEAD_STROKES = 30.0, 10  # a few pulls, then a pause this long: the row starts after it

# The fresh Easy stroke: Easy strokes from FRESH_FROM_S to FRESH_TO_S into the row (after the
# warm-up, whose strokes are shorter, before fatigue; efforts, Recovery and the strokes just after
# an effort left out). Saved with the session; the next session (within FRESH_MAX_AGE_DAYS) judges
# its Easy rowing against it from the start. Stroke length is calibrated at FRESH_TO_S: today's
# becomes the reference unless it is more than LENGTH_SAME_CM shorter than the saved one; then the
# saved one stays (so the cue speaks up) and the summary says so: one short row is an off day. Shorter
# LENGTH_ADOPT_ROWS rows running, within LENGTH_SAME_CM of each other, is a deliberate change (less
# layback, Nov 2026): that length becomes the reference.
FRESH_FROM_S, FRESH_TO_S = 120.0, 480.0
# Too few by FRESH_TO_S (efforts early in the row take their strokes, and the strokes just after them):
# keep collecting until there are FRESH_MIN, up to FRESH_LATEST_S. (Oct 29: a 15-minute row with
# three early efforts had none at 8 minutes, and a 45-minute class had 61, one over.)
FRESH_LATEST_S = 720.0
FRESH_MIN = 60  # strokes needed for a fresh Easy stroke
PROVISIONAL_MIN = 30  # with nothing saved: fresh strokes before a provisional reference
FRESH_MAX_AGE_DAYS = 30
LENGTH_SAME_CM = 3.0
LENGTH_ADOPT_ROWS = 2  # rows running clearly (and consistently) shorter before the shorter length is adopted

# Your stroke from Challenging up is shaped differently from your Easy one, and that is not a fading
# finish: the drive comes harder off the catch and the peak earlier, so less of the force falls in
# the back half (Oct 2026 rows: Moderate about the same as Easy, Challenging about 10 % less, Max
# about 15 % less). An effort's finish is judged against this share of the Easy finish; learned from
# your saved rows once there are EXPECT_MIN efforts at an intensity (sessions.latest_fresh_easy).
EXPECTED_FINISH = {"Moderate": 1.0, "Challenging": 0.90, "Max": 0.85}
# Never above 100 % of Easy: a few short efforts once learned Challenging at 1.014 (8-10 Nov 2026), and a
# finish at 92 % of Easy then read as -10 % and kept STRONGER FINISH at the threshold (2 Dec).
EXPECT_RANGE = (0.80, 1.00)
EXPECT_MIN = 3
# The live curves' force scale (screen, page, floating window): fixed for the row at 1.8 x the peak of
# the last session's saved Easy stroke, rounded up to 50 N (1,000 N with none saved: Marc's Easy peaks
# about 540 N, Max about 930 N). Only a stroke above it steps the top up, by a third at a time; that
# holds until the effort ends (the next stroke back under it outside an effort).
FORCE_CEILING_X = 1.8
FORCE_CEILING_ROUND_N = 50
FORCE_CEILING_DEFAULT_N = 1000
RATE_STROKES = 3  # the live stroke rate is the average of this many strokes
# Before a row has really started (fewer than READY_STROKES strokes: a few wake-up pulls) or after
# IDLE_S without a stroke, the screens show the plain "coach ready" view, not a leftover stroke.
READY_STROKES = 10
IDLE_S = 30.0
SHAPE_MIN = 20  # Easy strokes after the warm-up needed before efforts are judged against them alone
LOCAL_EASY = 40  # efforts are judged against this many of the Easy strokes just before them
# Consistency (see the module notes): an effort is uneven when its strokes vary this much more than
# the Easy rowing before it, or its stroke length spreads this much more (and by at least so many cm).
UNEVEN_VARIATION = 1.4
UNEVEN_LENGTH_SD_RATIO, UNEVEN_LENGTH_SD_MIN = 2.0, 6.0
VARIATION_FLOOR = 0.02  # the least Easy-rowing variation an effort's is divided by
SHORT_STROKE_PCT = 15.0  # a stroke this much shorter than the Easy ones is counted as cut short
SETTLE_STROKES = 3  # an effort's first strokes (the step up) are left out of its consistency
# Transition (stall_at): a drop per sample this small against the steepest drops after the peak is
# a stall, if a drop at least STALL_STEEP of them comes before and after it.
STALL_FLAT, STALL_STEEP = 0.25, 0.5
SAMPLE_CM = 5.8  # handle travel between force samples (about; they are spaced by distance)
STALL_FLAG_PCT, STALL_FLAG_OVER = (
    25.0,
    15.0,
)  # summary: stalls on this % of strokes, and this many points over Easy
STALL_NOTE_PCT = 10.0  # below the flag but at least this: reported as a small stall, not as clean
SPLIT_MIN_STROKES = 15  # an effort that steps up (or down) an intensity for this long is split in two

CUE_WINDOW = 8  # strokes in the live cue
CUE_MIN = 6  # strokes into an effort before the first cue
# STRONGER FINISH is a short reminder: this many strokes, once per effort (and per stretch of Easy
# rowing). A finish that keeps fading is often strength or tiredness, which no cue mends in the row;
# the summary tells it (22 Dec 2026; Jaap van Ekris, openrowingmonitor #272).
FINISH_CUE_STROKES = 5
DRIVE_END_FRACTION = 0.05  # the drive ends at the last sample above this share of the stroke's peak
GOOD_FINISH, OK_FINISH = 0.95, 0.88  # summary colours (fixed, so screens agree across settings)
PEAK_SPREAD_RATIO, PEAK_SPREAD_MIN = (
    1.5,
    3.0,
)  # peak spread flagged above both: x steady, and steady + this (% of drive)
# Intensity bands: Peloton's own edges, as its row classes name them, so the coach, a Peloton class and
# the steps in the intervals.icu calendar (peloton/calendar.py) agree at the same watts. Its targets sit
# at fixed shares of the Challenging mid target (levels 3-10 of its table within about 2 %): Easy
# 44-72 % (mid 55), Moderate 72-88 (mid 79), Challenging 88-116 (mid 100), Max from 116; below Easy is
# Recovery. The FTP is the Challenging mid. Until 2 Jan 2027 the edges were half-way between the mids
# (44, 67, 89, 113), which SmartRowBridge changed first (commit 6961f40). Without an FTP the same edges
# are taken relative to Easy rowing (the steady reference, Easy mid = 55 %).
INTENSITIES = ("Recovery", "Easy", "Moderate", "Challenging", "Max")
FTP_BOUNDS_PCT = (44.0, 72.0, 88.0, 116.0)
EASY_BOUNDS = tuple(round(b / 55.0, 2) for b in FTP_BOUNDS_PCT)  # 0.80, 1.31, 1.60, 2.11


def intensity_bands(ftp: float | None, easy_w: float | None) -> list[tuple[str, int | None, int | None]]:
    """(label, from W, to W) for each intensity: from the FTP (Challenging's middle) or Easy power."""
    if ftp:
        cuts = [round(ftp * b / 100) for b in FTP_BOUNDS_PCT]
    elif easy_w:
        cuts = [round(easy_w * b) for b in EASY_BOUNDS]
    else:
        return []
    return list(zip(INTENSITIES, [None, *cuts], [*cuts, None]))


def bands_text(ftp: float | None, easy_w: float | None) -> str:
    """'Recovery under 81 W, Easy 81-124 W, ..., Max over 209 W' (empty without either)."""
    return bands_text_from(intensity_bands(ftp, easy_w))


def bands_text_from(bands) -> str:
    """bands_text for bands as intensity_bands gives them (or as a session saved them)."""
    parts = []
    for label, lo, hi in bands:
        parts.append(
            f"{label} under {hi} W"
            if lo is None
            else f"{label} over {lo} W"
            if hi is None
            else f"{label} {lo}\u2013{hi} W"
        )
    return ", ".join(parts)


SHORTER_CM = -2.0  # an interval's strokes this much shorter than steady are called out
SUMMARY_SHOW_STROKES = 2  # the summary is shown for this many strokes after an effort ends (Marc: 5 on 9 Nov, 3 on 11 Nov, 2 on 16 Nov)
SUMMARY_SHOW_S = 15.0  # ... and never longer than this (e.g. stopped rowing); X brings it back


@dataclass(frozen=True)
class CueThresholds:
    finish_cue: float  # back-half share vs steady: cue below ...
    finish_clear: float  # ... clear above
    legs_cue: float  # centre of force later than steady, % of the drive
    legs_clear: float
    length_cue_pct: float  # strokes shorter than steady by this %
    length_clear_pct: float
    transition_cue: int = 3  # strokes with a stall after the peak, of the last CUE_WINDOW: cue at ...
    transition_clear: int = 1  # ... clear at or below


SENSITIVITY = {
    "low": CueThresholds(0.84, 0.88, 4.0, 3.0, 5.0, 4.0, 5, 3),
    # normal, retuned 1 Nov on 11 rows: LONGER STROKES at 4 % (2.6 % fired on an 8-stroke dip
    # of the normal scatter against a reference 1-2 cm off), BETTER TRANSITION on 4 of 8 strokes
    # (at a 17 % stall rate 3 of 8 turn up by chance one stroke in seven). Their old values are now "high".
    "normal": CueThresholds(0.88, 0.92, 3.0, 2.3, 4.0, 3.0, 4, 2),
    "high": CueThresholds(0.91, 0.94, 2.3, 1.8, 2.6, 1.7, 3, 1),
}


@dataclass(frozen=True)
class CoachSettings:
    start_pct: float = (
        20.0  # an effort is at least this % above steady (without an FTP; with one: ftp_floor_pct) ...
    )
    start_min_w: float = 15.0  # ... and at least this many watts
    end_pct: float = 10.0  # it ends when power falls back below steady + this %
    min_effort_strokes: int = 8  # shorter is a burst, not an interval
    max_effort_s: float = 300.0  # longer is a new steady pace, not an interval (without an FTP)
    sensitivity: str = "normal"  # how readily the cues speak up: low, normal or high
    technique_level: str = (
        "easy"  # the seat's technique targets (technique.py): easy, moderate or challenging
    )
    # With your FTP known (IntervalCoach.ftp): an effort is Moderate and above (this % of it), so
    # a warm-up ramping into Easy rowing can't pass for one, and an effort lasts as long as you
    # hold it: no time limit (max_effort_s applies only without an FTP).
    ftp_floor_pct: float = FTP_BOUNDS_PCT[1]

    def __post_init__(self) -> None:
        if self.sensitivity not in SENSITIVITY:
            raise ValueError(f"sensitivity must be one of {', '.join(SENSITIVITY)}, not {self.sensitivity!r}")
        from .technique import LEVELS

        if self.technique_level not in LEVELS:
            raise ValueError(
                f"technique_level must be one of {', '.join(LEVELS)}, not {self.technique_level!r}"
            )

    @property
    def cues(self) -> CueThresholds:
        return SENSITIVITY[self.sensitivity]

    @property
    def start_ratio(self) -> float:
        return 1 + self.start_pct / 100

    @property
    def end_ratio(self) -> float:
        return 1 + self.end_pct / 100


DEFAULT_SETTINGS = CoachSettings()
# The calibrated values, under their old names (kept for the screens and tests).
FINISH_CUE = DEFAULT_SETTINGS.cues.finish_cue
LEGS_CUE = DEFAULT_SETTINGS.cues.legs_cue
MAX_EFFORT_S = DEFAULT_SETTINGS.max_effort_s


def drive_end(force: list[int] | list[float]) -> int:
    """The last sample of the drive: the last one above DRIVE_END_FRACTION of the peak.

    The samples are spaced by distance, so a longer stroke fills more of them; averaged
    curves trail off gradually, hence a fraction of the peak rather than any force at all.
    """
    top = max(force) if force else 0
    if top <= 0:
        return 0
    return max(i for i, f in enumerate(force) if f > DRIVE_END_FRACTION * top)


MIN_CURVE = 5  # fewer points than this say nothing about a curve's shape: left as they are
NO_LENGTH_SAMPLES = 20  # the samples of a drive whose length isn't measured


def on_samples(
    force: Sequence[float], length_cm: float | None = None, point_cm: float | None = None
) -> list[int]:
    """A rower's force curve on the pulley's samples, which all the measures here are made for: FORCE_SAMPLES
    of them, SAMPLE_CM of handle travel apart, 0 after the drive.

    A pulley's own curve stays as it is. Others have their own number of points: a PM5 measures 64 times a
    second, some 45 to 60 a drive (institute-for-open-physiology/openphys, checked on a PM5), a flywheel
    sensor once per magnet that passes, 5 to 90. Read as pulley samples, a PM5's drive stopped halfway.
    The whole drive is spread over the samples its length covers; its points are taken as evenly spaced.
    A PM's curve by time starts with a few zeros, before the force comes on: those are left out.

    point_cm: the handle's travel between two points, when the rower measures by distance and that is
    known (a PM5's newer curve). The curve then gives its own length: the drive length a PM5 reports
    also has the first and last centimetres, where there is hardly any force."""
    curve = list(force)
    if len(curve) < MIN_CURVE or max(curve) <= 0:
        return [round(f) for f in curve[:FORCE_SAMPLES]] + [0] * (FORCE_SAMPLES - len(curve))
    if len(curve) == FORCE_SAMPLES and not point_cm:
        return [round(f) for f in curve]
    first = next(i for i, f in enumerate(curve) if f > 0)
    drive = curve[first : drive_end(curve) + 1]
    if len(drive) < 2:
        return on_samples(drive[:1])
    if point_cm:
        length_cm = len(drive) * point_cm
    n = round(length_cm / SAMPLE_CM) if length_cm else NO_LENGTH_SAMPLES
    n = max(10, min(n, FORCE_SAMPLES - 1))  # one sample left at 0: this drive isn't cut off
    out = []
    for k in range(n):
        pos = k * (len(drive) - 1) / (n - 1)
        i = min(int(pos), len(drive) - 2)
        out.append(round(drive[i] + (drive[i + 1] - drive[i]) * (pos - i)))
    return out + [0] * (FORCE_SAMPLES - n)


CUT_OFF_END = 0.25  # a stroke whose last force sample is still this share of its peak: the curve was cut off
CUT_OFF_PCT = 50.0  # an effort with this % of such strokes: its finish can't be judged


def cut_off(force: list[int] | list[float]) -> bool:
    """The drive ran past the last force sample: a stroke longer than the samples cover (about
    24 x SAMPLE_CM = 140 cm). The end of the drive, where the finish is, is then missing."""
    top = max(force) if force else 0
    return top > 0 and force[-1] >= CUT_OFF_END * top


def cut_off_pct(strokes) -> float:
    strokes = [s for s in strokes if s.force_n]
    return 100 * sum(cut_off(s.force_n) for s in strokes) / len(strokes) if strokes else 0.0


def back_share(force: list[int] | list[float]) -> float:
    """Fraction of the stroke's force in the back half of its own drive."""
    end = drive_end(force)
    total = sum(force[: end + 1])
    if not total:
        return 0.0
    mid = end / 2
    back = sum(f for i, f in enumerate(force[: end + 1]) if i > mid)
    if mid == int(mid):
        back += force[int(mid)] / 2  # the middle sample: half each side
    return back / total


def centre_of_force(force: list[int] | list[float]) -> float:
    """Where in the drive the force is centred, as % of the stroke's own drive (catch 0, end 100)."""
    end = drive_end(force)
    total = sum(force[: end + 1])
    if not total or not end:
        return 0.0
    return sum(i * f for i, f in enumerate(force[: end + 1])) / total / end * 100


def drive_lateness(curve: list[float], steady_curve: list[float]) -> float:
    """How much later than steady the force comes, in % of the drive (positive = later)."""
    return centre_of_force(curve) - centre_of_force(steady_curve)


def peak_position(force: list[int] | list[float]) -> float:
    """Where in the drive the force peaks, 0-100 % of that stroke's drive.

    The pulley samples force at fixed distances along the stroke (about every 5.8 cm), so a
    longer stroke fills more of the 24 samples; the drive ends at the last sample with force.
    The peak is the centre of the samples within 10 % of the maximum (a flat top doesn't jump).
    """
    top = max(force) if force else 0
    if top <= 0:
        return 0.0
    near = [i for i, f in enumerate(force) if f >= 0.9 * top]
    return sum(near) / len(near) / max(1, drive_end(force)) * 100


# The curve's shape in two numbers (14 Dec 2026, after the expert review; shown and collected only: no
# cue or verdict until they have been seen on more rowers than one). Both from an average curve (an
# effort's, the Easy stroke's), so every saved session has them, old ones too.
#
# Fullness: the mean force over the drive against its peak, %. Kleshnev's ratio of average to peak
# force: 100 for a rectangle, 50 for a triangle; legs and trunk working one after the other give a
# higher peak and a more triangular curve, together a fuller one. The pulley samples by handle travel,
# so here it is the work of the drive against peak force x drive length. A matter of style more than
# of right and wrong: there is no ideal, and ergometer curves are peakier than in a boat.
#
# Catch build: handle travel from the first sample to half the peak force, cm (interpolated): how
# quickly the force comes on at the catch. Coaches read a quick rise as a connected, leg-driven start
# (rate of force development). The pulley gives a sample every ~5.8 cm, so this is coarse for one
# stroke, which is why it is read from average curves only.
SHAPE_MIN_SAMPLES = 4  # a drive this short (in samples) is not read


def fullness(curve) -> float | None:
    """Mean force over the drive against its peak, % (100 a rectangle, 50 a triangle); None when the
    curve can't be read (no force, too short, or cut off before the end of the drive)."""
    top = max(curve, default=0)
    if top <= 0 or cut_off(curve):
        return None
    end = drive_end(curve)
    if end + 1 < SHAPE_MIN_SAMPLES:
        return None
    return round(sum(curve[: end + 1]) / (end + 1) / top * 100, 1)


def catch_cm(curve) -> float | None:
    """Handle travel from the first sample to half the peak force, cm (interpolated); None without force."""
    top = max(curve, default=0)
    if top <= 0:
        return None
    half = top / 2
    for i, f in enumerate(curve):
        if f >= half:
            if i == 0:
                return 0.0
            before = curve[i - 1]
            frac = (half - before) / (f - before) if f != before else 0.0
            return round((i - 1 + frac) * SAMPLE_CM, 1)
    return None


FORCE_STEP_N = 16  # the pulley's force resolution (protocols/smartrow.py: a sample is a code x 16 N)


def dips(force) -> float | None:
    """How unevenly one stroke's force runs, as % of the stroke's force (0 = smooth; lower is smoother).
    After Hill's smoothness factor (J Sports Sci 2002, as Warmenhoven et al. 2018 describe it: the area
    between the curve and a line drawn over its concave stretches): here the gap between the curve and
    the smallest concave line over it (its upper hull), over the stroke's own drive. That catches a
    hollow (the force falls and rises again) and a flattening between two steeper stretches (as a stall
    after the peak), over the middle of the drive (force over half its peak). The pulley's 16 N steps
    alone would leave a gap on a smooth curve, so the first step of every gap is not counted: a smooth
    curve gives 0.

    Tried 14 Dec 2026 on two real rows: Easy 0.37 % and 0.75 %, efforts 0.04-0.11 %; in Easy, strokes
    with a stall after the peak 0.61 and 0.97 % against 0.26 and 0.60 % for the others (over the whole
    drive the catch's rise and the finish's tail blurred that). A first version that counted only hollows read 0.00-0.03 % on the
    same rows (24 samples in 16 N steps hardly ever dip and rise again), so it said nothing. Lower force
    (Easy) makes the steps coarser, so compare a rower with themself, Easy with Easy. Shown and
    collected only. Per stroke: averaging curves smooths it away. None without a readable drive."""
    end = drive_end(force) if force else 0
    if end + 1 < SHAPE_MIN_SAMPLES:
        return None
    drive = list(force[: end + 1])
    total = sum(drive)
    if total <= 0:
        return None
    # Only the middle of the drive, where the force is over half its peak: the rise at the catch and the
    # tail at the finish curve under any concave line by nature (that is catch_cm's and the finish's).
    top = max(drive)
    over = [i for i, v in enumerate(drive) if v >= top / 2]
    y = drive[over[0] : over[-1] + 1]
    hull: list[tuple[int, float]] = []  # upper concave hull, left to right (monotone chain)
    for x, v in enumerate(y):
        while len(hull) >= 2:
            (x0, y0), (x1, y1) = hull[-2], hull[-1]
            if (x1 - x0) * (v - y0) - (y1 - y0) * (x - x0) >= 0:  # the middle point is not above the line
                hull.pop()
            else:
                break
        hull.append((x, v))
    gap = 0.0
    for (x0, y0), (x1, y1) in zip(hull, hull[1:]):
        for x in range(x0 + 1, x1):
            line = y0 + (y1 - y0) * (x - x0) / (x1 - x0)
            gap += max(0.0, line - y[x] - FORCE_STEP_N)
    return round(gap / total * 100, 2)


# Kleshnev's force-curve criteria (The Biomechanics of Rowing, 2nd ed., 2.5.2, fig. 2.30 and table 2.5):
# how far along the drive the force reaches 30 % and 70 % of its peak (his A30 and A70), and how much of
# the drive is left after it falls below 70 % and 30 % (D70 and D30); his A100, where it peaks, is
# peak_position. He measures them in oar angle; here they are % of the stroke's own drive (the pulley
# samples by handle travel). A30 tells how quickly the handle takes load, which the arms alone can do;
# A70 how quickly legs and trunk accelerate the body, his best single sign of an effective stroke. On
# water (sculling) A70 is about 16 % of the stroke at training rates and 13 % racing [Afleiding:
# 17.2 and 13.4 degrees of about 105], D70 about 34-36 %. Ergometer curves are slimmer and their
# peak comes later (his 5.1), and oar angle doesn't map linearly onto handle travel, so these are
# shown and collected, not judged, until they have been seen on real ergometer rows.
FORCE_POINTS = (30, 70)


def _crossing(curve, level: float, rising: bool) -> float | None:
    """Where (in samples, interpolated) the curve first rises to `level`, or last falls below it."""
    order = range(len(curve)) if rising else range(len(curve) - 1, -1, -1)
    prev = None
    for i in order:
        if curve[i] >= level:
            if prev is None:
                return float(i)
            before = curve[prev]
            frac = (level - before) / (curve[i] - before) if curve[i] != before else 0.0
            return prev + frac * (i - prev)
        prev = i
    return None


def force_points(curve) -> dict[str, float | None]:
    """Kleshnev's A30/A70 and D70/D30 as % of the drive (rise30_pct ... fall30_pct); None each when
    the curve can't be read (fullness's rules: no force, too short, or cut off before the drive's end)."""
    keys = [f"rise{p}_pct" for p in FORCE_POINTS] + [f"fall{p}_pct" for p in reversed(FORCE_POINTS)]
    out: dict[str, float | None] = dict.fromkeys(keys)
    if fullness(curve) is None:
        return out
    end = drive_end(curve)
    drive = list(curve[: end + 1])
    top = max(drive)
    for p in FORCE_POINTS:
        up = _crossing(drive, top * p / 100, rising=True)
        down = _crossing(drive, top * p / 100, rising=False)
        out[f"rise{p}_pct"] = round(up / end * 100, 1) if up is not None else None
        out[f"fall{p}_pct"] = round((end - down) / end * 100, 1) if down is not None else None
    return out


def stroke_shape(curve) -> dict[str, float | None]:
    curve = curve or []
    return {"fullness_pct": fullness(curve), "catch_cm": catch_cm(curve), **force_points(curve)}


def peak_stats(strokes) -> tuple[float, float]:
    """Mean and standard deviation of the peak position (% of the drive) over strokes."""
    at = [peak_position(s.force_n) for s in strokes if s.force_n]
    if not at:
        return 0.0, 0.0
    return statistics.fmean(at), (statistics.pstdev(at) if len(at) > 1 else 0.0)


def balance(finish_ratio: float, lateness: float, cues: CueThresholds) -> float:
    """Where the force sits in the drive against steady, on one scale for the screens' shape bar.

    0 is your steady stroke; negative is towards the catch (the finish fading), positive
    towards the finish (the push coming late). In units of each cue's threshold, so +-1 is
    where STRONGER FINISH and EARLIER PUSH start, whichever measure moved further.
    """
    toward_catch = (1 - finish_ratio) / (1 - cues.finish_cue) if finish_ratio < 1 else 0.0
    toward_finish = lateness / cues.legs_cue if lateness > 0 else 0.0
    return toward_finish if toward_finish >= toward_catch else -toward_catch


def length_balance(length_delta_pct: float, cues: CueThresholds) -> float:
    """Stroke length against steady for the screens' length bar: -1 is where LONGER STROKES starts."""
    return length_delta_pct / cues.length_cue_pct


def stall_span(force: list[int] | list[float]) -> tuple[int, int] | None:
    """The stall just after the peak, as (first sample, sample where the fall resumes), or None.

    After the peak the force should fall ever faster to the end of the drive. A stall is a stretch
    where it falls by under STALL_FLAT of the steepest drops (or not at all), with a drop of at least
    STALL_STEEP of them before and after it: the curve flattens, then falls again. Mostly it is a
    shoulder (the fall slows for two or three samples) rather than a flat stop: requiring a flat
    stop two force steps below the drops around it leaves 0-10 % of effort strokes (Oct 29, I5: 8 %
    against 46 %), while a smooth fit of each stroke rounded to 16 N shows the shoulder 0-9 %.
    """
    top = max(force) if force else 0
    if top <= 0:
        return None
    at = max(i for i, f in enumerate(force) if f == top)  # the last sample of a flat top
    drops = [force[i] - force[i + 1] for i in range(at, drive_end(force))]
    if len(drops) < 5:
        return None
    steep = statistics.fmean(sorted(drops)[-3:])
    i = 1
    while i < len(drops) - 1:
        if drops[i] <= STALL_FLAT * steep and max(drops[:i]) >= STALL_STEEP * steep:
            j = i
            while j + 1 < len(drops) and drops[j + 1] <= STALL_FLAT * steep:
                j += 1
            if j + 1 < len(drops) and drops[j + 1] >= STALL_STEEP * steep:
                return at + i, at + j + 1
            i = j + 1
        else:
            i += 1
    return None


def stall_at(force: list[int] | list[float]) -> int | None:
    """The first sample of the stall just after the peak (stall_span), or None for a smooth fall."""
    span = stall_span(force)
    return span[0] if span else None


def stall_stats(strokes) -> tuple[float, float]:
    """% of strokes with a stall after the peak, and where (median, cm of handle travel; 0 if none)."""
    strokes = [s for s in strokes if s.force_n]
    at = [stall_at(s.force_n) for s in strokes]
    hits = [a for a in at if a is not None]
    if not strokes:
        return 0.0, 0.0
    return len(hits) / len(strokes) * 100, (statistics.median(hits) + 1) * SAMPLE_CM if hits else 0.0


def curve_variation(strokes) -> float:
    """Stroke-to-stroke variation: the RMS difference between each stroke's curve and the one before
    (both scaled to their own peak, over the longer drive of the two), averaged. 0 = identical strokes."""
    diffs = []
    for a, b in zip(strokes, list(strokes)[1:]):
        ta, tb = max(a.force_n, default=0), max(b.force_n, default=0)
        if ta <= 0 or tb <= 0:
            continue
        n = max(drive_end(a.force_n), drive_end(b.force_n)) + 1
        diffs.append((sum((a.force_n[i] / ta - b.force_n[i] / tb) ** 2 for i in range(n)) / n) ** 0.5)
    return statistics.fmean(diffs) if diffs else 0.0


def stroke_power(s: StrokeCurve) -> float:
    return s.work_j * s.stroke_rate_spm / 60.0 if s.work_j and s.stroke_rate_spm else float(s.power_w)


def mean_curve(strokes) -> list[float]:
    strokes = list(strokes)
    if not strokes:
        return [0.0] * FORCE_SAMPLES
    return [sum(s.force_n[i] for s in strokes) / len(strokes) for i in range(FORCE_SAMPLES)]


# Over the effort: its last third against its first, so an effort needs no Easy rowing to be judged
# (a race or a block from the first stroke). Did it hold, or did power, finish, length or the stall slip?
OVER_MIN_STROKES = 30  # at least 10 strokes a third
OVER_MIN_S = 120.0
OVER_POWER_PCT = -5.0  # power fell this much: slipped
OVER_PACING_PCT = -10.0  # ... and this much: a clear fade, worth a word on pacing (docs/coach.md, Sources)
OVER_FINISH_PCT = -5.0  # the finish (force in the back half of the drive) fell this much
OVER_LENGTH_CM = -2.0
OVER_STALL_PTS = 15.0  # the stall came on this many more strokes
OVER_BUILD_PCT = 8.0  # power rose this much: a build (a ladder, a negative split), not a hold to judge


def without_peaks(found: Any) -> Any:
    """The same figures without the peak force: this rower's force has no unit."""
    if isinstance(found, dict):
        return {k: None if k == "peak_n" else without_peaks(v) for k, v in found.items()}
    return [without_peaks(v) for v in found] if isinstance(found, list) else found


def over_effort(strokes: list[StrokeCurve]) -> dict | None:
    """The effort's first, middle and last thirds side by side, and what changed from first to last.
    None for an effort too short to split."""
    n = len(strokes)
    if n < OVER_MIN_STROKES or strokes[-1].time - strokes[0].time < OVER_MIN_S:
        return None
    parts = [strokes[k * n // 3 : (k + 1) * n // 3] for k in range(3)]
    has_length = all(s.stroke_length_cm for s in strokes)
    has_drive = all(s.drive_s for s in strokes)
    finish_read = cut_off_pct(strokes) < CUT_OFF_PCT

    def third(p):
        curve = mean_curve(p)
        return {
            "power_w": round(statistics.fmean(stroke_power(s) for s in p), 1),
            "spm": round(statistics.fmean(s.stroke_rate_spm for s in p), 1),
            "peak_n": round(statistics.fmean(max(s.force_n) for s in p)),
            "back_share": round(back_share(curve), 4),
            "length_cm": round(statistics.fmean(s.stroke_length_cm for s in p), 1) if has_length else None,
            "drive_s": round(statistics.fmean(s.drive_s for s in p), 3) if has_drive else None,
            "stall_pct": round(stall_stats(p)[0]),
            "hr": round(statistics.fmean(hrs))
            if (hrs := [s.heart_rate_bpm for s in p if s.heart_rate_bpm])
            else None,
            "curve": [round(v) for v in curve],
        }

    t = [third(p) for p in parts]
    a, b = t[0], t[2]
    pct = lambda x, y: round((y / x - 1) * 100, 1) if x else 0.0  # noqa: E731
    change = {
        "power_pct": pct(a["power_w"], b["power_w"]),
        "peak_pct": pct(a["peak_n"], b["peak_n"]),
        "spm": round(b["spm"] - a["spm"], 1),
        "finish_pct": pct(a["back_share"], b["back_share"]) if finish_read else None,
        "length_cm": round(b["length_cm"] - a["length_cm"], 1) if has_length else None,
        "drive_s": round(b["drive_s"] - a["drive_s"], 3) if has_drive else None,
        "stall_pts": b["stall_pct"] - a["stall_pct"],
        "hr": b["hr"] - a["hr"] if a["hr"] and b["hr"] else None,
    }
    slipped = [
        k
        for k, bad in (
            ("power fell", change["power_pct"] <= OVER_POWER_PCT),
            ("finish faded", change["finish_pct"] is not None and change["finish_pct"] <= OVER_FINISH_PCT),
            ("strokes shorter", change["length_cm"] is not None and change["length_cm"] <= OVER_LENGTH_CM),
            ("stall grew", change["stall_pts"] >= OVER_STALL_PTS),
        )
        if bad
    ]
    built = change["power_pct"] >= OVER_BUILD_PCT
    if built:
        slipped = []
    return {
        "thirds": t,
        "change": change,
        "slipped": slipped,
        "held": not slipped and not built,
        "built": built,
    }


@dataclass
class IntervalSummary:
    index: int
    duration_s: float
    strokes: int
    power_w: float
    stroke_rate_spm: float
    length_cm: float
    peak_n: float | None  # None: the rower's force has no unit
    back_share: float
    steady_back_share: float
    steady_length_cm: float
    curve: list[float]
    steady_curve: list[float]
    first_third_back_share: float
    last_third_back_share: float
    ended_at: float = 0.0
    legs_threshold: float = LEGS_CUE
    cues: CueThresholds = DEFAULT_SETTINGS.cues  # for the screens' bars
    ftp: float | None = None
    intensity: str = ""  # Moderate, Challenging or Max (INTENSITIES)
    steady_power_w: float = 0.0
    started_at: float = 0.0  # time of its first stroke (same clock as the strokes)
    expected_finish: float = 1.0  # the usual finish at this intensity, as a share of the Easy one
    peak_at_pct: float = 0.0  # where the force peaks, % of the drive (mean over the strokes)
    peak_spread_pct: float = 0.0  # ... and how much that varies from stroke to stroke (std dev)
    steady_peak_at_pct: float = 0.0
    steady_peak_spread_pct: float = 0.0
    variation: float = 0.0  # stroke-to-stroke variation of the curve (curve_variation)
    steady_variation: float = 0.0  # ... in the Easy rowing it is judged against
    length_sd_cm: float = 0.0  # spread of stroke length
    steady_length_sd_cm: float = 0.0
    short_strokes: int = 0  # strokes cut clearly short (SHORT_STROKE_PCT)
    shortest_cm: float = 0.0
    stall_pct: float = 0.0  # strokes with a stall just after the peak (stall_at), %
    stall_cm: float = 0.0  # ... where, cm of handle travel
    steady_stall_pct: float = 0.0  # ... in the Easy rowing before
    stall_thirds: tuple[float, ...] = (
        0.0,
        0.0,
        0.0,
    )  # stall % in the effort's first, middle and last third
    cut_off_pct: float = 0.0  # strokes whose curve was cut off before the end of the drive (cut_off), %
    no_reference: bool = (
        False  # no Easy rowing before it (a row that starts hard): nothing to judge it against
    )
    reference: str = "local"  # what it was judged against: local (the Easy rowing just before), fresh, steady
    finish_low_strokes: int = 0  # strokes on which the live coach found the finish fading, cue shown or not
    over: dict | None = None  # over_effort: its last third against its first (None: too short to split)

    @property
    def finish_known(self) -> bool:
        """False when most strokes' curves were cut off before the end of the drive (cut_off)."""
        return self.cut_off_pct < CUT_OFF_PCT and not self.no_reference

    @property
    def length_known(self) -> bool:
        """False for exports without stroke length (newer SmartRow devices): every length is 0."""
        return self.length_cm > 0

    @property
    def small_stall(self) -> bool:
        """A stall on enough strokes to mention (STALL_NOTE_PCT), but under the flag (STALL_FLAG_PCT)."""
        return (
            not self.transition
            and not self.no_reference
            and STALL_NOTE_PCT <= self.stall_pct < STALL_FLAG_PCT
        )

    @property
    def habitual_stall(self) -> bool:
        """A stall on many strokes (the flag's share or more) that isn't flagged because the Easy
        rowing before has it as much: part of this rower's stroke, not something the effort brought on."""
        return not self.transition and not self.no_reference and self.stall_pct >= STALL_FLAG_PCT

    @property
    def transition(self) -> bool:
        """The force stalled after the peak on clearly more strokes than in Easy rowing."""
        if self.no_reference:
            return False  # no Easy rowing to compare with: reported as a stall without a verdict
        return self.stall_pct >= max(STALL_FLAG_PCT, self.steady_stall_pct + STALL_FLAG_OVER)

    @property
    def variation_ratio(self) -> float:
        # (floored: real Easy rowing varies 0.05-0.08, so a near-zero reference can't blow the ratio up)
        return self.variation / max(self.steady_variation, VARIATION_FLOOR)

    @property
    def uneven(self) -> bool:
        """The strokes were clearly less even than in the Easy rowing before the effort."""
        if self.no_reference:
            return False
        return self.variation_ratio >= UNEVEN_VARIATION or self.length_sd_cm >= max(
            self.steady_length_sd_cm * UNEVEN_LENGTH_SD_RATIO, UNEVEN_LENGTH_SD_MIN
        )

    @property
    def peak_wanders(self) -> bool:
        """The peak landed clearly less consistently than in steady rowing."""
        if self.no_reference:
            return False
        return self.peak_spread_pct > max(
            self.steady_peak_spread_pct * PEAK_SPREAD_RATIO, self.steady_peak_spread_pct + PEAK_SPREAD_MIN
        )

    @property
    def lateness(self) -> float:
        return drive_lateness(self.curve, self.steady_curve)

    @property
    def legs_late(self) -> bool:
        return not self.no_reference and self.lateness > self.legs_threshold

    @property
    def finish_ratio(self) -> float:
        """The finish against your usual stroke at this intensity (1.0 = as usual)."""
        expected = self.steady_back_share * (self.expected_finish or 1.0)
        return self.back_share / expected if expected else 1.0

    @property
    def easy_finish_ratio(self) -> float:
        """The finish against your Easy stroke, whatever the intensity (what is learned from)."""
        return self.back_share / self.steady_back_share if self.steady_back_share else 1.0

    @property
    def finish_pct(self) -> int:
        return round((self.finish_ratio - 1) * 100)

    @property
    def length_delta_cm(self) -> float:
        return self.length_cm - self.steady_length_cm

    @property
    def length_delta_pct(self) -> float:
        return self.length_delta_cm / self.steady_length_cm * 100 if self.steady_length_cm else 0.0

    @property
    def rating(self) -> str:
        if not self.finish_known:
            return "unknown"
        r = self.finish_ratio
        return "good" if r >= GOOD_FINISH else "ok" if r >= OK_FINISH else "short"

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "duration_s": round(self.duration_s),
            "strokes": self.strokes,
            "power_w": round(self.power_w),
            "stroke_rate_spm": round(self.stroke_rate_spm, 1),
            "length_cm": round(self.length_cm, 1),
            "length_delta_cm": round(self.length_delta_cm, 1),
            "peak_n": None if self.peak_n is None else round(self.peak_n),
            "finish_pct": self.finish_pct,
            "finish_low_strokes": self.finish_low_strokes,
            "expected_finish": round(self.expected_finish, 3),
            "easy_finish_ratio": round(self.easy_finish_ratio, 3),
            "rating": self.rating,
            "steady_power_w": round(self.steady_power_w),
            "drive_late": round(self.lateness, 2),
            "legs_late": self.legs_late,
            "ftp_pct": round(self.power_w / self.ftp * 100) if self.ftp else None,
            "intensity": self.intensity,
            "balance": round(balance(self.finish_ratio, self.lateness, self.cues), 2),
            "length_balance": round(length_balance(self.length_delta_pct, self.cues), 2),
            "peak_at_pct": round(self.peak_at_pct),
            "peak_spread_pct": round(self.peak_spread_pct, 1),
            "steady_peak_at_pct": round(self.steady_peak_at_pct),
            "steady_peak_spread_pct": round(self.steady_peak_spread_pct, 1),
            "peak_wanders": self.peak_wanders,
            "variation_ratio": round(self.variation_ratio, 2),
            "length_sd_cm": round(self.length_sd_cm, 1),
            "steady_length_sd_cm": round(self.steady_length_sd_cm, 1),
            "short_strokes": self.short_strokes,
            "shortest_cm": round(self.shortest_cm),
            "uneven": self.uneven,
            "stall_pct": round(self.stall_pct),
            "stall_cm": round(self.stall_cm),
            "steady_stall_pct": round(self.steady_stall_pct),
            "transition": self.transition,
            "small_stall": self.small_stall,
            "habitual_stall": self.habitual_stall,
            "length_known": self.length_known,
            "finish_known": self.finish_known,
            "cut_off_pct": round(self.cut_off_pct),
            "no_reference": self.no_reference,
            "stall_thirds": [round(x) for x in self.stall_thirds],
            "reference": self.reference,  # only "local" ones teach sessions.learned_finish
            "fade_pct": round((self.last_third_back_share / self.first_third_back_share - 1) * 100)
            if self.first_third_back_share
            else 0,
            "curve": [round(v) for v in self.curve],
            "steady_curve": [round(v) for v in self.steady_curve],
            "over": self.over,
            **stroke_shape(self.curve),
            **{f"steady_{k}": v for k, v in stroke_shape(self.steady_curve).items()},
        }

    def _rise70_text(self) -> str:
        """'70 % at 14 % (Easy 16 %), ': Kleshnev's A70 for the log (force_points); empty when unread."""
        now, easy = force_points(self.curve)["rise70_pct"], force_points(self.steady_curve)["rise70_pct"]
        if now is None:
            return ""
        return f"70% at {now:.0f}%" + (f" (Easy {easy:.0f}%)" if easy is not None else "") + ", "

    def log_line(self) -> str:
        m, s = divmod(round(self.duration_s), 60)
        label = f" {self.intensity}" if self.intensity else ""
        return (
            f"Interval {self.index}: {m}:{s:02d}, {self.strokes} strokes, {self.power_w:.0f} W{label}, "
            f"{self.stroke_rate_spm:.1f} spm, "
            + (
                f"length {self.length_cm:.0f} cm ({self.length_delta_cm:+.0f}), "
                if self.length_known
                else "length not measured, "
            )
            + ("peak " if self.peak_n is None else f"peak {self.peak_n:.0f} N ")
            + f"at {self.peak_at_pct:.0f}% \u00b1{self.peak_spread_pct:.1f} "
            f"(Easy {self.steady_peak_at_pct:.0f}% \u00b1{self.steady_peak_spread_pct:.1f}), "
            + self._rise70_text()
            + f"finish {self.finish_pct:+d}% vs usual {self.intensity or 'Easy'} ({self.rating}), "
            f"over the effort {round((self.last_third_back_share / (self.first_third_back_share or 1) - 1) * 100):+d}%, "
            f"strokes varied x{self.variation_ratio:.2f} Easy"
            + (
                f", length \u00b1{self.length_sd_cm:.1f} cm (Easy \u00b1{self.steady_length_sd_cm:.1f})"
                if self.length_known
                else ""
            )
            + (
                f", {self.short_strokes} cut short (shortest {self.shortest_cm:.0f} cm)"
                if self.short_strokes
                else ""
            )
            + (", UNEVEN" if self.uneven else "")
            + f", stall after the peak on {self.stall_pct:.0f}% (Easy {self.steady_stall_pct:.0f}%)"
            + (f" at about {self.stall_cm:.0f} cm" if self.stall_cm else "")
            + (", TRANSITION" if self.transition else "")
            + (f", late push ({self.lateness:+.1f}% of the drive)" if self.legs_late else "")
        )


@dataclass
class _Finish:
    """The fading finish within one effort or one stretch of Easy rowing."""

    low: bool = False  # fading now, shown or not
    shown: int = 0  # strokes STRONGER FINISH has shown
    over: bool = False  # it has had its turn
    low_at: list[float] = field(default_factory=list)  # the times of the strokes it was fading on


@dataclass
class _Effort:
    strokes: list[StrokeCurve] = field(default_factory=list)
    cue: str | None = None
    finish: _Finish = field(default_factory=_Finish)


class IntervalCoach:
    def __init__(
        self, settings: CoachSettings = DEFAULT_SETTINGS, ftp: float | None = None, reference=None
    ) -> None:
        """reference: a callable returning the last session's fresh Easy stroke (sessions.
        latest_fresh_easy), called whenever a new session starts; None: always learn it today."""
        self.settings = settings
        self.new_session_s = NEW_SESSION_S
        self.ftp = (
            ftp  # rowing FTP, W (the coach settings, or from intervals.icu); None: efforts by steady alone
        )
        self.w_prime: float | None = (
            None  # W', J (the coach settings, or from intervals.icu): for W'bal, with the FTP as CP
        )
        self.reference = reference
        self.force_relative = False  # the rower's force has no unit (set_force_relative)
        # Heart-rate zones from intervals.icu ({"tops": [bpm...], "names": [...], "max_hr": bpm}), for the
        # pictures' shading; None without them.
        self.hr_zones: dict | None = None
        self.preview_curve: list[int] | None = None  # show_curve(): the next stroke's curve, before add()
        self.expect = dict(EXPECTED_FINISH)
        self.session = 0
        # A planned workout being followed (workout.Player): set by the bridge when one is loaded, it
        # starts with the next stroke and belongs to that session (its result is in session_summary).
        self.workout: Any = None
        # The seat sensor's readings (seat.SeatSensor through the bridge): a callable (from, to) on the
        # strokes' clock returning [(time, cm)]; None without the sensor. With it, each stroke is timed
        # part by part (phases.py).
        self.seat_window: Callable[[float, float], list[tuple[float, float]]] | None = None
        self.strokes_total = 0
        self.reset()

    @property
    def effort_floor_w(self) -> float:
        """With an FTP: the least power an effort must reach (ftp_floor_pct of it); else 0."""
        return self.ftp * self.settings.ftp_floor_pct / 100 if self.ftp else 0.0

    def intensity(self, watts: float) -> str:
        """Recovery, Easy, Moderate, Challenging or Max (INTENSITIES), by % of FTP or against Easy."""
        bounds: tuple[float, ...]
        if self.ftp:
            x, bounds = watts / self.ftp * 100, FTP_BOUNDS_PCT
        else:
            # The same Easy power the zones on the screen are drawn from (band_easy_w: set after the
            # warm-up), so an effort's name and the zone its watts sit in agree (code review, 14 Dec 2026)
            base = self.band_easy_w()
            if not base:
                return "Easy"
            x, bounds = watts / base, EASY_BOUNDS
        return INTENSITIES[sum(x >= b for b in bounds)]

    def effort_intensity(self, watts: float) -> str:
        """An effort's name: at least Moderate, also when it sags a little under its start, or (without
        an FTP) starts just short of Moderate against Easy rowing."""
        label = self.intensity(watts)
        return "Moderate" if label in ("Recovery", "Easy") else label

    def _start_at(self, base: float) -> float:
        """Smoothed power at which an effort starts."""
        if self.ftp:  # Moderate and above, and clearly above Easy
            return max(self.effort_floor_w, base + self.settings.start_min_w)
        return max(base * self.settings.start_ratio, base + self.settings.start_min_w)

    def _end_at(self) -> float:
        """Smoothed power below which an effort is over."""
        steady = self.steady_power()
        end = steady * self.settings.end_ratio
        if not self.ftp:
            return end  # always below the start: that is at least steady + 20% and + 15 W
        # With an FTP the start is the Moderate floor, which can sit close to (or under) steady + 10%:
        # keep the end clearly below the start, or an effort would end as soon as it began.
        start = self._start_at(steady)
        return min(
            max(end, self.effort_floor_w * 0.95), start - max(END_GAP_MIN_W, start * END_GAP_PCT / 100)
        )

    @property
    def max_effort_s(self) -> float:
        """Without an FTP, longer is taken for a new steady pace; with one, efforts have no limit."""
        return float("inf") if self.ftp else self.settings.max_effort_s

    def reset(self) -> None:
        if self.workout is not None and self.workout.started:
            if self.strokes_total < LEAD_STROKES:  # a stray pull or two started it: wait for the real row
                from .workout import Player

                self.workout = Player(self.workout.original)
            else:  # it belonged to the session that just ended
                self.workout = None
        self.steady: deque[StrokeCurve] = deque(maxlen=STEADY_WINDOW)
        self.bands_easy_w: float | None = None  # the Easy power the bands are set from (see band_easy_w)
        self._laps: dict[tuple[int, float, float], dict[str, Any]] = {}  # lap_figures, per effort
        # The same, without the warm-up (its shorter strokes look like a stronger finish): what
        # efforts are judged against once there are SHAPE_MIN of them.
        self.shape: deque[StrokeCurve] = deque(maxlen=STEADY_WINDOW)
        self.warm_hold: list[StrokeCurve] = []  # over Easy, short of an effort: waiting (_warm_up_hold)
        self.warm_from: float | None = None  # the Easy power before a hold was taken; None: none was
        self.recent: deque[StrokeCurve] = deque(maxlen=SMOOTH)
        self.effort: _Effort | None = None
        self.below_end = 0  # strokes in a row below the end of the effort
        self.dip_from = 0  # ... from this stroke of the effort on (where an effort that ends on a dip is cut)
        self.recovery_left = 0
        # Easy rowing: judged against the fresh Easy stroke (baseline): the last session's when there
        # is one, else today's (provisional from PROVISIONAL_MIN strokes, set at FRESH_TO_S).
        self.saved_ref: dict | None = None
        if self.reference is not None:
            try:
                self.saved_ref = self.reference()
            except Exception:
                log.exception("Could not read the last session's Easy stroke")
        if self.saved_ref and bool(self.saved_ref.get("force_relative")) != self.force_relative:
            self.saved_ref = None  # from a rower that measures force another way: not to compare with
        self.baseline: dict | None = dict(self.saved_ref) if self.saved_ref else None
        self.expect = {**EXPECTED_FINISH, **((self.saved_ref or {}).get("expect") or {})}
        self.stall_usual = (self.saved_ref or {}).get("stall_usual")  # sessions.usual_stall, for the cards
        peak = max((self.saved_ref or {}).get("curve") or [0])
        self.force_ceiling = (
            math.ceil(peak * FORCE_CEILING_X / FORCE_CEILING_ROUND_N) * FORCE_CEILING_ROUND_N
            if peak > 0
            else FORCE_CEILING_DEFAULT_N
        )
        self.force_top = self.force_ceiling
        self.fresh: list[StrokeCurve] = []
        self.fresh_done = False
        self.fresh_result: dict | None = None
        self.length_note: dict | None = None
        self.easy_window: deque[StrokeCurve] = deque(maxlen=CUE_WINDOW)
        self.easy_cue: str | None = None
        self.easy_finish = _Finish()
        self.easy_log: list[
            tuple[float, float, float, bool]
        ] = []  # (back-half share, length cm, time, cut off) per Easy stroke
        self.intervals: list[IntervalSummary] = []
        self.last_time: float | None = None
        self.last_count = 0
        self.session += 1  # a new number every time the coach starts over
        self.first_time: float | None = None
        self.strokes_total = 0
        self.power_total = 0.0
        self.length_total = 0.0
        self.trace: list[tuple[float, int, float]] = []  # (time, heart rate, power) per stroke
        self.seat_travel: dict[float, float] = {}  # stroke time -> the seat's travel, cm (kleshnev.py)
        self.weight_kg = 0.0  # the rower's body weight, for force per kg and weight-corrected times
        # Every stroke, for the session's activity file and later analysis:
        # (time, distance m, power W, strokes/min, heart rate, stroke length cm, force curve N, drive s)
        # (time, distance, power, spm, heart rate, length, force curve, drive_s, flag_drive_s, flag_recovery_s,
        #  flag_on_t, flag_off_t, catch_t, legs_flat_t, knees_before_t, flag_on_prev_t, flag_off_prev_t):
        #  catch/legs/knees from the seat sensor (phases.py; 0 = none), knees_before_t being the knees rise in
        #  the recovery before this catch; the *_prev_t the pulley records just before each flag change;
        #  then seat_peak_v (cm/s) and seat_peak_t: the legs' top speed in the drive and when (0 = none)
        self.stroke_log: list[tuple[Any, ...]] = []

    # ------------------------------------------------------------ reference

    @property
    def ready(self) -> bool:
        return len(self.steady) >= STEADY_MIN

    def steady_power(self) -> float:
        recent = list(self.steady)[-POWER_RECENT:]
        return statistics.median(stroke_power(s) for s in recent) if recent else 0.0

    def lap_figures(self, i: IntervalSummary) -> dict[str, Any]:
        """An effort as a lap, for the page's lap table: metres, pace and heart rate over its strokes
        (from the stroke log: distance and heart rate per stroke)."""
        key = (i.index, i.started_at, i.ended_at)
        cache = self._laps
        if key in cache:  # an effort's figures don't change: the page asks four times a second
            return cache[key]
        # its strokes: from its first to started_at + duration_s (ended_at is when its end was
        # confirmed, a few Easy strokes later)
        end = i.started_at + i.duration_s
        rows = [r for r in self.stroke_log if i.started_at <= r[0] <= end + 0.5]
        if len(rows) < 2:
            return {"distance_m": None, "pace_s": None, "hr_avg": None, "hr_max": None}
        before = [r for r in self.stroke_log if r[0] < i.started_at]
        start = before[-1][1] if before else rows[0][1]
        metres = rows[-1][1] - start
        hrs = [r[4] for r in rows if r[4]]
        cache[key] = {
            "distance_m": round(metres),
            "pace_s": round(i.duration_s * 500 / metres) if metres > 0 else None,
            "hr_avg": round(statistics.fmean(hrs)) if hrs else None,
            "hr_max": max(hrs) if hrs else None,
        }
        return cache[key]

    def band_easy_w(self) -> float:
        """The Easy power the intensity bands (the power bar's zones) are drawn from without an FTP:
        today's Easy rowing, set once the warm-up is over and kept for the rest of the session, so a
        zone's watts don't move while you row (13 Dec 2026). During the warm-up: as it is now."""
        if self.bands_easy_w is None and self.ready and not self.warming_up():
            self.bands_easy_w = self.steady_power()
        return self.bands_easy_w if self.bands_easy_w is not None else self.steady_power()

    def _freeze_bands(self) -> bool:
        self.band_easy_w()
        return self.bands_easy_w is not None

    def steady_length(self) -> float:
        ref = self.shape_strokes()
        return statistics.fmean(s.stroke_length_cm for s in ref) if ref else 0.0

    def steady_back_share(self) -> float:
        return back_share(mean_curve(self.shape_strokes()))

    def local_easy(self) -> list[StrokeCurve]:
        """The Easy strokes just before now (after the warm-up, efforts and their recovery left out)."""
        return list(self.shape)[-LOCAL_EASY:]

    def effort_ref(self) -> dict:
        """What efforts are judged against: the Easy rowing just before them (LOCAL_EASY strokes after
        the warm-up), so a change in your Easy stroke over the row isn't blamed on the efforts. Before
        there are SHAPE_MIN of those: your fresh Easy stroke (last session's), else the Easy strokes so far."""
        if len(self.shape) >= SHAPE_MIN:
            ref, source = self.local_easy(), "local"
        elif self.baseline:
            return {**self.baseline, "source": "fresh"}
        else:
            ref, source = list(self.steady), "steady"
        curve = mean_curve(ref)
        return {
            "curve": curve,
            "back_share": back_share(curve),
            "source": source,
            "length_cm": statistics.fmean(s.stroke_length_cm for s in ref) if ref else 0.0,
        }

    def expected(self, intensity: str) -> float:
        return self.expect.get(intensity, 1.0)

    def _seat_events(self, s: StrokeCurve) -> dict | None:
        """This stroke's catch and legs flat (and the knees rise before it) from the seat sensor,
        with the previous stroke's finish (phases.stroke_events); None without the sensor."""
        if self.seat_window is None or not s.flag_off_t:
            return None
        from . import phases

        prev = self.stroke_log[-1] if self.stroke_log else None
        # The previous finish by this stroke's own count (flag recovery); the last row's events only if
        # that row is really the previous stroke (a stroke can be missing from the log).
        own = s.flag_on_t - s.flag_recovery_s if s.flag_recovery_s else 0.0
        row = (0, 0, 0, s.stroke_rate_spm, 0, 0, (), 0, 0, s.flag_recovery_s, s.flag_on_t, s.flag_off_t)
        prev_off = phases.previous_finish(prev, row) or 0.0
        prev_legs = prev[phases.I_LEGS] if prev and prev_off and len(prev) > phases.I_LEGS else 0.0
        base = prev_off or own
        start = phases.look_from(s.flag_on_t, s.flag_off_t, base) - 0.5
        try:
            readings = self.seat_window(start, s.time)
            return phases.stroke_events(readings, s.flag_on_t, s.flag_off_t, base or None, prev_legs or None)
        except Exception:
            log.exception("Timing the stroke with the seat sensor failed")
            return None

    def shape_strokes(self) -> list[StrokeCurve]:
        """The Easy strokes efforts are judged against: after the warm-up when there are enough."""
        return list(self.shape) if len(self.shape) >= SHAPE_MIN else list(self.steady)

    # ------------------------------------------------------------ input

    def show_curve(self, curve: list[int]) -> None:
        """A stroke's force curve, as soon as the pulley has sent it: shown on the screens until the stroke
        itself arrives (add(), a fraction of a second later). Nothing is judged or recorded from it."""
        self.preview_curve = list(curve)
        self._fit_scale(curve)

    def set_force_relative(self, relative: bool) -> None:
        """Whether the rower's force has no unit (Capabilities.force_relative). Known once it is
        connected, so before the first stroke; the shape is judged as ever, no newtons are given."""
        if relative != self.force_relative:
            self.force_relative = relative
            if not self.strokes_total:
                self.reset()

    def _fit_scale(self, curve, settle: bool = False) -> None:
        """Step the live curves' scale up by thirds of the ceiling for a stroke above it; with settle,
        back to the ceiling for a stroke under it outside an effort."""
        peak, c = max(curve or [0]), self.force_ceiling
        if self.force_relative and not self.saved_ref and self.strokes_total <= 1 and peak > 0:
            c = self.force_ceiling = self.force_top = math.ceil(
                peak * FORCE_CEILING_X
            )  # no usual peak to go by
        if peak > self.force_top:
            self.force_top = round(c * (1 + math.ceil((peak - c) / (c / 3)) / 3))
        elif settle and self.effort is None and peak <= c:
            self.force_top = c

    def add(self, s: StrokeCurve) -> IntervalSummary | None:
        """Take one stroke. Returns the summary if this stroke ended an effort."""
        self.preview_curve = None
        finished = None
        if self.last_time is not None:
            gap = s.time - self.last_time
            if (
                gap > self.new_session_s
                or s.stroke_count < self.last_count
                or (gap > LEAD_GAP_S and self.strokes_total < LEAD_STROKES)
            ):
                self.reset()  # (a stray pull or two while setting up is not the start of the row)
            elif gap > GAP_S:
                finished = self._finish(self.last_time)
                self.recent.clear()
        self.last_time, self.last_count = s.time, s.stroke_count
        if self.first_time is None:
            self.first_time = s.time
        self.strokes_total += 1
        self._fit_scale(s.force_n, settle=True)
        self.power_total += stroke_power(s)
        self.length_total += s.stroke_length_cm
        self.trace.append((s.time, s.heart_rate_bpm, stroke_power(s)))
        events = self._seat_events(s)
        if events and events.get("travel"):
            self.seat_travel[s.time] = events["travel"]
        self.stroke_log.append(
            (
                s.time,
                s.distance_m,
                stroke_power(s),
                s.stroke_rate_spm,
                s.heart_rate_bpm,
                s.stroke_length_cm,
                tuple(s.force_n),
                s.drive_s,
                s.flag_drive_s,
                s.flag_recovery_s,
                s.flag_on_t,
                s.flag_off_t,
                events["catch"] if events else 0.0,
                events["legs"] if events else 0.0,
                (events["knees_before"] or 0.0) if events else 0.0,
                s.flag_on_prev_t,
                s.flag_off_prev_t,
                events["peak_v"] if events else 0.0,
                events["peak_t"] if events else 0.0,
            )
        )
        self.recent.append(s)
        if self.workout is not None:
            if not self.workout.started:
                self.workout.start(s.time, s.distance_m, self.ftp)
            self.workout.advance(s.time, s.distance_m)
        smoothed = statistics.median(stroke_power(r) for r in self.recent)
        if (
            not self.fresh_done
            and s.time - self.first_time >= FRESH_TO_S
            and (len(self.fresh) >= FRESH_MIN or s.time - self.first_time >= FRESH_LATEST_S)
        ):
            self._settle_fresh()

        if self.effort is None:
            base = self.steady_power()
            start_at = self._start_at(base)
            if self.ftp and not self.ready and self._hard(smoothed):
                start_at = (
                    self.ftp * FTP_BOUNDS_PCT[2] / 100
                )  # no Easy rowing yet: only a clearly hard start counts
            if (self.ready or self._hard(smoothed)) and len(self.recent) >= 3 and smoothed >= start_at:
                # Back-date to the first hard stroke among the recent ones.
                recent = list(self.recent)
                first = next(i for i, r in enumerate(recent) if stroke_power(r) >= start_at)
                self.effort = _Effort(strokes=recent[first:])
                self.below_end = 0
                self._drop_from_steady(self.effort.strokes)
                self.easy_window.clear()
                self.easy_cue, self.easy_finish = None, _Finish()
                log.debug("Effort started (%.0f W vs %.0f W steady)", smoothed, base)
            else:
                self._learn(s, base)
        else:
            self.effort.strokes.append(s)
            if s.time - self.effort.strokes[0].time > self.max_effort_s:
                self._rebaseline()
            elif smoothed < self._end_at() and self.below_end + 1 >= END_CONFIRM:
                # Over: cut where the dip began. The 5-stroke median lags, so the latest strokes may
                # already be hard again: they belong to the next effort (it starts from them), not this one.
                finished = self._finish(s.time, cut=self.dip_from) or finished
            else:
                # A stroke or two below the end (a dip, at a low rate say) stays part of the effort.
                if smoothed < self._end_at():
                    if not self.below_end:
                        self.dip_from = len(self.effort.strokes) - 1
                    self.below_end += 1
                else:
                    self.below_end = 0
                self._update_cue()
        return finished

    def _hard(self, watts: float) -> bool:
        """With an FTP: Challenging or above, which is never anyone's Easy rowing."""
        return bool(self.ftp and watts >= self.ftp * FTP_BOUNDS_PCT[2] / 100)

    def _learn(self, s: StrokeCurve, base: float) -> None:
        if self.recovery_left > 0:
            self.recovery_left -= 1
            return
        if self._hard(stroke_power(s)):
            return  # a row that starts hard (a threshold block, a test) mustn't become the Easy reference
        # After a hold was taken, easing back down is measured from the warm-up's Easy too, so that the
        # reference can come back down.
        low = base if self.warm_from is None else min(base, self.warm_from)
        if self.ready and (
            stroke_power(s) < low * EASY_RATIO or self.intensity(stroke_power(s)) == "Recovery"
        ):
            return
        margin = self.settings.start_min_w
        if self.ready and self.ftp and stroke_power(s) >= base + margin:
            # Clearly over Easy rowing, but short of an effort: a light push. Learned, it would raise the
            # start of an effort (Easy + 15 W) and hide the efforts after it (SmartRowBridge 6961f40).
            self._warm_up_hold(s)
            return
        if self.warm_from is not None and stroke_power(s) > self.effort_floor_w - margin:
            return  # nor may Easy climb there step by step once a hold raised it
        self._keep_easy(s)

    def _warm_up_hold(self, s: StrokeCurve) -> None:
        """A slow warm-up, then the row's real pace: a light push held long enough, early in the row and
        before any effort, is the real Easy, so the warm-up isn't the reference for the whole row. Once,
        and only where an effort still starts at Moderate after it. Later in the row nothing is taken: two
        steps in a class climbed into Moderate and hid the efforts after them, and a cool-down became Easy
        (both found by madooroy, issue #5; the limits are SmartRowBridge's, commits 5ab2e86 to 7926a66,
        but for the room under Moderate: 30 W there, which leaves out Easy rowing over some 56 % of FTP)."""
        started = self.first_time if self.first_time is not None else s.time
        if self.warm_from is not None or self.intervals or s.time - started > WARM_HOLD_WINDOW_S:
            self.warm_hold = []
            return
        if self.warm_hold and s.time - self.warm_hold[-1].time > WARM_HOLD_GAP_S:
            self.warm_hold = []  # a pause, or back at the old pace for a while
        self.warm_hold.append(s)
        if s.time - self.warm_hold[0].time < WARM_HOLD_S:
            return
        easy = statistics.median(stroke_power(x) for x in self.warm_hold[-POWER_RECENT:])
        if easy + self.settings.start_min_w > self.effort_floor_w:
            return
        held, self.warm_hold = self.warm_hold, []
        self.warm_from = self.steady_power()
        log.info("Warm-up over: Easy from %.0f to about %.0f W", self.warm_from, easy)
        for stroke in held:
            self._keep_easy(stroke)

    def _keep_easy(self, s: StrokeCurve) -> None:
        self.steady.append(s)
        elapsed = s.time - self.first_time if self.first_time is not None else 0.0
        if elapsed >= FRESH_FROM_S:
            self.shape.append(s)
        if (
            elapsed >= FRESH_FROM_S
            and not self.fresh_done
            and (not self.ready or self.intensity(stroke_power(s)) == "Easy")
        ):
            self.fresh.append(s)
            if self.baseline is None and len(self.fresh) >= PROVISIONAL_MIN:
                self.baseline = fresh_stats(self.fresh)
                log.debug("Provisional Easy reference from %d fresh strokes", len(self.fresh))
        self.easy_window.append(s)
        self.easy_log.append((back_share(s.force_n), s.stroke_length_cm, s.time, cut_off(s.force_n)))
        self._update_easy_cue()

    def _fresh_outcome(self) -> tuple[dict | None, dict | None, dict | None]:
        """From the fresh strokes so far: (today's fresh stroke to save, the reference to use, the
        length note), by the rules above. (None, None, None) with too few strokes."""
        if len(self.fresh) < FRESH_MIN:
            return None, None, None
        today = fresh_stats(self.fresh)
        saved = self.saved_ref
        if not saved:
            return today, today, None
        diff = today["length_cm"] - saved["length_cm"]
        if diff > LENGTH_SAME_CM:  # clearly longer: the new length
            return (
                today,
                {**saved, "length_cm": today["length_cm"]},
                {"change_cm": round(diff), "kept": False},
            )
        if diff >= -LENGTH_SAME_CM:  # within the margin: today's length (no cue for a cm or two)
            return today, {**saved, "length_cm": today["length_cm"]}, None
        # Clearly shorter two rows running (last time's was kept and carried as measured_length_cm), and
        # by about as much: a deliberate change, so adopt it (reference and the saved record).
        last = saved.get("measured_length_cm")
        if last is not None and abs(today["length_cm"] - last) <= LENGTH_SAME_CM:
            return (
                today,
                {**saved, "length_cm": today["length_cm"]},
                {"change_cm": round(diff), "kept": False, "adopted_rows": LENGTH_ADOPT_ROWS},
            )
        # clearly shorter: the saved length stays (and is carried to the next session), so the cue speaks up
        return (
            {**today, "measured_length_cm": today["length_cm"], "length_cm": saved["length_cm"]},
            {**saved},
            {"change_cm": round(diff), "kept": True},
        )

    def _settle_fresh(self) -> None:
        self.fresh_done = True
        result, ref, note = self._fresh_outcome()
        self.fresh_result, self.length_note = result, note
        if ref is not None and result is not None:
            self.baseline = ref
            log.info(
                "Fresh Easy stroke: finish %.3f, length %.0f cm (%d strokes)%s",
                result["back_share"],
                result.get("measured_length_cm", result["length_cm"]),
                result["strokes"],
                f"; length {note['change_cm']:+d} cm against last time" if note else "",
            )

    def _rebaseline(self) -> None:
        """Rowing has settled at a higher pace: make it the steady reference, no interval."""
        if self.effort is None:
            return
        log.info(
            "Steady pace moved up to about %.0f W; no interval recorded",
            statistics.median(stroke_power(s) for s in self.effort.strokes),
        )
        self.steady.extend(self.effort.strokes)
        self.shape.extend(self.effort.strokes)
        self.effort = None

    def _drop_from_steady(self, strokes: list[StrokeCurve]) -> None:
        ids = {id(s) for s in strokes}
        for ref in (self.steady, self.shape):
            kept = [s for s in ref if id(s) not in ids]
            ref.clear()
            ref.extend(kept)

    def _finish(self, now: float, cut: int | None = None) -> IntervalSummary | None:
        """End the effort. cut: it ended on a dip; drop its strokes from there on (see add())."""
        effort, self.effort = self.effort, None
        if effort is None:
            return None
        end_at = self._end_at()
        strokes = list(effort.strokes)
        eased = 0
        if cut is not None and 0 < cut < len(strokes):
            eased, strokes = len(strokes) - cut, strokes[:cut]
        while strokes and stroke_power(strokes[-1]) < end_at:  # the easy strokes that ended it
            strokes.pop()
            eased += 1
        # The strokes it took to confirm the end (up to END_CONFIRM - 1 of them, after the first low
        # one) count towards the recovery; any further eased strokes trimmed from the end do not.
        self.recovery_left = RECOVERY_STROKES - min(max(0, eased - 1), END_CONFIRM - 1)
        if len(strokes) < self.settings.min_effort_strokes:
            return None
        summary = None
        parts = self._intensity_parts(strokes)
        for k, part in enumerate(parts):
            end = now if k == len(parts) - 1 else parts[k + 1][0].time
            summary = self._summarise(part, end)
            summary.finish_low_strokes = sum(part[0].time <= t <= part[-1].time for t in effort.finish.low_at)
            self.intervals.append(summary)
            log.info(summary.log_line())
        return summary

    def _intensity_parts(self, strokes: list[StrokeCurve]) -> list[list[StrokeCurve]]:
        """An effort split where it steps to another intensity (Moderate, then Challenging) and stays
        there for SPLIT_MIN_STROKES; shorter changes stay part of the run around them."""
        smoothed = [
            statistics.median(stroke_power(x) for x in strokes[max(0, i - SMOOTH // 2) : i + SMOOTH // 2 + 1])
            for i in range(len(strokes))
        ]
        labels = [self.intensity(w) for w in smoothed]
        labels = [k if k in ("Moderate", "Challenging", "Max") else "Moderate" for k in labels]
        runs: list[list] = []  # [label, first index, last index]
        for i, k in enumerate(labels):
            if runs and runs[-1][0] == k:
                runs[-1][2] = i
            else:
                runs.append([k, i, i])
        changed = True
        while changed and len(runs) > 1:  # fold the shortest too-short run into a neighbour
            changed = False
            short = [j for j, r in enumerate(runs) if r[2] - r[1] + 1 < SPLIT_MIN_STROKES]
            if short:
                j = min(short, key=lambda j: runs[j][2] - runs[j][1])
                n = j - 1 if j > 0 else j + 1
                lo, hi = min(runs[j][1], runs[n][1]), max(runs[j][2], runs[n][2])
                runs[n][1:] = [lo, hi]
                del runs[j]
                merged: list[list] = []
                for r in runs:
                    if merged and merged[-1][0] == r[0]:
                        merged[-1][2] = r[2]
                    else:
                        merged.append(r)
                runs, changed = merged, True
        return [strokes[r[1] : r[2] + 1] for r in runs]

    def _summarise(self, strokes: list[StrokeCurve], now: float) -> IntervalSummary:
        n = len(strokes)
        rate = statistics.fmean(s.stroke_rate_spm for s in strokes)
        period = 60.0 / rate if rate else 0.0
        third = max(1, n // 3)
        peak_at, peak_spread = peak_stats(strokes)
        local = self.local_easy() if len(self.shape) >= SHAPE_MIN else self.shape_strokes()
        steady_at, steady_spread = peak_stats(local)
        ref = self.effort_ref()
        settled = strokes[SETTLE_STROKES:] if n > 2 * SETTLE_STROKES + 4 else strokes
        lengths = [s.stroke_length_cm for s in strokes]
        local_lengths = [s.stroke_length_cm for s in local]
        stall_pct, stall_cm = stall_stats(strokes)
        cut = [x for x in lengths if ref["length_cm"] and x < ref["length_cm"] * (1 - SHORT_STROKE_PCT / 100)]
        intensity = self.effort_intensity(statistics.fmean(stroke_power(s) for s in strokes))
        return IntervalSummary(
            index=len(self.intervals) + 1,
            duration_s=strokes[-1].time - strokes[0].time + period,
            strokes=n,
            power_w=statistics.fmean(stroke_power(s) for s in strokes),
            stroke_rate_spm=statistics.fmean(s.stroke_rate_spm for s in strokes),
            length_cm=statistics.fmean(s.stroke_length_cm for s in strokes),
            peak_n=None if self.force_relative else statistics.fmean(max(s.force_n) for s in strokes),
            back_share=back_share(mean_curve(strokes)),
            steady_back_share=ref["back_share"],
            steady_length_cm=ref["length_cm"],
            curve=mean_curve(strokes),
            steady_curve=list(ref["curve"]),
            reference=ref.get("source", "local"),
            first_third_back_share=back_share(mean_curve(strokes[:third])),
            last_third_back_share=back_share(mean_curve(strokes[-third:])),
            ended_at=now,
            legs_threshold=self.settings.cues.legs_cue,
            cues=self.settings.cues,
            ftp=self.ftp,
            intensity=intensity,
            expected_finish=self.expected(intensity),
            steady_power_w=self.steady_power(),
            started_at=strokes[0].time,
            peak_at_pct=peak_at,
            peak_spread_pct=peak_spread,
            steady_peak_at_pct=steady_at,
            steady_peak_spread_pct=steady_spread,
            variation=curve_variation(settled),
            steady_variation=curve_variation(local),
            length_sd_cm=statistics.pstdev(x.stroke_length_cm for x in settled) if len(settled) > 1 else 0.0,
            steady_length_sd_cm=statistics.pstdev(local_lengths) if len(local_lengths) > 1 else 0.0,
            short_strokes=len(cut),
            shortest_cm=min(lengths),
            stall_pct=stall_pct,
            stall_cm=0.0 if self.force_relative else stall_cm,  # its samples aren't centimetres
            steady_stall_pct=stall_stats(local)[0],
            stall_thirds=tuple(stall_stats(strokes[k * n // 3 : (k + 1) * n // 3])[0] for k in range(3)),
            cut_off_pct=cut_off_pct(strokes),
            no_reference=not ref["back_share"],
            over=without_peaks(over_effort(strokes)) if self.force_relative else over_effort(strokes),
        )

    # ------------------------------------------------------------ live cue

    def _window(self) -> list[StrokeCurve]:
        return self.effort.strokes[-CUE_WINDOW:] if self.effort else []

    def _window_measures(self) -> tuple[float, float, float]:
        """The last few strokes against steady: finish ratio, lateness (% of drive), % shorter."""
        window = self._window()
        curve = mean_curve(window)
        ref = self.effort_ref()
        expect = self.expected(self.effort_intensity(statistics.fmean(stroke_power(s) for s in window)))
        ratio = back_share(curve) / ((ref["back_share"] * expect) or 1)
        if not ref["back_share"]:  # no Easy rowing yet to compare with
            return 1.0, 0.0, 0.0
        if cut_off_pct(window) >= CUT_OFF_PCT:
            ratio = 1.0  # the end of the drive is missing: no finish cue on a cut-off curve
        # Stroke length not measured (newer SmartRow exports: every length 0): no length judgement at all.
        # (A stand-in of 1 cm here once made every stroke "100 % shorter", so LONGER STROKES always fired.)
        now_len = statistics.fmean(s.stroke_length_cm for s in window)
        if ref["length_cm"] > 0 and now_len > 0:
            short_by_pct = (ref["length_cm"] - now_len) / ref["length_cm"] * 100
        else:
            short_by_pct = 0.0
        return ratio, drive_lateness(curve, ref["curve"]), short_by_pct

    def _judge(
        self,
        previous: str | None,
        finish: _Finish,
        ratio: float,
        late: float,
        short_by_pct: float,
        stalls: int = 0,
    ) -> str:
        """The cue for a window of strokes against a reference (with a little hysteresis). Called once
        per stroke. "quiet": the finish still fades, but its cue has had its turn; nothing to show."""
        t = self.settings.cues
        finish.low = ratio < t.finish_cue or (finish.low and ratio < t.finish_clear)
        if finish.low:
            finish.low_at.append(self.last_time or 0.0)
        # Once started it stays for its strokes, also when the average climbs back over the line: on
        # 25 Dec 2026 it showed for two strokes, was missed, and had had its turn for the rest of the row.
        if not finish.over and (finish.low or finish.shown) and finish.shown < FINISH_CUE_STROKES:
            finish.shown += 1
            return "finish"
        finish.over = finish.over or finish.shown > 0
        if late > t.legs_cue or (previous == "legs" and late > t.legs_clear):
            return "legs"
        if short_by_pct > t.length_cue_pct or (previous == "length" and short_by_pct > t.length_clear_pct):
            return "length"
        if stalls >= t.transition_cue or (previous == "transition" and stalls > t.transition_clear):
            return "transition"
        return "quiet" if finish.low else "good"

    def _update_cue(self) -> None:
        e = self.effort
        if e is None:
            return
        if len(e.strokes) < CUE_MIN:
            e.cue = None
            return
        e.cue = self._judge(e.cue, e.finish, *self._window_measures(), stalls=_stalls(self._window()))

    def _easy_measures(self) -> tuple[float, float, float]:
        """The last few Easy strokes against the early Easy ones: finish ratio, lateness, % shorter."""
        b = self.baseline
        if b is None:  # nothing to hold them against yet
            return 1.0, 0.0, 0.0
        curve = mean_curve(self.easy_window)
        ratio = back_share(curve) / (b["back_share"] or 1)
        if cut_off_pct(self.easy_window) >= CUT_OFF_PCT:
            ratio = 1.0  # as in _window_measures
        short_by_pct = (
            (b["length_cm"] - statistics.fmean(s.stroke_length_cm for s in self.easy_window))
            / (b["length_cm"] or 1)
            * 100
        )
        return ratio, drive_lateness(curve, b["curve"]), short_by_pct

    def warming_up(self) -> bool:
        """The first FRESH_FROM_S of a row: warm-up strokes are shorter, so no Easy cues yet."""
        return self.first_time is None or (self.last_time or 0) - self.first_time < FRESH_FROM_S

    def _update_easy_cue(self) -> None:
        if self.baseline is None or len(self.easy_window) < CUE_MIN or self.warming_up():
            self.easy_cue = None
            return
        self.easy_cue = self._judge(
            self.easy_cue, self.easy_finish, *self._easy_measures()
        )  # no BETTER TRANSITION (see stall_at)

    # ------------------------------------------------------------ session summary

    def snapshot(self) -> IntervalCoach:
        """A copy of the session so far, for session_summary in a thread while strokes keep coming in
        here. Its lists are copied, what is in them (tuples, summaries of efforts that are over) is
        shared: about a millisecond, where the summary takes hundreds on a Pi 3B."""
        out = copy.copy(self)
        for name, value in vars(self).items():
            if isinstance(value, (list, deque, dict, set)):
                setattr(out, name, copy.copy(value))
        out.workout = copy.deepcopy(self.workout)
        out.reference = out.seat_window = None  # these ask the running sensors and files
        return out

    def session_summary(self) -> dict:
        """The whole session so far: totals, steady reference, every interval, and findings."""
        intervals = [i.as_dict() for i in self.intervals]
        for d, i in zip(intervals, self.intervals):  # where it sits in the session, for the activity file
            d["started_at_s"] = round(i.started_at - (self.first_time or i.started_at), 1)
        n = self.strokes_total
        hr = heart_rate_summary(self.trace, self.intervals, self.steady_power())
        from . import rhythm, steps, technique  # (steps imports this module)

        ladders = steps.find_ladders(self.stroke_log)
        if self.force_relative:
            ladders = without_peaks(ladders)
        rh = rhythm.session_rhythm(self.stroke_log, intervals, (self.saved_ref or {}).get("rhythm_last"))
        for e in (rh or {}).get("efforts", []):
            for d in intervals:
                if d["index"] == e["index"]:
                    d["rhythm"] = {k: v for k, v in e.items() if k != "index"}
        rhythm_lines = rhythm.rhythm_findings(rh)  # (sets rh["card_lines"], saved with rh below)
        w_bal = steps.wbal(self.stroke_log, self.ftp, self.w_prime)
        from . import workout as workout_mod

        workout_result = self.workout.result(self.stroke_log, self.first_time) if self.workout else None
        if hr:
            for d, h in zip(intervals, hr.pop("intervals")):
                d.update(h)
        from . import early_late, kleshnev, phases

        ends = early_late.compare(self.stroke_log, self.steady_power())
        drives = {row[0]: d["drive"] for row, d in phases.rows_durations(self.stroke_log)}
        k_numbers = kleshnev.session_numbers(
            self.stroke_log, intervals, self.seat_travel, self.weight_kg, drives, not self.force_relative
        )
        return {
            **({"force_relative": True} if self.force_relative else {}),
            "strokes": n,
            "rowing_s": round((self.last_time or 0) - (self.first_time or 0)),
            "avg_power_w": round(self.power_total / n) if n else 0,
            "avg_length_cm": round(self.length_total / n, 1) if n else 0,
            "steady_power_w": round(self.steady_power()),
            "steady_length_cm": round(self.steady_length(), 1),
            "steady_curve": [round(v) for v in mean_curve(self.steady)],
            "ftp": round(self.ftp) if self.ftp else None,
            # For shading the pictures: the intensity bands in watts, and the heart-rate zones.
            "power_bands": [list(b) for b in intensity_bands(self.ftp, self.band_easy_w())],
            "hr_zones": self.hr_zones,
            "settings": {
                "start_pct": None if self.ftp else self.settings.start_pct,
                "max_effort_min": None if self.ftp else self.max_effort_s / 60,
                "ftp_floor_pct": self.settings.ftp_floor_pct if self.ftp else None,
                "sensitivity": self.settings.sensitivity,
            },
            "thresholds": self.thresholds(),
            "stall_usual": self.stall_usual,
            "intervals": intervals,
            "heart_rate": hr,
            "easy_drift": self.easy_drift(),
            "early_late": ends,
            "fresh_easy": self._fresh_record(),
            "w_prime": round(self.w_prime) if self.w_prime else None,
            "wbal": w_bal,
            "ladders": ladders,
            "rhythm": rh,
            # Easy rowing's technique by the seat (technique.py); None without the seat sensor
            "technique": technique.summarise(
                rhythm.easy_pairs(self.stroke_log, intervals), self.settings.technique_level
            ),
            "workout": workout_result,
            "kleshnev": k_numbers,
            "findings": workout_mod.findings(workout_result)
            + findings(intervals, workout_result)
            + steps.ladder_findings(ladders)
            + easy_findings(self.easy_drift(), self._length_note())
            + early_late.findings(ends, len(intervals), not self.force_relative)
            + rhythm_lines
            + length_findings(self._length_note(), self.easy_drift())
            + heart_rate_findings(hr, intervals)
            + steps.wbal_findings(w_bal)
            + kleshnev.findings(k_numbers),
        }

    def _fresh_record(self) -> dict | None:
        """Today's fresh Easy stroke, for the session record (the next session's reference)."""
        result = self.fresh_result if self.fresh_done else self._fresh_outcome()[0]
        if not result:
            return None
        return {
            "curve": [round(v, 1) for v in result["curve"]],
            "back_share": round(result["back_share"], 4),
            "length_cm": round(result["length_cm"], 1),
            "strokes": result["strokes"],
            **({"force_relative": True} if self.force_relative else {}),
            **(
                {"measured_length_cm": round(result["measured_length_cm"], 1)}
                if "measured_length_cm" in result
                else {}
            ),
        }

    def _length_note(self) -> dict | None:
        return self.length_note if self.fresh_done else self._fresh_outcome()[2]

    def easy_drift(self) -> dict | None:
        """Easy rowing through the session: the finish and stroke length of the last EASY_DRIFT_N
        Easy strokes against the first (both medians, as single strokes scatter)."""
        n = EASY_DRIFT_N
        if len(self.easy_log) < 3 * n:
            return None
        # the first: the fresh Easy strokes (after the warm-up) when there are enough
        first = (
            [(back_share(s.force_n), s.stroke_length_cm, s.time, cut_off(s.force_n)) for s in self.fresh]
            if len(self.fresh) >= n
            else self.easy_log[:n]
        )
        last = self.easy_log[-n:]
        f0, f1 = statistics.median(x[0] for x in first), statistics.median(x[0] for x in last)
        l0, l1 = statistics.median(x[1] for x in first), statistics.median(x[1] for x in last)
        # Not readable: curves cut off at the end (the finish), or an export without stroke length.
        cut = sum(x[3] for x in first + last) * 100 / len(first + last) >= CUT_OFF_PCT
        finish = None if cut else round((f1 / f0 - 1) * 100) if f0 else 0
        length = round(l1 - l0) if l0 and l1 else None
        if finish is None and length is None:
            return None
        return {"finish_pct": finish, "length_delta_cm": length}

    def thresholds(self) -> dict:
        """Every number the judgements turn on, saved with each session: when one is tuned later, an
        old session still says what it was judged by (and a replay can be compared with the live row)."""
        c = self.settings.cues
        return {
            "ftp_bounds_pct": list(FTP_BOUNDS_PCT),
            "easy_bounds": list(EASY_BOUNDS),
            "ftp_floor_pct": self.settings.ftp_floor_pct,
            "end_pct": self.settings.end_pct,
            "min_effort_strokes": self.settings.min_effort_strokes,
            "end_confirm": END_CONFIRM,
            "split_min_strokes": SPLIT_MIN_STROKES,
            "settle_strokes": SETTLE_STROKES,
            "local_easy": LOCAL_EASY,
            "shape_min": SHAPE_MIN,
            "recovery_strokes": RECOVERY_STROKES,
            "fresh_window_s": [FRESH_FROM_S, FRESH_TO_S, FRESH_LATEST_S],
            "fresh_min": FRESH_MIN,
            "expected_finish": dict(EXPECTED_FINISH),
            "expect_range": list(EXPECT_RANGE),
            "expect_min": EXPECT_MIN,
            "good_finish": GOOD_FINISH,
            "ok_finish": OK_FINISH,
            "shorter_cm": SHORTER_CM,
            "uneven_variation": UNEVEN_VARIATION,
            "uneven_length_sd": [UNEVEN_LENGTH_SD_RATIO, UNEVEN_LENGTH_SD_MIN],
            "variation_floor": VARIATION_FLOOR,
            "short_stroke_pct": SHORT_STROKE_PCT,
            "stall": {
                "flat": STALL_FLAT,
                "steep": STALL_STEEP,
                "flag_pct": STALL_FLAG_PCT,
                "flag_over": STALL_FLAG_OVER,
            },
            "peak_spread": [PEAK_SPREAD_RATIO, PEAK_SPREAD_MIN],
            "drive_end_fraction": DRIVE_END_FRACTION,
            "sample_cm": SAMPLE_CM,
            "length_same_cm": LENGTH_SAME_CM,
            "length_adopt_rows": LENGTH_ADOPT_ROWS,
            "cues": {
                "window": CUE_WINDOW,
                "min": CUE_MIN,
                "finish_strokes": FINISH_CUE_STROKES,
                "sensitivity": self.settings.sensitivity,
                "finish": [c.finish_cue, c.finish_clear],
                "legs": [c.legs_cue, c.legs_clear],
                "length_pct": [c.length_cue_pct, c.length_clear_pct],
                "transition": [c.transition_cue, c.transition_clear],
            },
            "easy_drift_n": EASY_DRIFT_N,
            "drift_note": [DRIFT_NOTE_CM, DRIFT_NOTE_PCT],
            "rhythm": _rhythm_thresholds(),
        }

    def live_drift(self) -> str | None:
        """While rowing Easy: the last EASY_DRIFT_N Easy strokes against the fresh Easy stroke from
        the start of this row (medians), when they have faded by DRIFT_NOTE_CM or DRIFT_NOTE_PCT. Only
        fading: a longer stroke or a firmer finish isn't something to fix. The Easy cue judges a few
        strokes at a time; this is the slow version of it, for a long Easy stretch. (Comparing the last
        3 minutes with the 3 before was tried first: stroke-to-stroke scatter crossed 2 cm half the time.)"""
        n = EASY_DRIFT_N
        if len(self.fresh) < n or len(self.easy_log) < n or self.easy_log[-n][2] <= self.fresh[-1].time:
            return None  # the fresh stroke isn't done, or the last strokes still overlap it
        last = self.easy_log[-n:]
        f0 = statistics.median(back_share(s.force_n) for s in self.fresh)
        l0 = statistics.median(s.stroke_length_cm for s in self.fresh)
        f1, l1 = statistics.median(x[0] for x in last), statistics.median(x[1] for x in last)
        shorter, finish_pct = l0 - l1, (f1 / f0 - 1) * 100 if f0 else 0.0
        parts = []
        if shorter >= DRIFT_NOTE_CM:
            parts.append(f"strokes {round(shorter)} cm shorter")
        if finish_pct <= -DRIFT_NOTE_PCT:
            parts.append(f"finish {round(-finish_pct)}% lighter")
        return f"Easy: {' and '.join(parts)} than at the start" if parts else None

    # ------------------------------------------------------------ status

    def _strokes_after(self, t: float) -> int:
        """Strokes rowed after time t (counted from the newest, so cheap just after t)."""
        n = 0
        for row in reversed(self.stroke_log):
            if row[0] <= t:
                break
            n += 1
        return n

    def _workout_state(self, now: float) -> dict | None:
        """The planned workout's step, target and time left (workout.Player.state), or None."""
        if self.workout is None:
            return None
        distance = self.stroke_log[-1][1] if self.stroke_log else 0
        self.workout.advance(now, distance)
        rowing = self.last_time is not None and now - self.last_time <= GAP_S
        recent = statistics.fmean(r[2] for r in self.stroke_log[-3:]) if rowing and self.stroke_log else None
        since_end = self._strokes_after(self.workout.ended_at) if self.workout.done else 0
        rate = statistics.fmean(r[3] for r in self.stroke_log[-3:]) if rowing and self.stroke_log else None
        out = self.workout.state(now, distance, recent, since_end, rate)
        if out and out.get("state") == "running":
            # The effort level of this step's and the next step's targets (INTENSITIES): the colour
            # of the screens' countdown to the next step, and of its "GO".
            out["zone"] = self.intensity(out["target_w"]) if out.get("target_w") else None
            nxt = out.get("next")
            if nxt:
                nxt["zone"] = self.intensity(nxt["target_w"]) if nxt.get("target_w") else None
        return out

    def state(self, now: float) -> dict:
        """What the screen needs, for status.json."""
        if self.effort is not None and self.last_time is not None and now - self.last_time > GAP_S:
            self._finish(self.last_time)
        last = self.intervals[-1] if self.intervals else None
        out: dict = {
            "mode": "warmup" if not self.ready else "interval" if self.effort else "steady",
            "session_strokes": self.strokes_total,  # strokes in this session (the screen offers Y: Done)
            "ftp": round(self.ftp) if self.ftp else None,
            "steady_power_w": round(self.steady_power()),
            "intervals": len(self.intervals),
            "last": {**last.as_dict(), **self.lap_figures(last)} if last else None,
            "history": [
                {
                    **{k: v for k, v in i.as_dict().items() if k not in ("curve", "steady_curve")},
                    **self.lap_figures(i),
                }
                for i in self.intervals[-20:]
            ],
            "show_summary": bool(
                last
                and self.effort is None
                and now - last.ended_at < SUMMARY_SHOW_S
                and self._strokes_after(last.ended_at) < SUMMARY_SHOW_STROKES
            ),
            # Between efforts: Recovery or Easy (from the last few strokes), the latest stroke and the
            # reference it is drawn against (the early Easy strokes once there are enough, else the
            # recent ones), and the Easy cue (None while still learning).
            "intensity": self.intensity(statistics.median(stroke_power(r) for r in self.recent))
            if self.recent and self.effort is None
            else None,
            "cue": self.easy_cue if self.effort is None else None,
            "drift": self.live_drift() if self.effort is None else None,  # shown where there is no cue
            "warming_up": self.warming_up(),
            # What the Easy screen says while there is no cue: learning only when there is no Easy
            # stroke to judge against yet; otherwise it is waiting for Easy strokes after an effort.
            "waiting": "warming up"
            if self.warming_up()
            else "learning your Easy stroke"
            if self.baseline is None
            else "back to Easy",
            "easy_reference": ("last session" if self.saved_ref else "today") if self.baseline else None,
            "stroke_curve": list(self.preview_curve)
            if self.preview_curve
            else list(self.stroke_log[-1][6])
            if self.stroke_log
            else [],
            # last session's Easy shape shows from the start, so the curve tile isn't empty in the
            # warm-up (UX review U5, 21 Dec 2026)
            "steady_curve": [
                round(v) for v in (self.baseline["curve"] if self.baseline else mean_curve(self.steady))
            ]
            if self.steady or (self.baseline and self.baseline.get("curve"))
            else [],
            "length_delta_cm": round(
                statistics.fmean(s.stroke_length_cm for s in self.easy_window) - self.baseline["length_cm"]
            )
            if self.baseline and self.easy_window
            else None,
            # The rhythm bar (drive against recovery, last few strokes, low rates only). In an effort
            # too: its aim moves with the rate, and a bar that comes and goes makes the screen jump.
            "rhythm": _live_rhythm(self.stroke_log, now),
            "technique": _live_technique(self.stroke_log, now, self.settings.technique_level),
            "workout": self._workout_state(now),
            "hr_zones": self.hr_zones,  # for the live heart-rate zone bar (screen, page, floating window)
            # the intensity bands in watts, for the live power bar (floating window); without an FTP
            # only once today's Easy is known (after the warm-up): a guess would name zones wrongly
            "power_bands": [list(b) for b in intensity_bands(self.ftp, self.band_easy_w())]
            if self.ftp or self.bands_easy_w is not None or self._freeze_bands()
            else [],
            # The live curves' scale: its top and the ceiling it steps up from (faint lines at its thirds).
            "force_scale": {"top": self.force_top, "ceiling": self.force_ceiling},
            # The live stroke rate: the last RATE_STROKES strokes' average, to a tenth (the screens show it
            # as SmartRow does, the tenth smaller and raised); None when not rowing.
            "rate_spm": round(statistics.fmean(r[3] for r in self.stroke_log[-RATE_STROKES:]), 1)
            if self.stroke_log and self.last_time is not None and now - self.last_time <= GAP_S
            else None,
        }
        if out["intensity"] not in (None, "Recovery", "Easy"):
            out["intensity"] = "Easy"  # above Easy but not (yet) an effort
        if out["intensity"] == "Recovery":
            out["cue"] = None  # Recovery: the numbers only
        if self.effort is not None:
            strokes = self.effort.strokes
            window = self._window()
            first = strokes[0]
            judged = len(strokes) >= CUE_MIN
            ratio, late, short_by_pct = self._window_measures() if judged else (1.0, 0.0, 0.0)
            out["live"] = {
                "index": len(self.intervals) + 1,
                "intensity": self.effort_intensity(statistics.fmean(stroke_power(s) for s in strokes)),
                "elapsed_s": round(max(0.0, now - first.time), 1),  # the page runs on from here
                "strokes": len(strokes),
                "power_w": round(statistics.fmean(stroke_power(s) for s in strokes[-3:])),
                "avg_power_w": round(statistics.fmean(stroke_power(s) for s in strokes)),
                "length_cm": round(statistics.fmean(s.stroke_length_cm for s in window)),
                "cue": self.effort.cue,
                "finish_pct": round((ratio - 1) * 100) if judged else None,
                "length_delta_cm": round(
                    statistics.fmean(s.stroke_length_cm for s in window) - self.effort_ref()["length_cm"]
                ),
                # The screens' two bars (see balance()): None until there is enough to judge.
                "balance": round(balance(ratio, late, self.settings.cues), 2) if judged else None,
                "length_balance": round(length_balance(-short_by_pct, self.settings.cues), 2)
                if judged
                else None,
                "curve": [round(v) for v in mean_curve(window)],
                # the latest stroke (its curve as soon as it's sent), drawn live over steady
                "stroke_curve": list(self.preview_curve) if self.preview_curve else list(strokes[-1].force_n),
                "stall": stall_marker(window, self.effort.cue),  # where to mark it (BETTER TRANSITION)
                "steady_curve": [round(v) for v in self.effort_ref()["curve"]],
            }
        # Not really rowing yet (a few wake-up pulls), or stopped a while: no leftover stroke, no RECOVERY
        # label, no cue: every screen shows its plain "coach ready" view.
        out["idle"] = (
            self.strokes_total < READY_STROKES or self.last_time is None or now - self.last_time > IDLE_S
        )
        if out["idle"] and self.effort is None:
            out.update(
                {
                    "stroke_curve": [],
                    "intensity": None,
                    "cue": None,
                    "drift": None,
                    "rhythm": None,
                    "show_summary": False,
                }
            )
        return out


def _live_rhythm(log, now: float) -> dict | None:
    from . import rhythm

    return rhythm.live(log, now)


def _live_technique(log, now: float, level: str) -> dict | None:
    from . import technique

    return technique.live(log, now, level)


def _rhythm_thresholds() -> dict:
    from . import rhythm

    return {
        "lag_a": rhythm.LAG_A,
        "lag_b": rhythm.LAG_B,
        "lag_min_s": rhythm.LAG_MIN_S,
        "warmup_s": rhythm.WARMUP_S,
        "after_effort_s": rhythm.AFTER_EFFORT_S,
        "min_strokes": rhythm.MIN_STROKES,
        "aim_ratio": {str(r): rhythm.aim_ratio(r) for r in (18, 20, 24, 28, 32)},
        "low_rate_spm": rhythm.LOW_RATE_SPM,
        "near_aim": rhythm.NEAR_AIM,
        "rough_above_spm": rhythm.ROUGH_ABOVE_SPM,
    }


def stall_marker(strokes, cue: str | None) -> dict | None:
    """Where to mark the stall on the latest stroke's curve while BETTER TRANSITION shows: the
    samples where that stroke stalls ("now": true), or else where the recent ones did (false)."""
    if cue != "transition" or not strokes:
        return None
    latest = stall_span(strokes[-1].force_n) if strokes[-1].force_n else None
    if latest is not None:
        return {"sample": latest[0], "until": latest[1], "now": True}
    hits = [a for a in (stall_span(s.force_n) for s in strokes if s.force_n) if a is not None]
    if not hits:
        return None
    return {
        "sample": round(statistics.median(a for a, _ in hits)),
        "until": round(statistics.median(b for _, b in hits)),
        "now": False,
    }


def _stalls(strokes) -> int:
    """How many of these strokes stall after the peak (stall_at)."""
    return sum(stall_at(s.force_n) is not None for s in strokes if s.force_n)


def _pct(value: int) -> str:
    """+3%, −15% (a real minus sign, as on the screens)."""
    return f"{value:+d}%".replace("-", "\u2212")


def _clock(seconds: float) -> str:
    m, s = divmod(round(seconds), 60)
    return f"{m}:{s:02d}"


def _names(items: list[dict]) -> str:
    names = [f"I{i['index']}" for i in items]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _which(items: list[dict], n: int) -> str:
    """The efforts by name when there are a few, else how many of how many."""
    if len(items) <= 4:
        return _names(items)
    return f"all {n} efforts" if len(items) == n else f"{len(items)} of {n} efforts"


def _span(values, unit: str = "%") -> str:
    lo, hi = round(min(values)), round(max(values))
    return f"{lo}{unit}" if lo == hi else f"{lo}\u2013{hi}{unit}"


def over_text(over: dict, only_slipped: bool = False, skip: tuple = ()) -> str:
    """'power −3%, peak force −8%, rate +0.6 spm, ...' from over_effort's change (first third to last)."""
    c, t = over["change"], over["thirds"]
    signed = lambda v, unit, nd=0: f"{v:+.{nd}f}{unit}".replace("-", "\u2212")  # noqa: E731
    parts = {
        "power fell": f"power {signed(c['power_pct'], '%')}",
        "peak": f"peak force {signed(c['peak_pct'], '%')}",
        "rate": f"rate {signed(c['spm'], ' spm', 1)}",
        "finish faded": f"finish {signed(c['finish_pct'], '%')}" if c.get("finish_pct") is not None else None,
        "strokes shorter": f"length {signed(c['length_cm'], ' cm')}"
        if c.get("length_cm") is not None
        else None,
        "drive": f"drive time {signed(c['drive_s'], ' s', 2)}" if c.get("drive_s") is not None else None,
        "stall grew": f"stall {t[0]['stall_pct']}\u2192{t[2]['stall_pct']}%",
    }
    keys = over["slipped"] if only_slipped else list(parts)
    return ", ".join(text for k in keys if (text := parts.get(k)) and k not in skip)


def _eased_by_plan(interval: dict, workout: dict | None) -> bool:
    """Whether the planned workout (workout.Player.result) steps down within this effort."""
    if not workout or "started_at_s" not in interval:
        return False
    from .workout import STEP_SETTLE_S

    start = interval["started_at_s"]
    end = start + interval["duration_s"]
    # (a step that only touches the effort, as the Easy one after it can, is no part of it)
    targets = [
        s["target_w"]
        for s in workout["steps"]
        if s.get("target_w") is not None and min(end, s["end_s"]) - max(start, s["start_s"]) > STEP_SETTLE_S
    ]
    return any(b < a for a, b in zip(targets, targets[1:]))


def findings(intervals: list[dict], workout: dict | None = None) -> list[str]:
    """A few plain sentences about the session's intervals (summary dicts, as in as_dict()).

    Only says what the numbers show clearly; nothing when there is nothing to say.
    workout: the planned workout's result, if one was rowed (a step down in it is no fade).
    """
    if not intervals:
        return ["No efforts: Easy rowing only, or efforts too short or too close to the Easy pace to count."]
    told = [{**i, "eased_by_plan": True} if _eased_by_plan(i, workout) else i for i in intervals]
    return [line for about in FINDINGS_ABOUT for line in about(told)]


def _about_kinds(intervals: list[dict]) -> list[str]:
    """How many efforts of each intensity, with their watts."""
    out: list[str] = []
    kinds = [k for k in INTENSITIES if any(i.get("intensity") == k for i in intervals)]
    if kinds:
        parts = []
        for k in kinds:
            these = [i for i in intervals if i.get("intensity") == k]
            watts = [round(i["power_w"]) for i in these if i.get("power_w")]
            span = (
                ""
                if not watts
                else f" ({min(watts)} W)"
                if min(watts) == max(watts)
                else f" ({min(watts)}\u2013{max(watts)} W)"
            )
            parts.append(f"{len(these)} {k}{span}")
        out.append("Efforts: " + ", ".join(parts) + ".")
    return out


def _about_unjudged(intervals: list[dict]) -> list[str]:
    """The efforts whose finish can't be judged against Easy, and why."""
    out: list[str] = []
    n = len(intervals)
    unknown = [i for i in intervals if i["rating"] == "unknown"]  # curves cut off: finish not judged
    first_hard = [i for i in unknown if i.get("no_reference")]
    cut = [i for i in unknown if not i.get("no_reference")]
    if first_hard:
        stalls = [i for i in first_hard if i.get("stall_pct", 0) >= STALL_NOTE_PCT]
        out.append(
            f"{_names(first_hard)} came before any Easy rowing, so there was no Easy stroke to compare "
            f"{'it' if len(first_hard) == 1 else 'them'} with"
            + (
                "; judged over the effort instead"
                if all(i.get("over") for i in first_hard)
                else ": power, rate and heart rate only"
            )
            + (
                f"; a stall just after the peak on {_span([i['stall_pct'] for i in stalls])} of strokes"
                if stalls
                else ""
            )
            + "."
        )
    if cut:
        out.append(
            f"The force curves were cut off before the end of the drive in {_which(cut, n)} "
            f"({_span([i.get('cut_off_pct', 0) for i in cut])} of strokes): the stroke runs past the "
            f"about 140 cm the sensor records, so the finish isn't judged there."
        )
    return out


def _about_finish(intervals: list[dict]) -> list[str]:
    """Which efforts kept their finish and length, and which didn't."""
    out: list[str] = []
    shorter = [i for i in intervals if i.get("length_delta_cm", 0) <= SHORTER_CM]
    good = [i for i in intervals if i["rating"] == "good" and not i.get("legs_late") and i not in shorter]
    faded = [i for i in intervals if i["rating"] == "short"]  # "short": the finish faded (an old name)
    ok = [i for i in intervals if i["rating"] == "ok"]
    n = len(intervals)
    judged = sum(i["rating"] != "unknown" for i in intervals)
    kept = "shape and length" if all(i.get("length_known", True) for i in intervals) else "shape"
    if judged and len(good) == judged:
        if judged == n:
            out.append(
                f"The effort kept its {kept}: finish within 5% of your usual at that intensity."
                if n == 1
                else f"{'Both' if n == 2 else f'All {n}'} efforts kept their {kept}: finish within 5% of "
                f"your usual at that intensity."
            )
        else:
            out.append(f"Every effort whose finish could be read kept its {kept} ({_which(good, n)}).")
    elif good:
        out.append(
            f"{len(good)} of {judged} efforts kept their {kept}"
            + (f" ({_names(good)})." if len(good) <= 4 else ".")
        )
    for i in intervals:  # the cue came on, but over the whole effort the finish held
        if i["rating"] == "good" and i.get("finish_low_strokes", 0) >= FINISH_CUE_STROKES:
            out.append(
                f"The finish dropped for a while in I{i['index']} ({i['finish_low_strokes']} of "
                f"{i['strokes']} strokes), though over the whole effort it held."
            )
    if faded:
        lo, hi = min(i["finish_pct"] for i in faded), max(i["finish_pct"] for i in faded)
        span = _pct(lo) if lo == hi else f"{_pct(hi)} to {_pct(lo)}"
        out.append(f"The finish faded in {_which(faded, n)}: {span} against your usual at that intensity.")
    if ok:
        if len(ok) <= 4:
            pcts = ", ".join(_pct(i["finish_pct"]) for i in ok)
        else:
            lo, hi = min(i["finish_pct"] for i in ok), max(i["finish_pct"] for i in ok)
            pcts = _pct(lo) if lo == hi else f"{_pct(hi)} to {_pct(lo)}"
        out.append(f"The finish eased a little against Easy in {_which(ok, n)} ({pcts}).")
    if shorter:
        cm = sum(i["length_delta_cm"] for i in shorter) / len(shorter)
        out.append(f"Strokes were shorter than Easy in {_names(shorter)} (about {abs(cm):.0f} cm).")

    # Did the longer efforts slip and the shorter ones hold?
    slipped = [i for i in intervals if i in faded or i in shorter]
    if len(slipped) >= 2 and len(good) >= 2:
        d_slip = sum(i["duration_s"] for i in slipped) / len(slipped)
        d_good = sum(i["duration_s"] for i in good) / len(good)
        if d_slip > d_good * 1.3:
            out.append(
                f"The ones that slipped were the longer efforts (about {_clock(d_slip)} against "
                f"{_clock(d_good)})."
            )
    return out


def _about_over(intervals: list[dict]) -> list[str]:
    """Each effort against itself: its first third to its last."""
    out: list[str] = []
    n = len(intervals)
    # Over the effort: each against its own first third (the only judge of one with no Easy before it).
    overs = [i for i in intervals if i.get("over")]
    for i in [i for i in overs if i.get("no_reference")]:
        o = i["over"]
        out.append(
            f"Over I{i['index']}, first third to last: {over_text(o)}"
            f": {'built' if o.get('built') else 'held' if o['held'] else 'faded: ' + ', '.join(o['slipped'])}."
        )
    slid = [
        i for i in overs if not i["over"]["held"] and not i["over"].get("built") and not i.get("no_reference")
    ]
    # (a stall that grows is told with the other stall lines, by thirds: only the rest here)
    told = [i for i in slid if [r for r in i["over"]["slipped"] if r != "stall grew"]]
    # A clear fade in power gets a word on pacing, on the same line; not when the plan stepped down. No
    # claim that even is faster: at the same work a fast start only feels hard sooner (Boillet, 2022), and
    # elite 2k races start fast (Garland, 2005).
    fast = [
        i for i in told if i["over"]["change"]["power_pct"] <= OVER_PACING_PCT and not i.get("eased_by_plan")
    ]
    pacing = (
        f" A clear fade in power in {_which(fast, len(overs))}: at an even pace the same work feels hard "
        f"later, unless the fast start was the plan."
        if fast
        else ""
    )
    if len(told) > 4:
        reasons = [r for i in told for r in i["over"]["slipped"] if r != "stall grew"]
        top = max(reasons, key=reasons.count)  # (of a set, a tie fell differently at each start)
        out.append(
            f"{len(told)} of {len(overs)} efforts faded from their first third to their last "
            f"(most often: {top})." + pacing
        )
    elif told:
        # One line, each figure said against what it compares: within the effort (its first third to its
        # last) is not against Easy, so a finish above Easy that eased within the effort says both.
        def within(i: dict) -> str:
            text = f"I{i['index']} {over_text(i['over'], only_slipped=True, skip=('stall grew',))}"
            if (
                i.get("finish_pct") is not None
                and i["finish_pct"] > 0
                and any(r.startswith("finish") for r in i["over"]["slipped"])
            ):
                text += f" ({_pct(i['finish_pct'])} against Easy overall)"
            return text

        out.append(
            "Within the effort, first third to last: " + "; ".join(within(i) for i in told) + "." + pacing
        )
    built = [i for i in overs if i["over"].get("built") and not i.get("no_reference")]
    if built:
        out.append(
            f"{_names(built)} built from {'its' if len(built) == 1 else 'their'} first third to "
            f"{'its' if len(built) == 1 else 'their'} last (power "
            f"{_span([i['over']['change']['power_pct'] for i in built])} higher): a build, not a hold, "
            f"so not judged for holding."
        )
    judged_over = [i for i in overs if not i.get("no_reference") and not i["over"].get("built")]
    if judged_over and not slid:
        everyone = len(judged_over) == n - len([i for i in overs if i.get("no_reference")])
        who = (
            ("The effort" if n == 1 else "Every effort")
            if everyone
            else _names(judged_over)
            if len(judged_over) <= 4
            else f"{len(judged_over)} of {n} efforts"
        )
        mine = "its" if len(judged_over) == 1 else "their"
        what = ["power"] + [
            k
            for k, key in (("finish", "finish_pct"), ("length", "length_cm"))
            if any(i["over"]["change"].get(key) is not None for i in judged_over)
        ]
        out.append(f"{who} held from {mine} first third to {mine} last ({', '.join(what)} and stall).")
    return out


def _about_long_fades(intervals: list[dict]) -> list[str]:
    """The long effort whose finish faded most within itself."""
    out: list[str] = []
    long_fades = [
        i
        for i in intervals
        if i["duration_s"] >= 90
        and i.get("fade_pct", 0) <= -5
        and not i.get("over")
        and i["rating"] != "unknown"
    ]  # a cut-off curve can't say how the finish moved either
    if long_fades:
        worst = min(long_fades, key=lambda i: i["fade_pct"])
        out.append(
            f"I{worst['index']} faded within itself: finish {_pct(worst['fade_pct'])} from its first third "
            f"to its last."
        )
    return out


def _about_legs(intervals: list[dict]) -> list[str]:
    """Efforts with a later push than in Easy rowing."""
    out: list[str] = []
    n = len(intervals)
    legs = [i for i in intervals if i.get("legs_late")]
    if legs:
        out.append(
            f"The push came later in the drive than in Easy rowing in {_which(legs, n)}. The curve can't say "
            f"why (an early arm pull and a slow push off the catch look alike); a video of an effort can. "
            f"Kleshnev names the two faults ergometer rowing breeds: the body opening early with a slow leg "
            f"push, and a soft catch with a late peak."
        )
    return out


def _about_uneven(intervals: list[dict]) -> list[str]:
    """Efforts whose strokes varied more than the Easy ones before."""
    out: list[str] = []
    n = len(intervals)
    uneven = [i for i in intervals if i.get("uneven")]
    if len(uneven) > 3:
        out.append(
            f"{_which(uneven, n)[0].upper()}{_which(uneven, n)[1:]} were uneven: strokes varied "
            f"{_span([i['variation_ratio'] for i in uneven], '')}\u00d7 as much as in the Easy rowing before."
        )
        uneven = []
    for i in uneven:
        detail = [f"strokes varied {i['variation_ratio']:.1f}\u00d7 as much as in the Easy rowing before it"]
        if i.get("length_sd_cm", 0) >= max(2 * i.get("steady_length_sd_cm", 0), UNEVEN_LENGTH_SD_MIN):
            detail.append(
                f"length \u00b1{i['length_sd_cm']:.0f} cm against \u00b1{i['steady_length_sd_cm']:.0f}"
            )
        if i.get("short_strokes"):
            n_short = i["short_strokes"]
            detail.append(
                f"{n_short} stroke{'s' if n_short > 1 else ''} cut short (shortest {i['shortest_cm']} cm)"
            )
        out.append(f"I{i['index']} was uneven: " + ", ".join(detail) + ".")
    return out


def _about_stalls(intervals: list[dict]) -> list[str]:
    """Stalls just after the peak that count."""
    out: list[str] = []
    n = len(intervals)
    stalled = [i for i in intervals if i.get("transition")]
    if stalled:
        pcts = (
            ", ".join(f"{i['stall_pct']}%" for i in stalled)
            if len(stalled) <= 4
            else _span([i["stall_pct"] for i in stalled])
        )
        cm = round(statistics.median(i["stall_cm"] for i in stalled))
        where = f" (about {cm} cm into the drive)" if cm else ""
        out.append(
            f"The force stalled just after the peak{where} in {_which(stalled, n)} "
            f"({pcts} of strokes): a break in the handover after the peak. The curve can't say which one; "
            f"keeping the arms relaxed until the swing is nearly done tells legs-to-back from back-to-arms, "
            f"and a video shows it. For legs to back, Kleshnev's advice: legs first, and open the body from "
            f"about square knees (the handle over the feet), not before."
        )
    habitual = [i for i in intervals if i.get("habitual_stall")]
    if habitual:
        out.append(
            f"A stall just after the peak on many strokes in {_which(habitual, n)} "
            f"({_span([i['stall_pct'] for i in habitual])}), as in the Easy rowing between them "
            f"({_span([i.get('steady_stall_pct', 0) for i in habitual])}): part of the stroke itself, not "
            f"something the efforts brought on. Kleshnev's advice for the handover: legs first, open the "
            f"body from about square knees (the handle over the feet), arms last; a video shows where it "
            f"hesitates."
        )
    return out


def _about_small_stalls(intervals: list[dict]) -> list[str]:
    """Stalls on fewer strokes, and how they moved over the effort."""
    out: list[str] = []
    n = len(intervals)
    small = [i for i in intervals if i.get("small_stall")]

    def stall_thirds(i: dict) -> list[int]:
        return i.get("stall_thirds") or [0, 0, 0]

    # Up in the middle third and down again by the end: said plainly, effort by effort (the middle third can be
    # over the flag while the whole effort is not).
    bumped = [
        i
        for i in small
        if stall_thirds(i)[2] - stall_thirds(i)[0] < 8 and stall_thirds(i)[1] - stall_thirds(i)[0] >= 8
    ]
    for i in bumped[:4]:
        first, mid, end = stall_thirds(i)
        out.append(
            f"I{i['index']}: a stall just after the peak in the middle third ({mid}% of strokes), "
            + ("gone by the end" if end == 0 else f"down to {end}% by the end")
            + f" ({i['stall_pct']}% over the effort; flagged from {STALL_FLAG_PCT:.0f}%)."
        )
    small = [i for i in small if i not in bumped[:4]]
    if small:
        if len(small) <= 4:
            each = " and ".join(
                f"{_names([i])} ({i['stall_pct']}%" + (" of strokes)" if k == 0 else ")")
                for k, i in enumerate(small)
            )
        else:
            each = f"{_which(small, n)} ({_span([i['stall_pct'] for i in small])} of strokes)"
        # rising: higher in the last third than the first; a bump: up in the middle third, down again by the end
        rising = [i for i in small if stall_thirds(i)[2] - stall_thirds(i)[0] >= 8]
        bump = [i for i in small if i not in rising and stall_thirds(i)[1] - stall_thirds(i)[0] >= 8]
        trend = ""
        if rising:
            starts = [stall_thirds(i)[0] for i in rising]
            ends = [stall_thirds(i)[2] for i in rising]
            where = "each effort" if len(rising) == len(small) and len(small) > 1 else _which(rising, n)
            trend = f", rising through {where} (from {_span(starts)} in the first third to {_span(ends)} in the last)"
        if bump:
            by = "; ".join(
                ("" if len(bump) == 1 else f"{_names([i])} ")
                + f"{stall_thirds(i)[0]}\u2192{stall_thirds(i)[1]}\u2192{stall_thirds(i)[2]}%"
                for i in bump[:4]
            )
            trend += f", {'and ' if rising else ''}up mid-effort and down again by the end in {_which(bump, n)} ({by} by thirds)"
        out.append(f"A small stall just after the peak in {each}{trend}; flagged from {STALL_FLAG_PCT:.0f}%.")
    return out


def _about_peak(intervals: list[dict]) -> list[str]:
    """Efforts whose peak landed less consistently."""
    out: list[str] = []
    wander = [i for i in intervals if i.get("peak_wanders")]
    if wander:
        spreads = ", ".join(f"\u00b1{i['peak_spread_pct']:.0f}%" for i in wander)
        steady_spread = wander[0].get("steady_peak_spread_pct", 0)
        out.append(
            f"The force peak landed less consistently from stroke to stroke in {_names(wander)} "
            f"({spreads} of the drive, against \u00b1{steady_spread:.0f}% in Easy rowing)."
        )
    return out


def _about_easy_pace(intervals: list[dict]) -> list[str]:
    """Whether the Easy pace between the efforts held."""
    out: list[str] = []
    steady = [i["steady_power_w"] for i in intervals if i.get("steady_power_w")]
    if len(steady) >= 2 and min(steady):
        change = (steady[-1] - steady[0]) / steady[0] * 100
        if abs(change) <= 5:
            out.append(f"Easy pace held at about {round(sum(steady) / len(steady))} W between efforts.")
        else:
            out.append(f"Easy pace went from {steady[0]} W to {steady[-1]} W over the session.")
    return out


FINDINGS_ABOUT = (  # in the order they are told
    _about_kinds,
    _about_unjudged,
    _about_finish,
    _about_over,
    _about_long_fades,
    _about_legs,
    _about_uneven,
    _about_stalls,
    _about_small_stalls,
    _about_peak,
    _about_easy_pace,
)


# ---------------------------------------------------------------- heart rate (optional)

HR_PEAK_AFTER_S = 30.0  # heart rate peaks a little after an effort ends
HR_RECOVERY_S = 60.0  # recovery: the drop this long after the peak
HR_MIN_COVERAGE = 0.5  # share of strokes with a reading before heart rate is reported
DRIFT_MIN_POINTS = 40  # steady strokes needed in each half for the drift
DRIFT_SKIP_S = 600.0  # heart rate is still climbing during the warm-up: left out of the drift
# The drift (Joe Friel's aerobic decoupling, Pa:HR) means something only over a long, steady, aerobic
# stretch: at least this much steady rowing (14 Dec 2026, after the expert review; it was 2 x 40
# strokes, about 4 minutes). Bands as TrainingPeaks gives them: under 5 % sound aerobic endurance,
# 5-10 % some limitation or fatigue, over 10 % likely above the aerobic threshold. A coaching
# convention, not a research cut-off.
DRIFT_MIN_S = 1200.0
DRIFT_OK_PCT, DRIFT_HIGH_PCT = 5.0, 10.0
STEADY_GAP_S = 10.0  # strokes further apart than this don't add to the steady time


EASY_DRIFT_N = 60  # strokes at each end of the session's Easy rowing, for easy_drift()
DRIFT_NOTE_CM, DRIFT_NOTE_PCT = (
    3.0,
    8.0,
)  # live_drift: Easy strokes this much shorter, or finish this much lighter


def fresh_stats(strokes: list[StrokeCurve]) -> dict:
    """The fresh Easy stroke from a list of strokes: average curve, its back-half share, length."""
    curve = mean_curve(strokes)
    return {
        "curve": curve,
        "back_share": back_share(curve),
        "length_cm": statistics.fmean(s.stroke_length_cm for s in strokes),
        "strokes": len(strokes),
    }


def _merged_length(note: dict | None, drift: dict | None) -> bool:
    """Today's Easy strokes longer than last row's AND changed within this row: easy_findings tells both."""
    return bool(
        note
        and not note["kept"]
        and not note.get("adopted_rows")
        and note["change_cm"] > 0
        and drift
        and drift.get("length_delta_cm") is not None
        and abs(drift["length_delta_cm"]) >= 2
    )


def length_findings(note: dict | None, drift: dict | None = None) -> list[str]:
    """The stroke length calibration, when today's fresh strokes differed clearly from last time's."""
    if not note or _merged_length(note, drift):
        return []
    cm = abs(note["change_cm"])
    if note["kept"]:
        return [f"Fresh Easy strokes were {cm} cm shorter than last time; the coach kept last time's length."]
    if note.get("adopted_rows"):
        return [
            f"Easy strokes were {cm} cm shorter {note['adopted_rows']} rows running: the new length reference."
        ]
    return [f"Fresh Easy strokes were {cm} cm longer than last time: the new length reference."]


def easy_findings(drift: dict | None, note: dict | None = None) -> list[str]:
    """One sentence on how Easy rowing changed from the first minutes to the last, if it did (with the
    change since the last row's Easy strokes, when both moved: one length line, not two)."""
    if not drift:
        return []
    parts = []
    finish, length = drift.get("finish_pct"), drift.get("length_delta_cm")
    if note and length is not None and _merged_length(note, drift):
        out = [
            f"Easy strokes: {note['change_cm']} cm longer than last row (the new length reference), and "
            f"{abs(length)} cm {'longer' if length > 0 else 'shorter'} by the end of this row than at its start "
            "(not counted against the efforts: each is judged against the Easy rowing just before it)."
        ]
        if finish is not None and abs(finish) >= 5:
            out.append(f"Easy rowing, last minutes against the first: finish {_pct(finish)}.")
        return out
    if finish is not None and abs(finish) >= 5:
        parts.append(f"finish {_pct(finish)}")
    if length is not None and abs(length) >= 2:
        parts.append(f"strokes {abs(length)} cm {'longer' if length > 0 else 'shorter'}")
    if not parts:
        what = (
            "its shape"
            if finish is not None and length is not None
            else "its finish"
            if finish is not None
            else "its stroke length"
        )
        return [f"Easy rowing kept {what} from the first minutes to the last."]
    return [
        f"Easy rowing, last minutes against the first: {' and '.join(parts)} "
        "(efforts are judged against the Easy rowing just before them, so this isn't counted against them)."
    ]


def heart_rate_summary(
    trace: list[tuple[float, int, float]], intervals: list[IntervalSummary], steady_power: float
) -> dict | None:
    """Heart rate for the session and each interval, or None without a strap (or too few readings).

    Per interval: average during it, peak (up to HR_PEAK_AFTER_S after it), and the drop in the
    minute after the peak (left out if the next interval started first). For the session:
    average, maximum, and the drift of heart rate against power over the steady rowing
    (first half against second, after the warm-up; positive = more beats for the same watts later).
    """
    readings = [(t, hr, p) for t, hr, p in trace if hr > 0]
    if not trace or len(readings) < HR_MIN_COVERAGE * len(trace):
        return None
    windows = [(i.started_at, i.started_at + i.duration_s) for i in intervals]
    per_interval = []
    for k, (t0, t1) in enumerate(windows):
        during = [hr for t, hr, _ in readings if t0 <= t <= t1]
        around = [(hr, t) for t, hr, _ in readings if t0 <= t <= t1 + HR_PEAK_AFTER_S]
        entry: dict = {
            "hr_avg": round(sum(during) / len(during)) if during else None,
            "hr_peak": max(around)[0] if around else None,
            "hr_recovery": None,
        }
        # Recovery: from the highest reading around the effort's end (in a long effort the peak can
        # come minutes before it ends, and a minute after that point the effort is still going).
        at_end = [(hr, t) for hr, t in around if t >= t1 - HR_PEAK_AFTER_S]
        if at_end:
            peak, t_peak = max(at_end)
            next_start = windows[k + 1][0] if k + 1 < len(windows) else float("inf")
            target = t_peak + HR_RECOVERY_S
            later = [(abs(t - target), hr) for t, hr, _ in readings if abs(t - target) <= 6]
            if later and target < next_start:
                entry["hr_recovery"] = peak - min(later)[1]
        per_interval.append(entry)

    # Steady rowing only: away from efforts and their recovery, not easy paddling.
    steady = [
        (t, hr, p)
        for t, hr, p in readings
        if p >= steady_power * EASY_RATIO and not any(t0 - 5 <= t <= t1 + 90 for t0, t1 in windows)
    ]
    settled = [x for x in steady if x[0] >= trace[0][0] + DRIFT_SKIP_S]
    drift = None
    steady_s = sum(b[0] - a[0] for a, b in zip(settled, settled[1:]) if b[0] - a[0] <= STEADY_GAP_S)
    if len(settled) >= 2 * DRIFT_MIN_POINTS and steady_s >= DRIFT_MIN_S:
        half = len(settled) // 2

        def per_beat(points):
            return sum(p for _, _, p in points) / sum(hr for _, hr, _ in points)

        first, second = per_beat(settled[:half]), per_beat(settled[half:])
        drift = round((first - second) / first * 100, 1)
    hrs = [hr for _, hr, _ in readings]
    return {
        "avg": round(sum(hrs) / len(hrs)),
        "max": max(hrs),
        "steady_avg": round(sum(hr for _, hr, _ in steady) / len(steady)) if steady else None,
        "watts_per_beat": round(sum(p for *_, p in steady) / sum(hr for _, hr, _ in steady), 3)
        if steady
        else None,
        "drift_pct": drift,
        "drift_minutes": round(steady_s / 60) if drift is not None else None,
        "intervals": per_interval,
    }


def heart_rate_findings(hr: dict | None, intervals: list[dict]) -> list[str]:
    if not hr:
        return []
    out = []
    peak_in = [i for i in intervals if i.get("hr_peak") == hr["max"]]
    where = f" (I{peak_in[0]['index']})" if peak_in else ""
    out.append(f"Heart rate averaged {hr['avg']} bpm and peaked at {hr['max']}{where}.")
    recoveries = [(i["hr_recovery"], i["index"]) for i in intervals if i.get("hr_recovery") is not None]
    if recoveries:
        mean = sum(r for r, _ in recoveries) / len(recoveries)
        best, k = max(recoveries)
        out.append(
            f"After the efforts it dropped {mean:.0f} bpm in the first minute on average "
            f"(most: {best} after I{k})."
        )
    if hr.get("drift_pct") is not None:
        d = hr["drift_pct"]
        over = f" over {hr['drift_minutes']} minutes of steady rowing" if hr.get("drift_minutes") else ""
        if d <= DRIFT_OK_PCT:
            out.append(
                f"Heart rate stayed in step with power{over} (drift {_pct(round(d))}; under 5% shows sound "
                f"aerobic endurance at this pace)."
            )
        elif d <= DRIFT_HIGH_PCT:
            out.append(
                f"Steady rowing took {d:.0f}% more heartbeats per watt in the second half than the first{over} "
                f"(5-10%): aerobic endurance at this pace is still building, or fatigue, heat or too little fuel."
            )
        else:
            out.append(
                f"Steady rowing took {d:.0f}% more heartbeats per watt in the second half than the first{over} "
                f"(over 10%): this pace is probably above your aerobic threshold for now, or it was hot or "
                f"you ran low on fuel."
            )
    return out

"""PM5 workouts: plans built from CSAFE commands, and the tracker rowing through them."""

import datetime as dt

from oarlink.metrics import Capabilities, Counter, Live, Metrics, SessionState
from oarlink.outputs.pm5_ble import Pm5Persona
from oarlink.protocols import pm5
from oarlink.protocols.pm5 import Char, CsafeCommand, WorkoutState
from oarlink.protocols.pm5_workout import (
    JUST_ROW,
    Interval,
    Kind,
    Phase,
    Plan,
    PlanBuilder,
    Pm5Tracker,
    Target,
    kcal_per_hour,
)

WHEN = dt.datetime(2026, 12, 11, 18, 0)
CAPS = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.POWER_W}),
)


def m(t, strokes, distance, state=SessionState.ROWING, elapsed=None):
    return Metrics(
        time=t,
        state=state,
        capabilities=CAPS,
        distance_m=distance,
        strokes=strokes,
        elapsed_s=t if elapsed is None else elapsed,
        stroke_rate_spm=24.0,
        power_w=200.0 if state is SessionState.ROWING else 0.0,
    )


def u(data, start, size):
    return int.from_bytes(data[start : start + size], "little")


def duration(kind, value):
    return bytes([kind]) + value.to_bytes(4, "big")


def cmd(command, data=b""):
    return CsafeCommand(command, bytes(data))


def build(*commands):
    b = PlanBuilder()
    for c in commands:
        b.command(c)
    return b.build()


# ---------------------------------------------------------------------- plans


def test_fixed_distance_with_splits():
    plan = build(
        cmd(pm5.PM_SET_WORKOUTINTERVALCOUNT, [0]),
        cmd(pm5.PM_SET_WORKOUTTYPE, [3]),
        cmd(pm5.PM_SET_WORKOUTDURATION, duration(0x80, 2000)),
        cmd(pm5.PM_SET_SPLITDURATION, duration(0x80, 500)),
        cmd(pm5.PM_SET_RESTDURATION, [0, 0]),  # ErgData sends a rest of 0: no rest
    )
    assert plan == Plan(3, (Interval(Target(Kind.DISTANCE, 2000), split=Target(Kind.DISTANCE, 500)),))


def test_repeating_time_intervals_end_without_rest():
    plan = build(
        cmd(pm5.PM_SET_WORKOUTTYPE, [pm5.WORKOUTTYPE_FIXEDTIME_INTERVAL]),
        cmd(pm5.PM_SET_WORKOUTDURATION, duration(0x00, 48000)),
        cmd(pm5.PM_SET_RESTDURATION, (120).to_bytes(2, "big")),
    )
    assert len(plan.intervals) == 25
    assert plan.intervals[0] == Interval(Target(Kind.TIME, 480.0), rest_s=120.0)
    assert plan.intervals[-1].rest_s == 0


def test_variable_intervals_and_just_row_splits():
    plan = build(
        cmd(pm5.PM_SET_WORKOUTINTERVALCOUNT, [0]),
        cmd(pm5.PM_SET_WORKOUTTYPE, [pm5.WORKOUTTYPE_VARIABLE_INTERVAL]),
        cmd(pm5.PM_SET_INTERVALTYPE, [1]),
        cmd(pm5.PM_SET_WORKOUTDURATION, duration(0x80, 500)),
        cmd(pm5.PM_SET_RESTDURATION, (60).to_bytes(2, "big")),
        cmd(pm5.PM_SET_WORKOUTINTERVALCOUNT, [1]),
        cmd(pm5.PM_SET_INTERVALTYPE, [6]),
        cmd(pm5.PM_SET_WORKOUTDURATION, duration(0x40, 25)),
    )
    assert plan.intervals == (
        Interval(Target(Kind.DISTANCE, 500), rest_s=60.0),
        Interval(Target(Kind.CALORIES, 25)),
    )
    just_row = build(cmd(pm5.PM_SET_WORKOUTTYPE, [1]), cmd(pm5.PM_SET_SPLITDURATION, duration(0x00, 6000)))
    assert just_row == Plan(1, (Interval(split=Target(Kind.TIME, 60.0)),))
    assert build().intervals == JUST_ROW.intervals


# ---------------------------------------------------------------------- rowing a plan


def rowing(t, start_t, start_strokes, start_distance, strokes, step_m=10.0):
    """Strokes of `step_m` every 2.5 s, starting after (start_t, start_strokes, start_distance)."""
    out = []
    for i in range(1, strokes + 1):
        out.append(m(start_t + 2.5 * i, start_strokes + i, start_distance + step_m * i))
    return out


def test_intervals_with_a_rest():
    t = Pm5Tracker(wall_clock=lambda: WHEN, min_strokes=1)
    t.update(m(0.0, 0, 0.0, SessionState.WAITING))
    plan = Plan(
        pm5.WORKOUTTYPE_VARIABLE_INTERVAL,
        (Interval(Target(Kind.DISTANCE, 100), rest_s=30.0), Interval(Target(Kind.DISTANCE, 100))),
    )
    assert t.program(plan) == []
    out = []
    for metrics in rowing(0, 0.0, 0, 0.0, 10):
        out += t.update(metrics)
    assert t.phase is Phase.REST
    assert Char.SPLIT_DATA not in [x.char for x in out]  # a PM5 reports it when the rest ends
    t.update(m(40.0, 10, 100.0, SessionState.PAUSED))
    general = t.general_status().direct
    assert u(general, 3, 3) == 1000 and general[7] == pm5.INTERVALTYPE_REST
    assert general[8] == WorkoutState.INTERVAL_REST
    assert u(t.additional_status().direct, 13, 3) == 1500  # 15 s of rest left, 0.01 s
    assert t.update(m(45.0, 12, 120.0)) == []  # strokes in the rest do not count

    over = t.update(m(56.0, 12, 120.0, SessionState.PAUSED))
    chars = [x.char for x in over]
    assert chars[:2] == [Char.STROKE_DATA, Char.ADDITIONAL_STROKE_DATA]
    split = next(x.direct for x in over if x.char is Char.SPLIT_DATA)
    assert u(split, 3, 3) == 1000 and u(split, 12, 2) == 30 and split[17] == 1  # 100 m, 30 s rest, #1
    general = t.general_status().direct
    assert u(general, 3, 3) == 0 and general[8] == WorkoutState.INTERVAL_WORK_DISTANCE

    end = []
    for metrics in rowing(0, 60.0, 12, 120.0, 10):
        end += t.update(metrics)
    chars = [x.char for x in end]
    assert Char.WORKOUT_SUMMARY in chars and t.phase is Phase.ENDED
    split = next(x.direct for x in end if x.char is Char.SPLIT_DATA)
    assert u(split, 3, 3) == 1000 and split[17] == 3
    summary = next(x.direct for x in end if x.char is Char.WORKOUT_SUMMARY)
    assert u(summary, 7, 3) == 2000 and summary[17] == pm5.WORKOUTTYPE_VARIABLE_INTERVAL
    additional = next(x.direct for x in end if x.char is Char.ADDITIONAL_WORKOUT_SUMMARY)
    assert u(additional, 15, 2) == 30 and additional[7] == 2  # total rest (s), intervals
    assert t.general_status().direct[8] == WorkoutState.WORKOUT_END


def test_splits_within_a_distance_interval():
    t = Pm5Tracker(wall_clock=lambda: WHEN, min_strokes=1)
    t.update(m(0.0, 0, 0.0, SessionState.WAITING))
    t.program(Plan(3, (Interval(Target(Kind.DISTANCE, 500), split=Target(Kind.DISTANCE, 100)),)))
    out = []
    for metrics in rowing(0, 0.0, 0, 0.0, 50):
        out += t.update(metrics)
    splits = [x.direct for x in out if x.char is Char.SPLIT_DATA]
    assert [s[17] for s in splits] == [1, 2, 3, 4, 5]
    assert all(u(s, 9, 3) == 100 for s in splits)  # each split 100 m
    assert u(splits[-1], 3, 3) == 5000  # the interval's distance at the last split
    general = t.general_status().direct
    assert general[6] == 3 and u(general, 14, 3) == 500 and general[17] == pm5.DURATION_DISTANCE
    # after a programmed workout, rowing on starts nothing until a pause
    t.update(m(130.0, 51, 510.0))
    assert t.phase is Phase.ENDED
    t.update(m(150.0, 51, 510.0, SessionState.PAUSED))
    t.update(m(160.0, 52, 520.0))
    assert t.phase is Phase.WORK and t.plan is JUST_ROW


def test_a_time_interval_and_projections():
    t = Pm5Tracker(wall_clock=lambda: WHEN, min_strokes=1)
    t.update(m(0.0, 0, 0.0, SessionState.WAITING))
    t.program(Plan(4, (Interval(Target(Kind.TIME, 60.0)),)))
    t.update(m(2.5, 1, 10.0))
    t.update(m(20.0, 8, 80.0))
    stroke = t.additional_stroke_data().direct
    assert u(stroke, 9, 3) == 60  # projected work time
    assert u(stroke, 12, 3) == 80 + 40 * 4  # projected distance at the speed so far
    out = t.update(m(62.5, 25, 250.0))
    assert Char.WORKOUT_SUMMARY in [x.char for x in out]
    summary = next(x.direct for x in out if x.char is Char.WORKOUT_SUMMARY)
    assert u(summary, 4, 3) == 6000  # clamped to the 60 s target


def test_terminate_ends_the_workout_and_calories_come_from_power():
    t = Pm5Tracker(wall_clock=lambda: WHEN, min_strokes=1)
    t.update(m(0.0, 0, 0.0, SessionState.WAITING))
    for metrics in rowing(0, 0.0, 0, 0.0, 40):
        t.update(metrics)
    kcal = u(t.additional_status_2().direct, 6, 2)
    assert kcal == round(kcal_per_hour(200) * 97.5 / 3600)  # rowing from the first stroke
    out = t.terminate()
    assert Char.WORKOUT_SUMMARY in [x.char for x in out]
    assert t.phase is Phase.ENDED and t.plan is JUST_ROW


def test_after_terminate_rowing_on_starts_a_new_just_row():
    """EXR terminates when it connects; connected while rowing, the PM5 stayed at the end of the
    workout until a pause (16 December 2026)."""
    t = Pm5Tracker(wall_clock=lambda: WHEN, min_strokes=1)
    t.update(m(0.0, 0, 0.0, SessionState.WAITING))
    for metrics in rowing(0, 0.0, 0, 0.0, 40):
        t.update(metrics)
    t.terminate()
    assert t.phase is Phase.ENDED
    for metrics in rowing(0, 100.0, 40, 400.0, 4):
        t.update(metrics)
    assert t.phase is Phase.WORK
    status = t.general_status().direct
    assert u(status, 3, 3) == 400  # 40.0 m since the new workout began, in 0.1 m
    assert t.workout_values().strokes == 4


def test_csafe_frames_program_the_tracker():
    persona = Pm5Persona(wall_clock=lambda: WHEN)
    inner = (
        bytes([pm5.PM_SET_WORKOUTTYPE, 1, 2])
        + bytes([pm5.PM_SET_WORKOUTDURATION, 5])
        + duration(0x80, 2000)
        + bytes([pm5.PM_SET_SCREENSTATE, 2, pm5.SCREEN_WORKOUT, pm5.SCREEN_PREPARE_TO_ROW])
    )
    content = bytes([0x76, len(inner)]) + inner
    check = 0
    for byte in content:
        check ^= byte
    frame = bytes([0xF1]) + pm5.stuff(content + bytes([check])) + bytes([0xF2])
    handler = persona._csafe_handler()
    assert len(handler.write(frame)) == 1
    assert persona.tracker.plan == Plan(2, (Interval(Target(Kind.DISTANCE, 2000)),))
    terminate = bytes([0x76, 4, pm5.PM_SET_SCREENSTATE, 2, pm5.SCREEN_WORKOUT, pm5.SCREEN_TERMINATE])
    check = 0
    for byte in terminate:
        check ^= byte
    handler.write(bytes([0xF1]) + pm5.stuff(terminate + bytes([check])) + bytes([0xF2]))
    assert persona.tracker.plan is JUST_ROW

"""The PM5 protocol: message layouts, the workout tracker and CSAFE frames."""

import datetime as dt

from oarlink.metrics import Capabilities, Counter, Live, Metrics, SessionState
from oarlink.protocols import pm5, pm5_workout
from oarlink.protocols.pm5 import Char

WHEN = dt.datetime(2025, 3, 16, 18, 18)
CAPS = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W, Live.STROKE_LENGTH_CM}),
    stroke_phases=True,
    force_curve=True,
)


def m(t, strokes, distance, state=SessionState.ROWING, **kw):
    return Metrics(
        time=t,
        state=state,
        capabilities=CAPS,
        distance_m=distance,
        strokes=strokes,
        elapsed_s=t,
        energy_kcal=distance / 20,
        stroke_rate_spm=24.0 if state is SessionState.ROWING else 0.0,
        pace_s_per_500m=125.0 if state is SessionState.ROWING else 0.0,
        power_w=180.0 if state is SessionState.ROWING else 0.0,
        stroke_length_cm=140.0,
        heart_rate_bpm=kw.pop("hr", 130),
        **kw,
    )


def u(data, start, size):
    return int.from_bytes(data[start : start + size], "little")


def row(tracker, strokes, start_distance=100.0, start_time=10.0):
    """Waiting at start_distance (an earlier workout's totals), then `strokes` strokes."""
    out = tracker.update(m(start_time, 5, start_distance, SessionState.WAITING))
    for i in range(1, strokes + 1):
        t = start_time + 2.5 * i
        out += tracker.update(m(t - 1.5, 5 + i, start_distance + 10 * i - 10, drive_start=True))
        out += tracker.update(m(t - 0.7, 5 + i, start_distance + 10 * i, recovery_start=True))
        out += tracker.update(
            m(
                t,
                5 + i,
                start_distance + 10 * i,
                stroke_complete=True,
                force_curve_n=(100, 400, 200),
                work_j=550.0,
            )
        )
    return out


def test_uuids_and_dates():
    assert pm5.uuid(0x0031) == "CE060031-43E5-11E4-916C-0800200C9A66"
    assert pm5.c2_date(WHEN) == 0x3303  # bytes 03 33 in a PM5 trace (ORM's example)
    assert pm5.c2_time(WHEN) == 0x1212
    assert pm5.c2_date_bytes(dt.datetime(2026, 12, 11, 12, 5)) == bytes([12, 5, 1, 12, 11, 0x07, 0xEA])
    assert pm5.c2_date_bytes(dt.datetime(2026, 12, 11, 0, 5))[:3] == bytes([12, 5, 0])


def test_message_sizes_fit_one_notification():
    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
    row(t, 40)
    sizes = {msg.char: (len(msg.direct or b""), len(msg.mux or b"")) for msg in t.status()}
    sizes[Char.STROKE_DATA] = (len(t.stroke_data().direct), len(t.stroke_data().mux))
    sizes[Char.ADDITIONAL_STROKE_DATA] = (
        len(t.additional_stroke_data().direct),
        len(t.additional_stroke_data().mux),
    )
    for msg in t.workout_end():
        sizes[msg.char] = (len(msg.direct or b""), len(msg.mux or b""))
    assert sizes == {
        Char.GENERAL_STATUS: (19, 20),
        Char.ADDITIONAL_STATUS: (17, 20),
        Char.ADDITIONAL_STATUS_2: (20, 19),
        Char.ADDITIONAL_STATUS_3: (12, 13),
        Char.STROKE_DATA: (20, 19),
        Char.ADDITIONAL_STROKE_DATA: (15, 18),
        Char.WORKOUT_SUMMARY: (20, 19),
        Char.ADDITIONAL_WORKOUT_SUMMARY: (19, 19),
        Char.ADDITIONAL_WORKOUT_SUMMARY_2: (0, 11),
        Char.LOGGED_WORKOUT: (15, 16),
    }
    for msg in t.status():
        assert msg.mux[0] == msg.char


def test_a_workout_counts_from_its_first_stroke():
    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
    t.update(m(10.0, 5, 100.0, SessionState.WAITING))
    general = t.general_status().direct
    assert general[8] == pm5.WorkoutState.WAIT_TO_BEGIN
    assert t.additional_status_3().direct[0] == pm5.OperationalState.READY

    row(t, 40)
    general = t.general_status().direct
    assert u(general, 3, 3) == 4000  # 400 m in 0.1 m, not the 500 m total
    assert u(general, 0, 3) == 10000  # 100 s
    assert (general[6], general[7]) == (pm5.WORKOUTTYPE_JUSTROW_NOSPLITS, pm5.INTERVALTYPE_NONE)
    assert general[8] == pm5.WorkoutState.WORKOUT_ROW and general[9] == pm5.RowingState.ACTIVE
    status = t.additional_status().direct
    assert (u(status, 3, 2), status[5], status[6], u(status, 7, 2)) == (4000, 24, 130, 12500)
    stroke = t.stroke_data().direct
    assert stroke[6] == 140  # drive length, 0.01 m
    assert stroke[7] == 80  # drive 0.8 s
    assert u(stroke, 8, 2) == 170  # recovery 1.7 s
    assert u(stroke, 10, 2) == 1000  # 10 m per stroke
    assert u(stroke, 12, 2) == round(400 * pm5.LBS_PER_N * 10)  # peak force, 0.1 lbs
    assert u(stroke, 16, 2) == 5500 and u(stroke, 18, 2) == 40  # work, strokes


def test_stroke_messages_follow_the_phases():
    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
    out = row(t, 3)
    chars = [msg.char for msg in out]
    # per stroke: drive start -> stroke data; recovery start -> stroke data + additional
    assert chars == [Char.STROKE_DATA, Char.STROKE_DATA, Char.ADDITIONAL_STROKE_DATA] * 3
    assert t.force_curve_due(m(20.0, 8, 130.0, stroke_complete=True, force_curve_n=(1, 2))) == (1, 2)


def test_stroke_messages_without_the_flags_the_source_promised():
    """19 Dec 2026: a live SmartRow sent no drive flags, so EXR (which reads 0x0036) never moved."""
    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
    out = t.update(m(10.0, 5, 100.0, SessionState.WAITING))
    for i in range(1, 4):
        out += t.update(m(10.0 + 2.5 * i, 5 + i, 100.0 + 10 * i))
    chars = [msg.char for msg in out]
    assert chars == [Char.STROKE_DATA, Char.ADDITIONAL_STROKE_DATA] * 3


def test_the_workout_ends_after_a_long_pause_with_a_summary():
    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN, end_after_s=120)
    row(t, 40)
    assert t.update(m(200.0, 45, 500.0, SessionState.PAUSED)) == []
    out = t.update(m(231.0, 45, 500.0, SessionState.PAUSED))
    assert [msg.char for msg in out] == [
        Char.SPLIT_DATA,
        Char.ADDITIONAL_SPLIT_DATA,
        Char.WORKOUT_SUMMARY,
        Char.ADDITIONAL_WORKOUT_SUMMARY,
        Char.ADDITIONAL_WORKOUT_SUMMARY_2,
        Char.LOGGED_WORKOUT,
    ]
    summary = out[2].direct
    assert (u(summary, 0, 2), u(summary, 2, 2)) == (0x3303, 0x1212)
    assert u(summary, 4, 3) == 22100 and u(summary, 7, 3) == 4000
    assert summary[10] == round(40 * 60 / 221)  # average stroke rate over the workout
    assert summary[11:15] == bytes([130, 130, 130, 130])
    assert u(summary, 18, 2) == round(500 * 221 / 400 * 10)  # average pace in 0.1 s
    assert t.general_status().direct[8] == pm5.WorkoutState.WORKOUT_END
    assert t.additional_status_3().direct[0] == pm5.OperationalState.IDLE
    assert t.update(m(240.0, 45, 500.0, SessionState.PAUSED)) == []  # only once

    # rowing again starts a new workout from 0
    t.update(m(250.0, 46, 510.0))
    assert u(t.general_status().direct, 3, 3) == 100


def test_a_reset_ends_the_workout_and_a_few_pulls_are_no_workout():
    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
    row(t, 40)
    out = t.update(m(120.0, 0, 0.0, SessionState.WAITING))
    assert out[2].char == Char.WORKOUT_SUMMARY and u(out[2].direct, 7, 3) == 4000
    assert t.general_status().direct[8] == pm5.WorkoutState.WAIT_TO_BEGIN

    t = pm5_workout.Pm5Tracker(wall_clock=lambda: WHEN)
    row(t, 5)
    assert t.update(m(500.0, 10, 150.0, SessionState.PAUSED)) == []
    assert t.general_status().direct[8] == pm5.WorkoutState.WAIT_TO_BEGIN


def test_force_curve_chunks():
    force = tuple(range(1, 21))
    direct = pm5.force_curve(force, multiplexed=False)
    assert [len(c) for c in direct] == [20, 20, 6]
    assert [c[:2] for c in direct] == [bytes([0x39, 0]), bytes([0x39, 1]), bytes([0x32, 2])]
    mux = pm5.force_curve(force, multiplexed=True)
    assert all(c[0] == Char.FORCE_CURVE and len(c) <= 20 for c in mux)
    assert [c[1] for c in mux] == [0x38, 0x38, 0x34]
    assert len(pm5.force_curve(tuple(range(500)), multiplexed=False)) == 15
    assert pm5.force_curve((), multiplexed=False) == []


def frame(content, extended=False):
    body = bytes(content) + bytes([pm5._checksum(bytes(content))])
    if extended:
        return bytes([0xF0]) + pm5.stuff(bytes([0xFD, 0x00]) + body) + bytes([0xF2])
    return bytes([0xF1]) + pm5.stuff(body) + bytes([0xF2])


def test_stuffing_round_trip():
    data = bytes([0x01, 0xF0, 0xF1, 0xF2, 0xF3, 0x7F])
    assert pm5.stuff(data) == bytes([0x01, 0xF3, 0, 0xF3, 1, 0xF3, 2, 0xF3, 3, 0x7F])
    assert pm5.unstuff(pm5.stuff(data)) == data


def test_csafe_answers_in_pieces_and_with_wrapper():
    h = pm5.CsafeHandler(wall_clock=lambda: dt.datetime(2026, 12, 11, 14, 30))
    request = frame([0x7E, 0x01, 0x85])  # GETPMCFG { GET_DATETIME }
    assert h.write(request[:2]) == []
    (answer,) = h.write(request[2:])
    body = pm5.unstuff(answer[1:-1])
    assert body[0] == 0x01  # first answer: toggle 0, ready
    assert body[1:4] == bytes([0x7E, 9, 0x85]) and body[4] == 7
    assert body[5:12] == bytes([2, 30, 1, 12, 11, 0x07, 0xEA])

    (second,) = h.write(frame([0x76, 0x03, 0x13, 0x01, 0x01]))  # SETPMCFG { SET_SCREENSTATE }
    body = pm5.unstuff(second[1:-1])
    assert body[0] == 0x81  # toggled
    assert body[1:4] == bytes([0x76, 1, 0x13])


def test_csafe_extended_frames_swap_addresses_and_bad_frames_are_ignored():
    h = pm5.CsafeHandler()
    (answer,) = h.write(frame([0x91], extended=True))  # GETVERSION
    assert answer[0] == 0xF0 and pm5.unstuff(answer[1:3]) == bytes([0x00, 0xFD])
    bad = bytearray(frame([0x91]))
    bad[-2] ^= 0x01
    assert h.write(bytes(bad)) == []
    assert h.write(b"\x01\x02") == []  # noise outside a frame


def test_heart_rate_an_app_writes():
    bluetooth = bytes([0, 0x10, 0x00, 0x20, 0x03, 151, 0, 0x06]) + bytes(8)
    assert pm5.parse_heart_rate(bluetooth) == 151
    no_contact = bytes([0, 0, 0, 0, 0, 151, 0, 0x04])
    assert pm5.parse_heart_rate(no_contact) is None
    assert pm5.parse_heart_rate(bytes([0, 0, 0, 0, 0, 98, 0])) == 98  # no flags byte
    assert pm5.parse_heart_rate(bytes([1, 0x34, 0x12, 9, 133, 0])) == 133  # ANT+
    assert pm5.parse_heart_rate(bytes([1, 0, 0, 0, 0])) is None  # no beat
    assert pm5.parse_heart_rate(bytes([2, 0, 0, 0, 0, 120, 0])) is None  # unknown strap
    assert pm5.parse_heart_rate(b"") is None

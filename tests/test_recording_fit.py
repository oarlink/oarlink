"""Sessions saved by the recorder, and their FIT files read back with Garmin's own SDK."""

import asyncio
import json

import pytest

from oarlink import fit, recording
from oarlink.metrics import Capabilities, Metrics, SessionState
from oarlink.recording import Recorder


def m(t, strokes, distance, state=SessionState.ROWING, **kw):
    return Metrics(
        time=t,
        state=state,
        capabilities=Capabilities(),
        distance_m=distance,
        strokes=strokes,
        energy_kcal=strokes * 0.5,
        stroke_rate_spm=kw.get("spm", 24.0),
        power_w=kw.get("power", 150.0),
        pace_s_per_500m=kw.get("pace", 120.0),
        heart_rate_bpm=kw.get("hr", 140),
        stroke_complete=kw.get("stroke_complete", False),
        force_curve_n=kw.get("force", ()),
    )


class Clock:
    def __init__(self):
        self.t = 1_765_000_000.0

    def __call__(self):
        return self.t


def row(rec, clock, strokes, start_t=0.0, start_strokes=0, start_d=0.0, gap=2.5):
    t = start_t
    for n in range(1, strokes + 1):
        t += gap
        clock.t += gap
        rec.update(m(t, start_strokes + n, start_d + n * 10.0))
        rec.update(m(t, start_strokes + n, start_d + n * 10.0, stroke_complete=True, force=(1, 5, 9, 4)))
    return t


def test_a_session_is_saved_complete_after_the_pause(tmp_path):
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, source_name=lambda: "SmartRow", on_saved=saved.append, wall_clock=clock)
    rec.update(m(0.0, 0, 0.0, SessionState.WAITING))
    t = row(rec, clock, 40)
    assert rec.id is not None and saved == []
    rec.update(m(t + 121, 40, 400.0, SessionState.PAUSED))
    assert rec.id is None and saved == [rec.last_saved]
    data = recording.read(tmp_path, saved[0])
    assert data["complete"] and data["source"] == "SmartRow"
    assert data["totals"]["strokes"] == 40 and data["totals"]["distance_m"] == 400.0
    assert data["totals"]["kcal"] == 20 and data["totals"]["max_heart_rate"] == 140
    assert data["rows"][0][:3] == [0.0, 10.0, 1] and data["force_curves"]["0"] == [1, 5, 9, 4]
    assert oct((tmp_path / f"{saved[0]}.json").stat().st_mode)[-3:] in ("600", "666")  # 666: Windows


def test_short_rows_are_not_kept_and_a_reset_starts_a_new_session(tmp_path):
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    rec.update(m(0.0, 0, 0.0))
    t = row(rec, clock, 10)
    rec.update(m(t + 200, 10, 100.0))
    assert saved == [] and recording.list_ids(tmp_path) == []
    # 35 strokes, an app's reset (totals to 0), 31 more: two sessions.
    t = row(rec, clock, 35, start_t=t + 200, start_strokes=10, start_d=100.0)
    rec.update(m(t, 0, 0.0, SessionState.WAITING))
    row(rec, clock, 31, start_t=t)
    asyncio.run(rec.stop())
    assert len(saved) == 2 and saved[0] != saved[1]
    first, second = (recording.read(tmp_path, s) for s in saved)
    assert first["totals"]["strokes"] == 35 and first["totals"]["distance_m"] == 350.0
    assert second["totals"]["strokes"] == 31


def test_session_ids_have_seconds_and_never_collide(tmp_path):
    clock = Clock()
    rec = Recorder(tmp_path, wall_clock=clock, min_strokes=1)
    a = rec._new_id(clock.t)
    (tmp_path / f"{a}.json").write_text("{}")
    b = rec._new_id(clock.t)
    assert recording.ID_PATTERN.match(a) and len(a) == 17 and b == f"{a}-2"
    with pytest.raises(ValueError):
        recording.session_path(tmp_path, "../etc/passwd")


def test_crc():
    assert fit.crc(b"123456789") == 0xBB3D  # CRC-16/ARC, which FIT's is


def test_fit_file_reads_back_with_garmins_sdk(tmp_path):
    sdk = pytest.importorskip("garmin_fit_sdk")
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    rec.update(m(0.0, 0, 0.0))
    row(rec, clock, 40)
    asyncio.run(rec.stop())
    record = recording.read(tmp_path, saved[0])
    data = fit.build(record)

    stream = sdk.Stream.from_byte_array(bytearray(data))
    decoder = sdk.Decoder(stream)
    assert decoder.is_fit() and decoder.check_integrity()
    messages, errors = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(data))).read()
    assert errors == []
    records = messages["record_mesgs"]
    assert len(records) == 40
    assert records[-1]["distance"] == pytest.approx(400.0)
    assert records[0]["speed"] == pytest.approx(500 / 120, abs=0.001)
    assert records[0]["heart_rate"] == 140 and records[0]["cadence"] == 24 and records[0]["power"] == 150
    (session,) = messages["session_mesgs"]
    assert session["sport"] == "rowing" and session["sub_sport"] == "indoor_rowing"
    assert session["total_distance"] == pytest.approx(400.0) and session["total_cycles"] == 40
    assert session["total_elapsed_time"] == pytest.approx(97.5) and session["total_calories"] == 20
    assert session["avg_power"] == 150 and session["max_heart_rate"] == 140
    assert len(messages["lap_mesgs"]) == 1 and messages["activity_mesgs"][0]["num_sessions"] == 1
    assert messages["file_id_mesgs"][0]["type"] == "activity"
    json.dumps(record)  # the record stays plain JSON
    record["source"] = "Concept2 PM (USB)"
    messages, _ = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(fit.build(record)))).read()
    assert messages["file_id_mesgs"][0]["manufacturer"] == "concept2"


def test_laps_per_effort_and_rowing_data_standard_fields():
    sdk = pytest.importorskip("garmin_fit_sdk")
    force = [0, 100, 300, 500, 600, 550, 400, 200, 50] + [0] * 15
    rows = [
        [n * 2.5, n * 10.0, n, 24.0, 200 if 40 <= n < 60 else 120, 120.0, 140, 118.0] for n in range(1, 101)
    ]
    record = {
        "id": "2026-12-11T180000",
        "started_at": 1_765_000_000.0,
        "ended_at": 1_765_000_250.0,
        "columns": recording.COLUMNS,
        "rows": rows,
        "totals": {"distance_m": 1000.0, "strokes": 100, "kcal": 30},
        "force_curves": {str(n): force for n in range(100)},
        "coach": {
            "intervals": [{"index": 1, "started_at_s": 100.0, "duration_s": 50.0, "intensity": "Challenging"}]
        },
    }
    messages, errors = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(fit.build(record)))).read()
    assert errors == []
    laps = messages["lap_mesgs"]
    assert [lap["intensity"] for lap in laps] == ["warmup", "interval", "cooldown"]
    assert [lap["total_elapsed_time"] for lap in laps] == [100.0, 50.0, 100.0]
    assert sum(lap["total_distance"] for lap in laps) == pytest.approx(1000.0)
    assert laps[1]["avg_power"] == 200 and laps[1]["total_cycles"] == 20
    # The SDK gives developer fields by their description's key, unscaled.
    described = {d["key"]: d for d in messages["field_description_mesgs"]}

    def dev(message):
        out = {}
        for key, raw in message["developer_fields"].items():
            d = described[key]
            scale = d.get("scale") or 1
            out[d["field_name"]] = [v / scale for v in raw] if isinstance(raw, list) else raw / scale
        return out

    (session,) = messages["session_mesgs"]
    assert session["num_laps"] == 3 and dev(session) == {"RecordingStrategy": 1}
    r = messages["record_mesgs"][5]
    assert r["cadence256"] == 24.0 and r["cycle_length16"] == pytest.approx(10.0)
    fields = dev(r)
    assert fields["DriveLength"] == 1180 and fields["PeakDriveForce"] == 600
    assert fields["InstrokePointCount"] == 9 and fields["InstrokeAbscissaType"] == 2
    assert fields["HandleForceCurve"] == force  # catch to finish, then zeros
    assert fields["StrokeWork"] == 300  # 120 W for 2.5 s


def test_tcx_has_the_coachs_laps():
    import xml.etree.ElementTree as ET

    from oarlink import tcxfile

    rows = [
        [n * 2.5, n * 10.0, n, 24.0, 200 if 40 <= n < 60 else 120, 120.0, 140, 118.0] for n in range(1, 101)
    ]
    record = {
        "started_at": 1_765_000_000.0,
        "columns": recording.COLUMNS,
        "rows": rows,
        "coach": {"intervals": [{"index": 1, "started_at_s": 100.0, "duration_s": 50.0, "intensity": "Max"}]},
    }
    root = ET.fromstring(tcxfile.build(record))
    ns = {"t": tcxfile.NS}
    laps = root.findall(".//t:Lap", ns)
    assert [lap.find("t:Intensity", ns).text for lap in laps] == ["Resting", "Active", "Resting"]
    assert len(root.findall(".//t:Trackpoint", ns)) == 100
    assert root.find(".//t:Trackpoint/t:Cadence", ns).text == "24"


def test_rr_intervals_from_a_bluetooth_strap_go_into_the_fit_file_as_hrv(tmp_path):
    sdk = pytest.importorskip("garmin_fit_sdk")
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    rec.add_rr((0.8,))  # before the session: not kept
    rec.update(m(0.0, 0, 0.0))
    rec.update(m(2.5, 1, 10.0))
    rec.add_rr((0.81, 0.812))
    rec.add_rr((0.05, 0.79, 4.0))  # outside 0.2-3 s: an artefact, left out
    row(rec, clock, 30, start_t=2.5, start_strokes=1, start_d=10.0)
    rec.add_rr((0.7804,))
    asyncio.run(rec.stop())
    record = recording.read(tmp_path, saved[0])
    assert record["rr_s"] == [0.81, 0.812, 0.79, 0.78]
    messages, errors = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(fit.build(record)))).read()
    assert errors == []
    times = [t for msg in messages["hrv_mesgs"] for t in msg["time"] if t is not None]
    assert times == pytest.approx([0.81, 0.812, 0.79, 0.78])
    assert len(messages["hrv_mesgs"]) == 1


def test_no_hrv_without_rr_intervals(tmp_path):
    sdk = pytest.importorskip("garmin_fit_sdk")
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    rec.update(m(0.0, 0, 0.0))
    row(rec, clock, 30)
    asyncio.run(rec.stop())
    record = recording.read(tmp_path, saved[0])
    assert "rr_s" not in record
    messages, _ = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(fit.build(record)))).read()
    assert "hrv_mesgs" not in messages or messages["hrv_mesgs"] == []


def test_drive_and_recovery_times_from_the_drive_flag_reach_the_fit_file(tmp_path):
    # After SmartRowBridge 727622d: the flag plus the coach's catch lag, not the raw flag
    from test_coach import Rower

    from oarlink import fit, rhythm

    rec = recording.Recorder(tmp_path, wall_clock=lambda: 1_800_000_000.0 + r.t)
    r = Rower(rec)
    r.row(40, 150, spm=24.0)
    session_id = rec.finish()
    record = recording.read(tmp_path, session_id)
    times = record["stroke_times"]
    assert len(times) >= 30  # every stroke after the first (which has no finish before it)
    drive, recovery = times["10"]
    flag = 2.5 / 3  # the Rower's flag: on for a third of the 2.5 s stroke
    assert drive == pytest.approx(rhythm.drive_from_flag(flag, 24.0), abs=0.01)
    assert drive + recovery == pytest.approx(2.5, abs=0.01)
    stroke = fit.strokes(record)[10]
    fields = fit._stroke_fields(stroke)
    assert fields[1] == round(drive * 1000) and fields[3] == round(recovery * 1000)
    assert fit.build(record)  # the activity file is still written


def test_a_smartrows_figures_of_one_row_are_of_one_stroke():
    """It counts at the catch and gives a stroke's power after its finish (23 Dec 2026): the curve
    saved with a row belongs to the next one."""
    from oarlink import fit

    record = {
        "source": "smartrow (chosen automatically)",
        "columns": recording.COLUMNS,
        "rows": [[3.5 * n, 13.0 * n, n + 1, 18.0, 100 + n, 125.0, 130, 140.0] for n in range(4)],
        "force_curves": {"0": [0, 10, 0], "1": [0, 20, 0], "2": [0, 30, 0], "3": [0, 40, 0]},
        "stroke_times": {"1": [1.1, 2.3]},
    }
    rows = fit.whole_strokes(record)
    assert [r["force_n"][:3] if r.get("force_n") else None for r in rows] == [
        None,
        [0, 10, 0],
        [0, 20, 0],
        [0, 30, 0],
    ]
    assert "drive_s" not in rows[1] and rows[2]["drive_s"] == 1.1 and "drive_s" not in rows[3]
    assert rows[2]["cycle_m"] == pytest.approx(4.0 * 60 / 18)  # 2:05 is 4 m/s, over the stroke's own time
    assert [r["power_w"] for r in rows] == [100, 101, 102, 103]
    from oarlink import session_views

    shown = session_views.strokes(
        record
    )  # the session's page, Claude's report and MCP: the same (25 Dec 2026)
    assert shown[2]["power_w"] == 102 and shown[2]["force_n"][:3] == [0, 20, 0]
    other = fit.whole_strokes({**record, "source": "Concept2 PM5"})
    assert other[1]["force_n"][:3] == [0, 20, 0] and "cycle_m" not in other[1]


def test_the_drives_times_of_a_pulley_that_counts_during_the_drive(tmp_path):
    from oarlink.metrics import Capabilities, Metrics, SessionState

    def send(t, n, **what):
        rec.update(Metrics(time=t, state=SessionState.ROWING, capabilities=Capabilities(), strokes=n,
                           distance_m=n * 10.0, stroke_rate_spm=20.0, **what))  # fmt: skip

    rec = recording.Recorder(tmp_path, wall_clock=lambda: 1_800_000_000.0)
    for n in range(1, 41):  # as the V3 capture: drive on, count, drive off, curve
        send(n * 3.0, n - 1, drive_start=True)
        send(n * 3.0 + 0.2, n)
        send(n * 3.0 + 1.0, n, recovery_start=True)
        send(n * 3.0 + 1.5, n, stroke_complete=True, force_curve_n=(0, 9, 0))
    times = recording.read(tmp_path, rec.finish())["stroke_times"]
    assert len(times) == 39 and sum(times["5"]) == pytest.approx(3.0)


def test_a_source_without_a_drive_flag_has_no_stroke_times(tmp_path):
    from oarlink.metrics import Capabilities, Metrics, SessionState

    rec = recording.Recorder(tmp_path, wall_clock=lambda: 1_800_000_000.0)
    for n in range(1, 41):  # an S4 or FTMS rower: strokes, no drive flag
        rec.update(
            Metrics(
                time=n * 2.5,
                state=SessionState.ROWING,
                capabilities=Capabilities(),
                strokes=n,
                distance_m=n * 10.0,
                stroke_complete=True,
            )
        )
    record = recording.read(tmp_path, rec.finish())
    assert "stroke_times" not in record
    assert 1 not in fit_fields(record)


def fit_fields(record):
    from oarlink import fit

    return fit._stroke_fields(fit.strokes(record)[5])


def test_a_session_cut_off_by_a_power_loss_is_finished_at_the_next_start(tmp_path):
    """19 Dec 2026: the plug pulled mid-session; the session stayed incomplete and was not uploaded."""
    clock = Clock()
    rec = Recorder(tmp_path, wall_clock=clock, refresh_s=10)
    rec.update(m(0.0, 0, 0.0, SessionState.WAITING))
    row(rec, clock, 60)  # saved now and then, never closed: the power goes
    (session_id,) = recording.list_ids(tmp_path)
    assert not recording.read(tmp_path, session_id)["complete"]

    saved = []
    again = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    asyncio.run(again.start())
    data = recording.read(tmp_path, session_id)
    assert saved == [session_id] and data["complete"] and data["interrupted"]
    asyncio.run(Recorder(tmp_path, on_saved=saved.append, wall_clock=clock).start())
    assert saved == [session_id]  # once


def test_a_readings_file_cut_off_by_a_power_loss_loses_its_nul_bytes(tmp_path):
    """19 Dec 2026: the seat file of the cut-off session ended in 2794 NUL bytes."""
    clock = Clock()
    rec = Recorder(tmp_path, wall_clock=clock, refresh_s=10)
    rec.update(m(0.0, 0, 0.0, SessionState.WAITING))
    row(rec, clock, 60)
    (session_id,) = recording.list_ids(tmp_path)
    seat = tmp_path / f"{session_id}.seat.csv"
    seat.write_bytes(b"t,cm,strength\n0.000,40,900\n0.010,41,9" + b"\0" * 2794)
    handle = tmp_path / f"{session_id}.handle.csv"
    handle.write_bytes(b"t,ax,ay,az\n0.000,1,2,3\n")

    asyncio.run(Recorder(tmp_path, wall_clock=clock).start())
    assert seat.read_bytes() == b"t,cm,strength\n0.000,40,900\n"
    assert handle.read_bytes() == b"t,ax,ay,az\n0.000,1,2,3\n"  # untouched


def test_trim_cut_off_leaves_a_whole_file_alone(tmp_path):
    path = tmp_path / "x.seat.csv"
    assert not recording.trim_cut_off(path)  # missing
    path.write_bytes(b"t,cm,strength\n")
    assert not recording.trim_cut_off(path)


def test_time_stands_still_while_the_rower_pauses(tmp_path):
    """David, 20 Dec 2026: TIME on the page went on during a pause; it should stand still."""
    clock = Clock()
    rec = Recorder(tmp_path, wall_clock=clock)
    rec.update(m(0.0, 0, 0.0, SessionState.WAITING))
    t = row(rec, clock, 10)  # 25 s
    rowed = rec.so_far()[0]
    clock.t += 30
    rec.update(m(t + 30, 10, 100.0, SessionState.PAUSED))
    clock.t += 30
    rec.update(m(t + 60, 10, 100.0, SessionState.PAUSED))
    assert rec.so_far()[0] == rowed  # paused since the last stroke: no time added
    clock.t += 15  # still paused, no update yet
    assert rec.so_far()[0] == rowed
    row(rec, clock, 4, start_t=t + 75, start_strokes=10, start_d=100.0)  # first stroke back, then 3 x 2.5 s
    assert rec.so_far()[0] == rowed + 7.5  # counted from the first stroke back, as from the first stroke


def test_fit_names_the_real_rower_maker():
    """As PiRowFlo 1f8e73c: the rower's maker in file_id when Oarlink knows it."""
    m = fit.manufacturer_for
    assert m("SmartRow") == m("WaterRower S4") == fit.MANUFACTURER_WATERROWER
    assert m("Concept2 PM5") == m("Concept2 PM (USB)") == m("flywheel sensor (Concept2_RowErg)") == 40
    assert m("FTMS rower") == m("Domyos") == m("") == fit.MANUFACTURER_DEVELOPMENT


def test_only_a_session_id_becomes_a_path(tmp_path):
    """CodeQL (21 Dec 2026): a session id from the web page never leaves the sessions folder."""
    import pytest

    from oarlink.claude_report import report_path

    assert recording.session_path(tmp_path, "2026-12-21T090000").parent == tmp_path
    for bad in ("../etc/passwd", "2026-12-21T090000\n", "2026-12-21T090000/../../x"):
        with pytest.raises(ValueError):
            recording.session_path(tmp_path, bad)
        with pytest.raises(ValueError):
            report_path(tmp_path, bad)


# ------------------------------------------------------------------ code review, 23 Dec 2026


@pytest.mark.parametrize("jump", [7200.0, -600.0])
def test_the_pi_getting_the_time_during_a_row_leaves_the_row_as_it_was(tmp_path, jump):
    """No clock chip: the Pi can get the time from the network after rowing began. Two hours on made
    a row of 24 s one of two hours; ten minutes back gave negative times."""
    clock, saved = Clock(), []
    before = clock.t
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock, clock=lambda: clock.t)
    rec.update(m(0.0, 0, 0.0))
    t = row(rec, clock, 20)
    clock.t += jump
    t = row(rec, clock, 20, start_t=t, start_strokes=20, start_d=200.0)
    asyncio.run(rec.stop())
    data = recording.read(tmp_path, saved[0])
    times = [r[0] for r in data["rows"]]
    assert times == [round(n * 2.5, 1) for n in range(40)]
    assert data["totals"]["elapsed_s"] == pytest.approx(97.5, abs=1)
    assert data["started_at"] == pytest.approx(before + jump + 2.5, abs=1)  # the date as it really was
    assert data["ended_at"] == pytest.approx(clock.t, abs=3)


def test_time_on_the_page_goes_on_between_messages_whatever_the_wall_clock_does(tmp_path):
    clock, now = Clock(), [0.0]
    rec = Recorder(tmp_path, wall_clock=clock, clock=lambda: now[0])
    rec.update(m(0.0, 0, 0.0))
    row(rec, clock, 3)
    before = rec.so_far()[0]
    clock.t += 7200
    now[0] += 1.0
    assert rec.so_far()[0] == pytest.approx(before + 1.0)


def slow_writes(monkeypatch, gate):
    """write_json that waits for the gate while rowing goes on; what it wrote, in order."""
    written, real = [], recording.write_json

    def write(path, data):
        if not data.get("complete") and not data.get("discarded"):
            assert gate.wait(5)
        written.append((data["totals"]["strokes"], data.get("complete")))
        real(path, data)

    monkeypatch.setattr(recording, "write_json", write)
    return written


def test_a_save_while_rowing_runs_beside_the_strokes(tmp_path, monkeypatch):
    """It took 0.4 to 0.8 s every minute on a Pi 3B, on the loop that carries Bluetooth."""
    import threading

    gate = threading.Event()
    written = slow_writes(monkeypatch, gate)
    clock = Clock()

    async def go():
        rec = Recorder(tmp_path, wall_clock=clock, refresh_s=10, clock=lambda: clock.t)
        rec.update(m(0.0, 0, 0.0))
        t = row(rec, clock, 30)
        assert rec._writing is not None and written == []  # under way, and the loop is not held up
        row(rec, clock, 5, start_t=t, start_strokes=30, start_d=300.0)
        await asyncio.sleep(0.05)
        gate.set()
        await rec._writing
        assert written == [(30, False)]  # as it was when the save began
        assert len(recording.read(tmp_path, rec.id)["rows"]) == 30 and rec.save_error is None
        await rec.stop()
        return recording.list_ids(tmp_path)

    (session_id,) = asyncio.run(go())
    data = recording.read(tmp_path, session_id)
    assert data["complete"] and len(data["rows"]) == 35


@pytest.mark.parametrize("end", ["finish", "discard"])
def test_a_save_still_under_way_never_comes_after_the_end(tmp_path, monkeypatch, end):
    """It would put the unfinished session over the complete one, or bring a discarded one back."""
    clock, held = Clock(), []

    async def go():
        rec = Recorder(tmp_path, wall_clock=clock, refresh_s=10, clock=lambda: clock.t)
        real = rec._work_out

        def late(snap, turn):  # a slow thread: only gets to its work after the session ended
            import time

            while not held:
                time.sleep(0.005)
            return real(snap, turn)

        monkeypatch.setattr(rec, "_work_out", late)
        rec.update(m(0.0, 0, 0.0))
        row(rec, clock, 35)
        task = rec._writing
        await asyncio.sleep(0.02)
        getattr(rec, end)()
        held.append(True)
        await task

    asyncio.run(go())
    ids = recording.list_ids(tmp_path)
    if end == "discard":
        assert ids == []
    else:
        assert recording.read(tmp_path, ids[0])["complete"]


def test_a_full_card_while_rowing_is_told(tmp_path, monkeypatch):
    import errno

    def full(path, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    clock = Clock()

    async def go():
        rec = Recorder(tmp_path, wall_clock=clock, refresh_s=10, clock=lambda: clock.t)
        rec.update(m(0.0, 0, 0.0))
        monkeypatch.setattr(recording, "write_json", full)
        t = row(rec, clock, 30)
        await rec._writing
        assert rec.save_error and not rec._written
        monkeypatch.undo()  # room again
        row(rec, clock, 5, start_t=t, start_strokes=30, start_d=300.0)
        await rec._writing
        assert rec.save_error is None and rec._written

    asyncio.run(go())


def test_a_rest_within_the_pause_allowed_stays_one_session(tmp_path):
    """28 Dec 2026: three minutes of rest between intervals made two sessions."""
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    rec.end_after_s = 600.0
    rec.update(m(0.0, 0, 0.0))
    t = row(rec, clock, 40)
    clock.t += 300
    rec.update(m(t + 300, 40, 400.0, SessionState.PAUSED))
    t = row(rec, clock, 20, t + 300, 40, 400.0)
    assert saved == [] and rec.so_far()[1] == 600.0
    rec.update(m(t + 601, 60, 600.0, SessionState.PAUSED))
    assert len(saved) == 1 and recording.read(tmp_path, saved[0])["totals"]["strokes"] == 60

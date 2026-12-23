"""The stroke's phases from a SmartRow that sends no drive flag (test day 6, 22 Dec 2026): the end of
the drive from the force curve's first record, the rest from the seat pod. 20 s of David's second row."""

import csv
from pathlib import Path

import pytest

from oarlink import phases, rhythm, technique
from oarlink.metrics import Sample, StrokePhase
from oarlink.outputs.coach import CoachOutput
from oarlink.protocols.smartrow import CAPABILITIES, SmartRowDecoder
from oarlink.seat_pod import PodTrack
from oarlink.session import SessionManager

DATA = Path(__file__).parent / "data"


def rows(name):
    with (DATA / name).open(encoding="ascii") as f:
        return [(float(a), b) for a, b in list(csv.reader(f))[1:]]


class Seat:
    def __init__(self):
        self.readings = []

    def add(self, t, cm):
        self.readings.append((len(self.readings), t, cm, 1000))

    def since(self, _seq, start):
        return [r for r in self.readings if r[1] >= start]


@pytest.fixture(scope="module")
def rowed():
    """Pulley and pod as they came in, in time order, through the decoder, session, track and coach."""
    seat = Seat()
    track = PodTrack(seat.add)
    out = CoachOutput(ftp_w=185)
    out.seat, out.coach.seat_window = seat, out._seat_window
    session, decoder, seen, live = SessionManager(CAPABILITIES), SmartRowDecoder(), [], []
    came = [(t + 100, 0, bytes.fromhex(h)) for t, h in rows("smartrow_no_flags_2026-12-22.csv")]
    came += [(t + 100, 1, float(g)) for t, g in rows("pod_seat_2026-12-22.csv")]
    for t, pod, value in sorted(came, key=lambda c: c[:2]):
        if pod:
            track.feed(t, value)
            continue
        for m in decoder.feed(value, t):
            metrics = session.on_sample(m) if isinstance(m, Sample) else session.on_stroke_event(m)
            if not isinstance(m, Sample):
                seen.append((m, metrics))
            out.update(metrics)
            live = rhythm.live(out.coach.stroke_log, t) or live
    return out, seen, live


def test_the_end_of_the_drive_comes_with_the_stroke_and_apps_get_no_phases(rowed):
    _, seen, _ = rowed
    assert len(seen) >= 5 and all(m.phase is StrokePhase.STROKE_COMPLETE for m, _ in seen)
    for event, metrics in seen:
        assert 0.1 < event.time - event.finish_t < 1.0 and metrics.finish_t == event.finish_t
        assert not metrics.drive_start and not metrics.recovery_start  # an emulated PM5 is unchanged


def test_drive_and_recovery_are_measured(rowed):
    out, _, live = rowed
    timed = [d for _, d in phases.rows_durations(out.coach.stroke_log)]
    assert len(timed) >= 4 and all(d["load"] is None for d in timed)
    parts = phases.medians(timed)
    assert 1.2 < parts["drive"] < 1.6 and 0.7 < parts["legs"] < 1.0
    assert abs(parts["drive"] - parts["legs"] - parts["body"]) < 0.05
    assert live["source"] == "seat" and 1.0 < live["ratio"] < 1.8
    shown = technique.live(out.coach.stroke_log, out.coach.last_time)
    assert {"rhythm", "legs_stopped"} <= set(shown["measures"])
    text = rhythm.phase_findings({"phases": parts, "spm": 19.0})
    assert text[0].startswith("Stroke parts (Easy): legs") and "load" not in " ".join(text)


def test_a_missing_stroke_is_not_bridged():
    def row(off, spm=20.0):
        return (off + 0.5, 0, 100, spm, 0, 120, (), 0.0, 0.0, 0.0, 0.0, off, off - 1.3, off - 0.5, 0.0)

    assert phases.previous_finish(row(10.0), row(13.0)) == 10.0
    assert phases.previous_finish(row(10.0), row(16.0)) is None  # two strokes' time at this rate
    assert phases.previous_finish(row(10.0), row(40.0, spm=0)) is None  # a pause


def test_a_pulley_with_the_flag_keeps_its_own_times():
    from oarlink.protocols import smartrow

    d = SmartRowDecoder()
    d.feed(b"x" + bytes([0x40, 0x40, 0x50]) + b"0" * 13, 1.0)  # no valid checksum: nothing kept
    assert d._finish_t is None
    raw = b"x" + bytes([0x40, 0x40, 0x50, 0x41, 0x49]) + b"0" * 8
    raw += f"{sum(raw) & 0xFF:02X}".encode() + b"\r"
    assert smartrow.drive_flag(raw) is True
    d.feed(raw, 1.0)
    assert d._finish_t is None  # the flag says it


def test_the_hands_stop_a_little_before_the_curve_comes():
    """Test day 7 (23 Dec 2026): a phone on the handle turned round 0.13 s before the 'x' record."""
    raw = b"x" + b"0" * 13
    d = SmartRowDecoder()
    d.feed(raw + f"{sum(raw) & 0xFF:02X}".encode() + b"\r", 10.0)
    assert d._finish_t == pytest.approx(10.0 - 0.13)

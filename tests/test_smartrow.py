from captures import SMARTROW_SNIFF2, smartrow

from oarlink.metrics import Counter, Live, Sample, SessionState, StrokeEvent, StrokePhase
from oarlink.protocols import smartrow as sr
from oarlink.session import SessionManager


def real(ascii16: str) -> bytes:
    """A notification from the V3.10 pulley in SmartRowBridge's tests (16 visible chars + CR)."""
    return ascii16.encode() + b"\r"


def test_keylock_response():
    # sum("KEYLOCK=001A2B") = 0x395 -> "95"; seed 0x1A2B * 17923 / 256 = 0x072810
    assert sr.keylock_response(b"KEYLOCK=001A2B95\r\n") == b"\r2810\r"
    assert sr.keylock_response(b"\rKEYLOCK=CBFF31C4\r") == b"\rca63\r"
    assert sr.keylock_response(b"KEYLOCK=001A2B00") == b"#"  # bad checksum: ask again


def test_force_curve_decoding():
    assert sr.decode_force(b"!$%(+.MU") == [0, 48, 64, 112, 160, 208, 704, 832]


def test_records_with_a_bad_checksum_are_dropped():
    d = sr.SmartRowDecoder()
    raw = bytearray(real("b@@ABA 54341232C"))
    raw[8] ^= 1
    assert d.feed(bytes(raw), 0) == [] and d.bad_checksums == 1


def test_curve_becomes_a_stroke_event_on_the_b_record():
    d = sr.SmartRowDecoder()
    for raw in (real("x@@AAI,18=BFIMB3"), real("y@@AAINNMLJIFB14"), real("z@@AAI>:50,'!!37")):
        assert not [m for m in d.feed(raw, 32.7) if isinstance(m, StrokeEvent)]
    out = d.feed(real("b@@ABA 54341232C"), 32.9)
    assert isinstance(out[0], Sample)
    assert out[0].live[Live.STROKE_LENGTH_CM] == 123
    (event,) = [m for m in out if isinstance(m, StrokeEvent)]
    assert event.phase is StrokePhase.STROKE_COMPLETE and event.work_j == 543.4
    assert len(event.force_curve_n) == sr.FORCE_SAMPLES and max(event.force_curve_n) == 720
    # a repeated 'b' adds nothing
    assert not [m for m in d.feed(real("b@@ABB 54341232D"), 33.4) if isinstance(m, StrokeEvent)]


def test_incomplete_curve_is_dropped():
    d = sr.SmartRowDecoder()
    d.feed(real("y@@AAINNMLJIFB14"), 0)
    d.feed(real("z@@AAI>:50,'!!37"), 0)
    assert not [m for m in d.feed(real("b@@ABA 54341232C"), 0) if isinstance(m, StrokeEvent)]


def test_capture_decodes_without_errors():
    records = list(smartrow())
    assert len(records) > 1400, SMARTROW_SNIFF2
    d = sr.SmartRowDecoder()
    for t, raw in records:
        d.feed(raw, t)
    assert d.bad_checksums == 0


def replay():
    """The 2.5-minute session (easy, hard, steady, then stop) through decoder and session."""
    d = sr.SmartRowDecoder()
    s = SessionManager(sr.CAPABILITIES)
    out = []
    for t, raw in smartrow():
        for msg in d.feed(raw, t):
            m = s.on_sample(msg) if isinstance(msg, Sample) else s.on_stroke_event(msg)
            out.append(m)
    return s, out


def at(out, t):
    return next(m for m in out if m.time >= t)


def test_replay_live_values_and_totals():
    s, out = replay()
    hard = at(out, 40.1)
    assert (hard.power_w, hard.pace_s_per_500m, hard.stroke_rate_spm) == (264, 109, 26.4)
    assert at(out, 52.9).elapsed_s == 61  # "00101" = 1:01, not 101 s
    assert at(out, 111.9).elapsed_s == 120
    last = out[-1]
    assert (last.distance_m, last.strokes) == (472, 44)
    # The pulley repeats "181 W" after the last stroke; the session has paused by then.
    assert last.state is SessionState.PAUSED and last.power_w == 0 and last.stroke_rate_spm == 0
    assert all(c.restarts == 0 and c.glitches == 0 for c in s.counters.values())


def test_replay_force_curves_and_drive_flags():
    _, out = replay()
    assert sum(m.stroke_complete for m in out) == 43
    drives = sum(m.drive_start for m in out)
    recoveries = sum(m.recovery_start for m in out)
    assert 40 <= drives <= 46 and abs(drives - recoveries) <= 1


def test_replay_reset_midway():
    d = sr.SmartRowDecoder()
    s = SessionManager(sr.CAPABILITIES)
    m = None
    for t, raw in smartrow():
        if m is not None and m.time < 60 <= t:
            s.reset(t)
            before = s.counters[Counter.DISTANCE_M].last
        for msg in d.feed(raw, t):
            m = s.on_sample(msg) if isinstance(msg, Sample) else s.on_stroke_event(msg)
    assert m is not None
    assert m.distance_m == 472 - before  # only what was rowed after the reset

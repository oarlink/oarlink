import pytest

from oarlink.metrics import Counter, Live, Sample, SessionState, StrokeEvent, StrokePhase
from oarlink.protocols import s4
from oarlink.session import SessionManager


def test_commands_end_in_crlf():
    assert s4.START == b"USB\r\n"
    assert s4.EXIT == b"EXIT\r\n"
    assert s4.read_memory(0x055, s4.Size.DOUBLE) == b"IRD055\r\n"
    assert s4.read_memory(0x8A, s4.Size.TRIPLE) == b"IRT08A\r\n"


def test_read_memory_checks_the_address():
    with pytest.raises(ValueError):
        s4.read_memory(0x1000, s4.Size.SINGLE)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (b"_WR_\r\n", s4.HardwareType()),
        ("OK", s4.Ok()),
        ("ERROR", s4.Error()),
        ("PING", s4.Ping()),
        ("SS", s4.StrokeStart()),
        ("SE", s4.StrokeEnd()),
        ("P1A", s4.Pulses(26)),
        ("IV40200", s4.ModelInfo(4, 2, 0)),
        ("IDS1A963", s4.MemoryValue(0x1A9, s4.Size.SINGLE, "63")),
        ("IDD055012C", s4.MemoryValue(0x055, s4.Size.DOUBLE, "012C")),
        ("IDT08A0003E8", s4.MemoryValue(0x08A, s4.Size.TRIPLE, "0003E8")),
        ("AIS", s4.InteractiveRequest()),
        ("AK5", s4.Keypad("5")),
        ("AKR", s4.Keypad("R")),
        ("IDD0550", s4.Unknown("IDD0550")),  # too short for a double
        ("HELLO", s4.Unknown("HELLO")),
    ],
)
def test_parse(line, expected):
    assert s4.parse(line) == expected


def test_poll_round_fits_the_spec():
    cmds = s4.poll_commands()
    assert all(len(c) <= s4.MAX_PACKET for c in cmds)
    assert cmds[0] == b"IRD055\r\n"


def feed(d, line, t=0.0):
    return d.feed(line, t)


def only_sample(out) -> Sample:
    (sample,) = out
    assert isinstance(sample, Sample)
    return sample


def test_decoder_values():
    d = s4.S4Decoder()
    assert only_sample(feed(d, "IDD055012C")).counters == {Counter.DISTANCE_M: 300}
    assert only_sample(feed(d, "IDD1400019")).counters == {Counter.STROKES: 25}
    assert only_sample(feed(d, "IDT08A0003E8")).counters == {Counter.ENERGY_KCAL: 1.0}
    assert feed(d, "IDD08800B4") == []  # power: per stroke, see below
    assert only_sample(feed(d, "IDD14A0190")).live == {Live.PACE_S_PER_500M: 125.0}  # 400 cm/s
    assert only_sample(feed(d, "IDD14A0000")).live == {Live.PACE_S_PER_500M: 0.0}
    assert only_sample(feed(d, "IDS1A918")).live == {Live.STROKE_RATE_SPM: 24}
    assert only_sample(feed(d, "IDS1A08C")).heart_rate_bpm == 140
    assert only_sample(feed(d, "IDS1A000")).heart_rate_bpm is None


def test_decoder_builds_elapsed_time_from_decimal_clock_digits():
    d = s4.S4Decoder()
    assert feed(d, "IDS1E159") == []
    assert feed(d, "IDS1E212") == []
    sample = only_sample(feed(d, "IDS1E301"))
    assert sample.counters == {Counter.ELAPSED_S: 3600 + 12 * 60 + 59}


def test_decoder_counts_errors_and_unknowns():
    d = s4.S4Decoder()
    feed(d, "ERROR")
    feed(d, "IDS3FF01")  # an address Oarlink does not poll
    feed(d, "IDS1E1AB")  # not decimal digits in the clock
    assert (d.errors, d.unknown) == (2, 1)


def test_decoder_handshake_and_stroke_phases():
    d = s4.S4Decoder()
    feed(d, "_WR_")
    feed(d, "IV40200")
    assert d.connected and d.model == s4.ModelInfo(4, 2, 0)
    (event,) = feed(d, "SS", 1.0)
    assert isinstance(event, StrokeEvent) and event.phase is StrokePhase.DRIVE_START
    (event,) = feed(d, "SE", 1.8)
    assert isinstance(event, StrokeEvent) and event.phase is StrokePhase.RECOVERY_START
    feed(d, "P1A")
    feed(d, "P02")
    assert d.pulses == 28


def test_simulated_session():
    """Polls and stroke messages as an S4 would send them, through decoder and session."""
    d = s4.S4Decoder()
    s = SessionManager(s4.CAPABILITIES)
    m = None

    def run(line, t):
        nonlocal m
        for msg in d.feed(line, t):
            m = s.on_sample(msg) if isinstance(msg, Sample) else s.on_stroke_event(msg)

    run("IDD0550000", 0.0)
    run("IDD1400000", 0.1)
    run("SS", 0.5)  # paddle moved, no stroke counted yet
    assert m is not None and m.state is SessionState.WAITING
    for i in range(1, 6):
        t = i * 2.5
        run("SS", t)
        run("SE", t + 0.8)
        run(f"IDD055{i * 10:04X}", t + 1)
        run(f"IDD140{i:04X}", t + 1.1)
        run("IDS1A918", t + 1.2)
    assert m.state is SessionState.ROWING and (m.distance_m, m.strokes) == (50, 5)
    assert m.stroke_rate_spm == 24
    m = s.tick(30)
    assert m.state is SessionState.PAUSED and m.stroke_rate_spm == 0


def test_power_is_the_drive_peak_averaged_over_strokes():
    """The S4's watts register is 0 for most reads (Pi test, 12 December 2026): the power is
    each drive's peak, averaged over the last 4 strokes, as PiRowFlo shows it."""
    d = s4.S4Decoder()

    def stroke(t, *watts):
        feed(d, "SS", t)
        for w in watts:
            assert feed(d, f"IDD088{w:04X}", t) == []
        out = feed(d, "SE", t + 1)
        powers = [o.live[Live.POWER_W] for o in out if isinstance(o, Sample)]
        return powers[0] if powers else None

    assert stroke(0, 0, 150, 90) == 150
    assert stroke(3, 130, 0) == 140
    assert stroke(6, 0, 0) is None  # no reading in this drive: nothing new
    assert stroke(9, 120) == 133
    assert stroke(12, 140) == 135
    assert stroke(15, 160) == 138  # the first stroke has left the average
    assert stroke(30, 100) == 100  # after a pause the average starts afresh

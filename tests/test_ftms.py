import struct

import pytest

from oarlink.metrics import Capabilities, Counter, Live, Metrics, SessionState
from oarlink.protocols import ftms
from oarlink.protocols.ftms import Command, ControlPoint, Result

# ---------------------------------------------------------------- parsing (ported from PiRowFlo's tests)


def test_pirowflo_frame_at_rest():
    v = ftms.parse_rower_data(bytes.fromhex("2c0b0017000d0100000000000b00ffffff64ab00"))
    assert v == {
        "stroke_rate": 0,
        "stroke_count": 23,
        "total_distance": 269,
        "pace": 0,
        "power": 0,
        "total_energy": 11,
        "heart_rate": 100,
        "elapsed_time": 171,
    }


def test_waterrower_commodule_frame():
    v = ftms.parse_rower_data(bytes.fromhex("2c0f2e1d003f0100a70000000c00a30200001d7e00"))
    assert v == {
        "stroke_rate": 46,
        "stroke_count": 29,
        "total_distance": 319,
        "pace": 167,
        "power": 0,
        "total_energy": 12,
        "energy_per_hour": 675,
        "energy_per_minute": 0,
        "heart_rate": 0,
        "metabolic_equivalent": 29,
        "elapsed_time": 126,
    }


def test_more_data_bit_leaves_out_stroke_fields():
    assert ftms.parse_rower_data(struct.pack("<H", 0x0005) + (321).to_bytes(3, "little")) == {
        "total_distance": 321
    }


def test_negative_power_is_signed():
    assert ftms.parse_rower_data(struct.pack("<HBHh", 0x0020, 0, 0, -3))["power"] == -3


@pytest.mark.parametrize("data", [b"\x00", struct.pack("<H", 0x0005) + b"\x01\x02", struct.pack("<H", 0)])
def test_short_message_raises(data):
    with pytest.raises(ValueError):  # not even its first field complete
        ftms.parse_rower_data(data)


def test_cut_off_message_gives_the_fields_before_the_cut():
    # A sender that fills a message beyond the 20 bytes of a default notification (PiRowFlo 1b8779c)
    assert ftms.parse_rower_data(struct.pack("<HB", 0, 10)) == {"stroke_rate": 10}
    cut = struct.pack("<HBH", 0x0004, 40, 12) + b"\x01\x02"  # distance cut after 2 of its 3 bytes
    assert ftms.parse_rower_data(cut) == {"stroke_rate": 40, "stroke_count": 12}


def test_is_rower():
    assert ftms.is_rower(bytes.fromhex("011000"))
    assert not ftms.is_rower(bytes.fromhex("012000"))  # indoor bike
    assert ftms.is_rower(b"") and ftms.is_rower(None)


# ---------------------------------------------------------------- decoder


def test_decoder_converts_units_and_learns_capabilities():
    d = ftms.FtmsDecoder()
    s = d.feed(bytes.fromhex("2c0f2e1d003f0100a70000000c00a30200001d7e00"), time=5.0)
    assert s is not None
    assert s.counters == {
        Counter.DISTANCE_M: 319,
        Counter.STROKES: 29,
        Counter.ELAPSED_S: 126,
        Counter.ENERGY_KCAL: 12,
    }
    assert s.live == {Live.STROKE_RATE_SPM: 23.0, Live.PACE_S_PER_500M: 167, Live.POWER_W: 0}
    assert s.heart_rate_bpm is None  # 0 = no reading
    caps = d.capabilities()
    assert Counter.ENERGY_KCAL in caps.counters and Live.POWER_W in caps.live
    assert caps.heart_rate and caps.wraps[Counter.ELAPSED_S] == 65536


def test_decoder_counts_bad_messages():
    d = ftms.FtmsDecoder()
    assert d.feed(b"\x00", 0) is None and d.errors == 1


# ---------------------------------------------------------------- encoding

FULL_CAPS = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S, Counter.ENERGY_KCAL}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W}),
)


def metrics(**kw):
    base = dict(time=0.0, state=SessionState.ROWING, capabilities=FULL_CAPS)
    base.update(kw)
    return Metrics(**base)


def decode_all(messages):
    merged = {}
    for msg in messages:
        merged.update(ftms.parse_rower_data(msg))
    return merged


def test_encode_round_trip():
    m = metrics(
        distance_m=1234,
        strokes=77,
        elapsed_s=300,
        energy_kcal=50,
        stroke_rate_spm=23.5,
        pace_s_per_500m=125,
        power_w=180,
        avg_power_w=170,
        avg_pace_s_per_500m=130,
        heart_rate_bpm=140,
    )
    messages = ftms.encode_rower_data(m)
    assert all(len(msg) <= 20 for msg in messages)
    assert decode_all(messages) == {
        "stroke_rate": 47,
        "stroke_count": 77,
        "total_distance": 1234,
        "pace": 125,
        "avg_pace": 130,
        "power": 180,
        "avg_power": 170,
        "total_energy": 50,
        "heart_rate": 140,
        "elapsed_time": 300,
    }


def test_split_puts_stroke_fields_last_and_more_data_first():
    m = metrics(
        stroke_rate_spm=20,
        pace_s_per_500m=125,
        power_w=180,
        avg_power_w=170,
        avg_pace_s_per_500m=130,
        heart_rate_bpm=140,
        energy_kcal=10,
    )
    messages = ftms.encode_rower_data(m)
    assert len(messages) == 2
    first, last = (struct.unpack_from("<H", msg)[0] for msg in messages)
    assert first & ftms.MORE_DATA and not last & ftms.MORE_DATA


def test_one_message_with_a_large_mtu():
    m = metrics(stroke_rate_spm=20, pace_s_per_500m=125, power_w=180, heart_rate_bpm=140, energy_kcal=10)
    assert len(ftms.encode_rower_data(m, max_payload=244)) == 1


def test_fields_the_source_lacks_are_left_out():
    caps = Capabilities(counters=frozenset({Counter.STROKES, Counter.DISTANCE_M}))
    (msg,) = ftms.encode_rower_data(
        metrics(capabilities=caps, strokes=3, distance_m=12, stroke_rate_spm=None)
    )
    assert set(ftms.parse_rower_data(msg)) == {
        "stroke_rate",
        "stroke_count",
        "total_distance",
        "elapsed_time",
    }


def test_features_follow_capabilities():
    bits = struct.unpack("<II", ftms.encode_features(FULL_CAPS, heart_rate=True))[0]
    assert bits & (1 << 14) and bits & (1 << 10) and bits & (1 << 9)
    bits = struct.unpack("<II", ftms.encode_features(Capabilities(), heart_rate=False))[0]
    assert not bits & (1 << 14) and not bits & (1 << 10)


# ---------------------------------------------------------------- control point


def test_control_point_reset_is_a_command():
    cp = ControlPoint()
    assert cp.handle(b"\x00") == (bytes([0x80, 0x00, 0x01]), None)
    assert cp.handle(b"\x01") == (bytes([0x80, 0x01, 0x01]), Command.RESET)


def test_control_point_stop_and_pause():
    cp = ControlPoint()
    assert cp.handle(b"\x08\x01")[1] is Command.STOP
    assert cp.handle(b"\x08\x02")[1] is Command.PAUSE
    assert cp.handle(b"\x08\x09") == (bytes([0x80, 0x08, Result.INVALID_PARAMETER]), None)
    assert cp.handle(b"\x07")[1] is Command.START


def test_control_point_unsupported_and_empty():
    cp = ControlPoint()
    assert cp.handle(b"\x03\x10\x00") == (bytes([0x80, 0x03, Result.NOT_SUPPORTED]), None)
    assert cp.refused == "set target inclination"
    assert cp.handle(b"") == (None, None)


def test_strict_control_point_needs_request_control():
    cp = ControlPoint(require_control=True)
    assert cp.handle(b"\x01") == (bytes([0x80, 0x01, Result.CONTROL_NOT_PERMITTED]), None)
    cp.handle(b"\x00")
    assert cp.handle(b"\x01")[1] is Command.RESET


def test_status_encodings():
    assert ftms.encode_training_status(SessionState.ROWING) == b"\x00\x0d"
    assert ftms.encode_training_status(SessionState.PAUSED) == b"\x00\x01"
    assert ftms.machine_status_reset() == b"\x01"
    assert ftms.machine_status_stopped(paused=True) == b"\x02\x02"
    assert ftms.advertising_service_data() == bytes.fromhex("011000")


# ---------------------------------------------------------------- replay


def test_commodule_replay():
    """The ComModule session of 9 December: 29 strokes, 319 m, through decoder and session."""
    from captures import commodule

    from oarlink.metrics import Sample
    from oarlink.session import SessionManager

    rows = list(commodule())
    assert len(rows) > 1400
    d = ftms.FtmsDecoder()
    d.feed(rows[0][1], rows[0][0])
    s = SessionManager(d.capabilities())
    m = None
    for t, raw in rows:
        sample = d.feed(raw, t)
        assert isinstance(sample, Sample)
        m = s.on_sample(sample)
    assert m is not None and d.errors == 0
    assert (m.distance_m, m.strokes, m.energy_kcal) == (319, 29, 12)
    # The elapsed time blips 59 -> 0 -> 60 and 119 -> 179 -> 120; the session follows the real clock.
    assert m.elapsed_s == 126
    assert s.counters[Counter.ELAPSED_S].restarts == 0


def test_pace_ffff_means_no_pace():
    d = ftms.FtmsDecoder()
    s = d.feed(bytes.fromhex("2c0f000000000000ffff0000000000000000000000"), 0)
    assert s is not None and s.live[Live.PACE_S_PER_500M] == 0


def rower_data(distance, rate_half_spm=48, strokes=100):
    return struct.pack("<HBH", 0x0004, rate_half_spm, strokes) + distance.to_bytes(3, "little")


def test_message_with_impossible_stroke_rate_is_dropped():
    # The ComModule message PiRowFlo filters: 127 strokes/min and 1444 m between 476 and 487 m.
    from oarlink.session import SessionManager

    d = ftms.FtmsDecoder()
    s = SessionManager(Capabilities(counters=frozenset({Counter.DISTANCE_M}), max_step=ftms.INPUT_MAX_STEP))
    for t, raw in enumerate((rower_data(476), rower_data(1444, rate_half_spm=254), rower_data(487))):
        sample = d.feed(raw, t)
        if sample is not None:
            m = s.on_sample(sample)
    assert d.implausible == 1
    assert m.distance_m == 487


def test_distance_spike_alone_is_ignored_by_the_session():
    # The same spike with a believable stroke rate still does not count.
    from oarlink.session import SessionManager

    d = ftms.FtmsDecoder()
    s = SessionManager(Capabilities(counters=frozenset({Counter.DISTANCE_M}), max_step=ftms.INPUT_MAX_STEP))
    for t, raw in enumerate((rower_data(476), rower_data(1444), rower_data(487))):
        m = s.on_sample(d.feed(raw, t * 0.2))
    assert m.distance_m == 487 and s.counters[Counter.DISTANCE_M].glitches == 1


def test_reconnect_after_the_rower_counted_on():
    # Disconnected at 476 m; the S4 counted on; back at 800 m. The totals follow the display.
    from oarlink.session import SessionManager

    d = ftms.FtmsDecoder()
    s = SessionManager(Capabilities(counters=frozenset({Counter.DISTANCE_M}), max_step=ftms.INPUT_MAX_STEP))
    s.on_sample(d.feed(rower_data(476), 0.0))
    for i in range(40):  # ten messages a second after the reconnect
        m = s.on_sample(d.feed(rower_data(800 + i // 10), 60 + i * 0.1))
    assert m.distance_m == 803


def test_session_targets_from_an_app():
    cp = ControlPoint()
    assert cp.handle(b"\x09\x2c\x01") == (bytes([0x80, 0x09, Result.SUCCESS]), None)
    assert cp.changed == ("energy", b"\x0a\x2c\x01") and cp.targets["energy"] == 300
    cp.handle(b"\x10" + struct.pack("<5H", 60, 120, 300, 120, 0))
    assert cp.targets["time in 5 heart rate zones"] == (60, 120, 300, 120, 0)
    assert cp.handle(b"\x0c\x01") == (bytes([0x80, 0x0C, Result.INVALID_PARAMETER]), None)  # too short
    assert cp.handle(b"\x04\x10")[0] == bytes([0x80, 0x04, Result.NOT_SUPPORTED])
    assert cp.refused == "set target resistance" and cp.changed is None
    cp.handle(b"\x01")
    assert cp.targets == {}  # a reset clears them
    assert (
        ftms.describe_target("time in 2 heart rate zones", (90, 600))
        == "time in 2 heart rate zones: 1:30, 10:00"
    )


def test_target_power_and_heart_rate_within_their_ranges():
    cp = ControlPoint()
    assert cp.handle(b"\x05\x96\x00")[0] == bytes([0x80, 0x05, Result.SUCCESS])
    assert cp.changed == ("power", b"\x08\x96\x00") and cp.targets["power"] == 150
    assert (
        cp.handle(b"\x06\x8c")[0] == bytes([0x80, 0x06, Result.SUCCESS]) and cp.targets["heart rate"] == 140
    )
    assert cp.handle(b"\x05\xff\xff")[0] == bytes([0x80, 0x05, Result.INVALID_PARAMETER])  # -1 W
    assert cp.handle(b"\x06\x0a")[0] == bytes([0x80, 0x06, Result.INVALID_PARAMETER])  # 10 bpm
    assert ftms.encode_power_range() == struct.pack("<hhH", 0, 1000, 1)
    assert ftms.encode_heart_rate_range() == bytes([40, 220, 1])
    assert ftms.describe_target("heart rate", 140) == "heart rate 140/min"
    # a target speed shows as a 500 m pace: 14.4 km/h = 4 m/s = 2:05/500m
    assert cp.handle(b"\x02" + struct.pack("<H", 1440))[0] == bytes([0x80, 0x02, Result.SUCCESS])
    assert cp.changed == ("speed", b"\x05" + struct.pack("<H", 1440))
    assert ftms.describe_target("speed", cp.targets["speed"]) == "pace 2:05/500m"
    assert cp.handle(b"\x02" + struct.pack("<H", 50))[0] == bytes([0x80, 0x02, Result.INVALID_PARAMETER])
    assert ftms.encode_speed_range() == struct.pack("<HHH", 100, 3000, 1)


def test_target_setting_features_are_the_session_targets_only():
    targets = struct.unpack("<II", ftms.encode_features(Capabilities(), heart_rate=False))[1]
    on = [bit for bit in range(32) if targets & (1 << bit)]
    assert on == [0, 3, 4, 5, 8, 9, 10, 11, 12, 16]  # speed, power, heart rate, energy, distance, time, ...


def test_of_several_rower_data_characteristics_the_one_with_data_is_used():
    # The SmartRow app offers two: one that only ever sends zeros (PiRowFlo 1b8779c)
    import asyncio

    from oarlink.sources.ftms_ble import FtmsSource

    src = FtmsSource("hci0")
    src.rower_chars = 2
    got = []
    zeros = struct.pack("<HBH", 0, 0, 0)
    real = struct.pack("<HBH", 0, 44, 7)

    async def go():
        src.on_rower_data(got.append, zeros, 10)  # not chosen yet: zeros pass (harmless)
        src.on_rower_data(got.append, real, 20)  # the first with data: chosen
        src.on_rower_data(got.append, zeros, 10)  # the other one: ignored from now on
        src.on_rower_data(got.append, struct.pack("<HBH", 0, 46, 8), 20)

    asyncio.run(go())
    assert src._active == 20 and len(got) == 3 and got[-1].counters["strokes"] == 8

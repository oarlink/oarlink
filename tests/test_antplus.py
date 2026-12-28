import hashlib
import itertools

from oarlink.metrics import Capabilities, Metrics, SessionState
from oarlink.protocols import antplus


def metrics(**kw):
    base = dict(time=0.0, state=SessionState.ROWING, capabilities=Capabilities())
    base.update(kw)
    return Metrics(**base)


def test_device_number_matches_pirowflo(tmp_path, monkeypatch):
    monkeypatch.delenv("OARLINK_ANT_DEVICE_NUMBER", raising=False)
    monkeypatch.delenv("PIROWFLO_ANT_DEVICE_NUMBER", raising=False)
    mid = tmp_path / "machine-id"
    mid.write_text("0123456789abcdef0123456789abcdef\n")
    expected = int(hashlib.sha256(b"0123456789abcdef0123456789abcdef").hexdigest(), 16) % 65535 + 1
    assert antplus.fe_device_number(mid) == expected
    assert antplus.fe_device_number(tmp_path / "missing") == 57591
    monkeypatch.setenv("PIROWFLO_ANT_DEVICE_NUMBER", "17305")
    assert antplus.fe_device_number(mid) == 17305
    assert antplus.hrm_device_number(65535) == 1


def test_page16():
    m = metrics(elapsed_s=70.5, distance_m=300, pace_s_per_500m=125)
    assert antplus.page16(m) == [16, 0x16, (282 % 256), 300 % 256, 4000 & 0xFF, 4000 >> 8, 0xFF, 0x34]
    paused = metrics(state=SessionState.PAUSED, pace_s_per_500m=0.0)
    assert antplus.page16(paused)[4:6] == [0, 0]


def test_page22():
    m = metrics(strokes=300, stroke_rate_spm=24.4, power_w=180.6)
    assert antplus.page22(m) == [22, 0xFF, 0xFF, 300 % 256, 24, 181, 0, 0x31]
    assert antplus.page22(metrics(power_w=None, stroke_rate_spm=None))[4:7] == [0, 0, 0]


def test_pages_take_turns():
    m = metrics()
    assert [antplus.fe_page(m, i)[0] for i in range(8)] == [16, 16, 22, 22, 16, 16, 22, 22]


def test_heart_beats_and_hrm_page():
    beats = antplus.HeartBeats()
    beats.advance(120, 100.0)
    beats.advance(120, 102.0)  # 2 s at 120 bpm: 4 beats
    assert beats.count == 4
    page = antplus.hrm_page(120, beats, count=0)
    assert page[0] == 4 and page[6] == 4 and page[7] == 120
    assert int.from_bytes(bytes(page[4:6]), "little") == int(102.0 * 1024) & 0xFFFF
    assert antplus.hrm_page(120, beats, count=4)[0] == 0x84  # toggle bit every 4 messages


def test_page16_heart_rate_only_from_a_strap():
    assert antplus.page16(metrics(heart_rate_bpm=140, heart_rate_source="ant_strap"))[6:8] == [140, 0x35]
    assert antplus.page16(metrics(heart_rate_bpm=140, heart_rate_source="ble_strap"))[6:8] == [140, 0x35]
    assert antplus.page16(metrics(heart_rate_bpm=140, heart_rate_source="rower"))[6:8] == [0xFF, 0x34]
    assert antplus.page16(metrics())[6:8] == [0xFF, 0x34]


def test_a_reset_does_not_step_the_rolling_counters_back():
    """A watch adds up the differences: 332 -> 0 m would count as 180 m more."""
    totals = antplus.RunningTotals()
    rows = [(300.0, 80.0, 30), (332.0, 90.0, 33), (0.0, 0.0, 0), (4.0, 1.0, 0), (20.0, 5.0, 2), (0.0, 0.0, 0)]
    pages = []
    for distance, elapsed, strokes in rows:
        m = totals.update(metrics(distance_m=distance, elapsed_s=elapsed, strokes=strokes))
        pages.append((antplus.page16(m)[3], antplus.page16(m)[2], antplus.page22(m)[3]))
    steps = [
        ((d2 - d1) % 256, (e2 - e1) % 256, (s2 - s1) % 256)
        for (d1, e1, s1), (d2, e2, s2) in itertools.pairwise(pages)
    ]
    assert steps == [(32, 40, 3), (0, 0, 0), (4, 4, 0), (16, 16, 2), (0, 0, 0)]


def test_fe_state_follows_the_session():
    """FE profile 6.1, as PiRowFlo a88fa18: READY, IN USE from the first stroke, FINISHED after."""
    fe = antplus.FeState()
    seen = [
        fe.update(metrics(time=0.0, state=SessionState.WAITING)),
        fe.update(metrics(time=1.0, state=SessionState.ROWING)),
        fe.update(metrics(time=10.0, state=SessionState.PAUSED)),
        fe.update(metrics(time=10.0 + antplus.FE_FINISHED_AFTER_S - 1, state=SessionState.PAUSED)),
        fe.update(metrics(time=10.0 + antplus.FE_FINISHED_AFTER_S, state=SessionState.PAUSED)),
        fe.update(metrics(time=200.0, state=SessionState.ROWING)),
        fe.update(metrics(time=210.0, state=SessionState.WAITING)),  # an app's reset
    ]
    assert seen == [2, 3, 3, 3, 4, 3, 4]
    assert antplus.page16(metrics(), antplus.FE_READY)[7] == 0x24
    assert antplus.page22(metrics(), antplus.FE_FINISHED)[7] == 0x41


def test_a_longer_pause_allowed_keeps_the_rower_in_use():
    fe = antplus.FeState()
    fe.finished_after_s = 600.0
    fe.update(metrics(time=1.0, state=SessionState.ROWING))
    fe.update(metrics(time=10.0, state=SessionState.PAUSED))
    assert fe.update(metrics(time=400.0, state=SessionState.PAUSED)) == antplus.FE_IN_USE
    assert fe.update(metrics(time=610.0, state=SessionState.PAUSED)) == antplus.FE_FINISHED

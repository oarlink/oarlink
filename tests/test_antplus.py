import hashlib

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

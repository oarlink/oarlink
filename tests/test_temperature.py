"""The room's temperature: the ANT+ sensor (a Garmin Tempe), the session, the record and the FIT file."""

import asyncio
import itertools

import pytest

from oarlink import fit, recording, settings
from oarlink.metrics import Capabilities, Metrics, SessionState
from oarlink.recording import Recorder
from oarlink.session import TEMPERATURE_STALE_S, SessionManager
from oarlink.sources.temperature_ant import temperature_c


def test_page_1_carries_the_temperature():
    # the user's Tempe, 13 Dec 2026: bytes 6-7 = 0x05EC
    assert temperature_c([1, 255, 97, 143, 1, 10, 236, 5]) == pytest.approx(15.16)
    assert temperature_c([1, 255, 0, 0, 0, 0, 0x38, 0xFF]) == pytest.approx(-2.0)  # below zero: signed
    assert temperature_c([0, 255, 255, 20, 3, 0, 0, 0]) is None  # page 0
    assert temperature_c([1, 2, 3]) is None


def test_the_session_carries_a_fresh_temperature():
    s = SessionManager(Capabilities())
    m = s.on_temperature(15.2, 100.0)
    assert m.temperature_c == 15.2
    assert s.tick(100.0 + TEMPERATURE_STALE_S + 1).temperature_c is None


class Clock:
    def __init__(self):
        self.t = 1_765_000_000.0

    def __call__(self):
        return self.t


def m(t, strokes, distance, temp=None):
    return Metrics(
        time=t,
        state=SessionState.ROWING,
        capabilities=Capabilities(),
        distance_m=distance,
        strokes=strokes,
        stroke_rate_spm=24.0,
        power_w=150.0,
        pace_s_per_500m=120.0,
        heart_rate_bpm=140,
        temperature_c=temp,
    )


def test_temperature_in_the_record_and_the_fit_file(tmp_path):
    sdk = pytest.importorskip("garmin_fit_sdk")
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    rec.update(m(0.0, 0, 0.0, 15.0))
    t = 0.0
    for n in range(1, 41):  # 40 strokes, 2.5 s apart, the room warming from 15 to 17 degrees
        t += 2.5
        clock.t += 2.5
        rec.update(m(t, n, n * 10.0, 15.0 + n * 0.05))
    asyncio.run(rec.stop())
    record = recording.read(tmp_path, saved[0])
    temps = record["temperature_c"]
    assert len(temps) == 4 and all(b[0] - a[0] >= 30 for a, b in itertools.pairwise(temps))  # every 30 s
    assert record["totals"]["max_temperature_c"] == temps[-1][1]
    messages, errors = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(fit.build(record)))).read()
    assert errors == []
    records = messages["record_mesgs"]
    assert records[0]["temperature"] == 15 and records[-1]["temperature"] == round(temps[-1][1])
    (session,) = messages["session_mesgs"]
    assert session["avg_temperature"] == round(record["totals"]["avg_temperature_c"])
    assert session["max_temperature"] == round(temps[-1][1])


def test_no_temperature_without_a_sensor(tmp_path):
    clock, saved = Clock(), []
    rec = Recorder(tmp_path, on_saved=saved.append, wall_clock=clock)
    rec.update(m(0.0, 0, 0.0))
    for n in range(1, 31):
        clock.t += 2.5
        rec.update(m(n * 2.5, n, n * 10.0))
    asyncio.run(rec.stop())
    record = recording.read(tmp_path, saved[0])
    assert "temperature_c" not in record and record["totals"]["avg_temperature_c"] is None
    fit.build(record)


def test_settings():
    s = settings.Settings()
    assert s.temperature.ant and s.temperature.sensor_number == 0
    s.temperature.sensor_number = 70000
    with pytest.raises(ValueError):
        s.validate()

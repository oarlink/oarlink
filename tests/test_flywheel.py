"""The flywheel sensor: Open Rowing Monitor's physics in Python, against ORM's own expected results,
and the source that turns impulses into Oarlink's messages.

The recordings in tests/data/orm are ORM's (GPL-3.0, recordings/ on its main branch, commit
502d077); the expected values are those in ORM's app/engine/Rower.test.js for the same files.
"""

import asyncio
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from oarlink.flywheel.engine import Rower
from oarlink.flywheel.profiles import DEFAULT, PROFILES, parse_settings, rower_settings
from oarlink.flywheel.stats import MedianBag, TSLinearSeries
from oarlink.metrics import Counter, Live, Sample, StrokeEvent, StrokePhase
from oarlink.settings import Settings, from_dict
from oarlink.sources.flywheel_gpio import (
    FlywheelDecoder,
    FlywheelSource,
    StreamFilter,
    align_curve,
    read_flywheel,
)
from oarlink.sources.replay import ReplaySource

DATA = Path(__file__).parent / "data" / "orm"

# file: (profile, moving time s, distance m, strokes, cycle power W, drag factor), from Rower.test.js
ORM_RESULTS = {
    "Theoretical_Simulation_Clean": (
        "Theoretical_Model",
        61.3575905099299,
        235.71100184559577,
        20,
        111.82537494177338,
        119.92470860879553,
    ),
    "DKNR320": ("DKN_R320", 21.701535821, 69.20242183779045, 10, 90.14921752119831, 8522),
    "RX800": (
        "NordicTrack_RX800",
        22.368358745999995,
        80.8365747440095,
        10,
        133.0369301265531,
        493.8082148322739,
    ),
    "Merach_R50_510m": (
        "Merach_R50",
        129.30676700000004,
        511.02296249261553,
        50,
        116.48911500649851,
        123.11298950726905,
    ),
    "Oartec_Slider": (
        "Oartec_Slider",
        58.32198919882932,
        195.17761419351442,
        14,
        43.52383815572541,
        171.76129602250094,
    ),
    "Schwinn_Windrigger": (
        "Schwinn_Windrigger",
        120.58333099999997,
        432.11617011823284,
        47,
        21.862085772339665,
        244.79315251519714,
    ),
    "WRX700_2magnets": ("Sportstech_WRX700", 46.302522627, 165.58832475070278, 16, 184.10841872694715, 32000),
    "Concept2_Model_C": (
        "Concept2_Model_C",
        181.4588596531004,
        552.4833037536148,
        81,
        4.041720500786868,
        122.56864708679767,
    ),
}


def impulses(name):
    return [dt for _, dt in read_flywheel(DATA / f"{name}.csv")]


@pytest.mark.parametrize("name", sorted(ORM_RESULTS))
def test_the_same_strokes_distance_and_power_as_open_rowing_monitor(name):
    profile, moving_s, distance_m, strokes, power_w, drag = ORM_RESULTS[name]
    rower = Rower(rower_settings(profile))
    for dt in impulses(name):
        rower.impulse(dt)
    assert rower.total_strokes() == strokes
    # ORM's numbers to the last bit where its cyclic error filter is off; with it, within 2e-4
    # (V8 rounds Math.exp and Math.pow differently in the last bit, and the filter carries that on)
    rel = 2e-4
    assert rower.moving_time() == pytest.approx(moving_s, rel=rel)
    assert rower.total_distance() == pytest.approx(distance_m, rel=rel)
    assert rower.cycle_power() == pytest.approx(power_w, rel=rel)
    assert rower.recovery_drag_factor() == pytest.approx(drag, rel=rel)


def test_without_the_cyclic_filter_it_is_open_rowing_monitor_to_the_last_bits():
    rower = Rower(rower_settings("Sportstech_WRX700"))
    for dt in impulses("WRX700_2magnets"):
        rower.impulse(dt)
    # Rower.test.js, Sportstech_WRX700_01
    assert rower.cycle_duration() == pytest.approx(2.629863708000002, rel=1e-12)
    assert rower.cycle_distance() == pytest.approx(12.02992102889722, rel=1e-12)
    assert rower.drive_duration() == pytest.approx(1.297822779999997, rel=1e-12)
    assert rower.drive_length() == pytest.approx(1.7592918860102864, rel=1e-12)
    assert rower.drive_average_handle_force() == pytest.approx(347.2288656270118, rel=1e-12)
    assert rower.drive_peak_handle_force() == pytest.approx(634.0186435697934, rel=1e-12)
    assert rower.recovery_duration() == pytest.approx(1.332040928000005, rel=1e-12)


def test_nothing_is_known_before_the_first_stroke():
    rower = Rower(rower_settings("Concept2_RowErg"))
    assert rower.stroke_state() == "WaitingForDrive"
    assert rower.total_strokes() == 0
    assert rower.total_distance() == 0
    assert rower.cycle_duration() is None
    assert rower.cycle_power() is None
    assert rower.drive_duration() is None
    assert rower.recovery_drag_factor() is None  # it learns the drag factor


def test_weighted_median_follows_the_tree_rules():
    bag = MedianBag()
    for value in (3.0, 1.0, 2.0):
        bag.push(0, value)
    assert bag.weighted_median() == 2.0
    bag.push(1, 4.0)  # half the weight falls exactly between 2 and 3
    assert bag.weighted_median() == 2.5
    bag.remove(1)
    assert bag.weighted_median() == 2.0
    heavy = MedianBag()
    heavy.push(0, 1.0, 1.0)
    heavy.push(0, 10.0, 5.0)
    assert heavy.weighted_median() == 10.0
    assert math.isnan(MedianBag().weighted_median())


def test_theil_sen_line_ignores_an_outlier():
    series = TSLinearSeries(10)
    for x in range(10):
        series.push(x, 2 * x + 1 + (50 if x == 4 else 0))
    assert series.slope() == pytest.approx(2.0)
    assert series.intercept() == pytest.approx(1.0)


def test_profiles_and_own_settings():
    s = rower_settings("Concept2_RowErg", {"dragFactor": 100.0})
    assert s["numOfImpulsesPerRevolution"] == 6 and s["dragFactor"] == 100.0
    assert s["magicConstant"] == DEFAULT["magicConstant"]
    assert "Sportstech_WRX700" in PROFILES
    assert parse_settings("flywheelInertia=0.1, autoAdjustDragFactor=true") == {
        "flywheelInertia": 0.1,
        "autoAdjustDragFactor": True,
    }
    with pytest.raises(ValueError):
        rower_settings("No_Such_Rower")
    with pytest.raises(ValueError):
        parse_settings("flywheelInertia=heavy")
    with pytest.raises(ValueError):
        parse_settings("noSuchSetting=1")
    with pytest.raises(ValueError):
        parse_settings("autoAdjustDragFactor=1")


def test_flywheel_settings_are_checked():
    s = from_dict(
        {"source": {"kind": "flywheel"}, "flywheel": {"profile": "Sportstech_WRX700", "gpio_pin": 27}}
    )
    assert s.flywheel.profile == "Sportstech_WRX700" and s.flywheel.gpio_pin == 27
    for bad in ({"profile": "Nope"}, {"flank": "up"}, {"gpio_pin": 99}, {"rower_settings": "dragFactor=x"}):
        with pytest.raises(ValueError):
            from_dict({"flywheel": bad})
    assert Settings().flywheel.gpio_chip == "/dev/gpiochip0"


def test_stream_filter_and_curve_alignment():
    f = StreamFilter(3)
    assert f.clean() is None
    for value in (10, 30, 20, 1000):
        f.push(value)
    assert f.clean() == 30  # the median of 30, 20, 1000
    assert f.last_raw == 1000
    f.push(float("nan"))
    assert f.last_raw == 1000
    assert align_curve([0, 1, 50, 60, 70, 80, 90, 100, 80, 60, 50, 2, 0], 20) == [
        50,
        60,
        70,
        80,
        90,
        100,
        80,
        60,
        50,
    ]


def run_decoder(name, profile):
    decoder = FlywheelDecoder(rower_settings(profile))
    messages = []
    for t, dt in read_flywheel(DATA / f"{name}.csv"):
        messages.extend(decoder.feed(dt, t))
    return decoder, messages


def test_decoder_gives_strokes_with_force_curves_and_running_totals():
    decoder, messages = run_decoder("WRX700_2magnets", "Sportstech_WRX700")
    phases = [m.phase for m in messages if isinstance(m, StrokeEvent)]
    drives = phases.count(StrokePhase.DRIVE_START)
    assert drives == decoder.rower.total_strokes() == 16
    complete = [m for m in messages if isinstance(m, StrokeEvent) and m.phase is StrokePhase.STROKE_COMPLETE]
    assert len(complete) >= 14
    assert all(max(m.force_curve_n) > 200 and m.work_j > 0 for m in complete)
    samples = [m for m in messages if isinstance(m, Sample)]
    distances = [s.counters[Counter.DISTANCE_M] for s in samples]
    assert distances == sorted(distances)
    assert distances[-1] == pytest.approx(decoder.rower.total_distance())
    rowing = [s for s in samples if s.live.get(Live.STROKE_RATE_SPM)]
    assert rowing and all(15 < s.live[Live.STROKE_RATE_SPM] < 40 for s in rowing)
    assert all(1.5 * 60 < s.live[Live.PACE_S_PER_500M] < 4 * 60 for s in rowing)
    assert samples[-1].counters[Counter.ENERGY_KCAL] > 0
    # each phase change comes with a Sample, the stroke's numbers before its STROKE_COMPLETE
    for i, m in enumerate(messages):
        if isinstance(m, StrokeEvent) and m.phase is StrokePhase.STROKE_COMPLETE:
            assert isinstance(messages[i - 1], Sample)


def test_a_stopped_flywheel_pauses_the_rower():
    decoder, messages = run_decoder("WRX700_2magnets", "Sportstech_WRX700")
    last = max(m.time for m in messages)
    assert decoder.idle(last + 1) == []  # not long enough yet
    stopped = decoder.idle(last + 7)
    assert len(stopped) == 1 and stopped[0].live[Live.STROKE_RATE_SPM] == 0
    assert decoder.rower.stroke_state() == "WaitingForDrive"
    assert decoder.idle(last + 20) == []  # once


def test_replay_of_an_orm_recording():
    got = []

    async def main():
        source = ReplaySource(
            "flywheel",
            DATA / "DKNR320.csv",
            speed=1000,
            capture_time=True,
            rower_settings=rower_settings("DKN_R320"),
        )
        assert source.capabilities.force_curve
        await source.run(got.append)

    asyncio.run(main())
    strokes = [m for m in got if isinstance(m, StrokeEvent) and m.phase is StrokePhase.DRIVE_START]
    assert len(strokes) == 10
    assert got[-1].live[Live.STROKE_RATE_SPM] == 0  # stopped at the end


class FakeRequest:
    """A gpiod line request with edges at the given times (seconds)."""

    def __init__(self, times):
        self.batches = [
            [SimpleNamespace(timestamp_ns=round(t * 1e9)) for t in times[i : i + 25]]
            for i in range(0, len(times), 25)
        ]
        self.released = False

    def wait_edge_events(self, timeout):
        return bool(self.batches)

    def read_edge_events(self):
        return self.batches.pop(0)

    def release(self):
        self.released = True


def test_gpio_source_turns_edges_into_strokes():
    times = [1000.0]
    for dt in impulses("WRX700_2magnets"):
        times.append(times[-1] + dt)
    request = FakeRequest(times)
    source = FlywheelSource(rower_settings("Sportstech_WRX700"), profile="Sportstech_WRX700")
    source._request = lambda: request
    sent = []

    def send(messages):
        sent.extend(messages)
        if not request.batches and len(sent) > 1:
            source._stop.set()

    source._io_thread(send)
    assert request.released
    assert sum(1 for m in sent if isinstance(m, StrokeEvent) and m.phase is StrokePhase.DRIVE_START) == 16
    assert sent[0].time >= 1000  # the kernel's timestamps, as the clock of the messages
    assert "Sportstech_WRX700" in source.name


def test_gpio_source_keeps_trying_without_gpio(caplog):
    source = FlywheelSource(rower_settings("DEFAULT"), chip="/dev/gpiochip9")

    def no_gpio():
        source._stop.set()
        raise OSError("no such chip")

    source._request = no_gpio
    source._io_thread(lambda m: None)
    assert "cannot read /dev/gpiochip9" in caplog.text
    assert not source.connected

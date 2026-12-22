# SPDX-License-Identifier: GPL-3.0-only
"""The WaterRower A1's paddle sensor.

data/waterrower_a1_from_s4_2026-12.csv holds the pulses an A1 would have given, made from a recording
of a WaterRower S4 (12 December 2026): the S4 reports its paddle's pulses every 25 ms, 91.5 a metre,
so the time of every 20.81 cm follows from them. The S4 itself counted 46 strokes and 496 m, at 23
strokes a minute."""

import asyncio
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

from oarlink.metrics import Counter, Live, Sample, StrokeEvent, StrokePhase
from oarlink.settings import from_dict
from oarlink.sources.flywheel_gpio import read_flywheel
from oarlink.sources.replay import ReplaySource
from oarlink.sources.waterrower_a1 import METRES_PER_PULSE, A1Decoder, WaterRowerA1Source

RECORDING = Path(__file__).parent / "data" / "waterrower_a1_from_s4_2026-12.csv"


def pulses():
    return [dt for _, dt in read_flywheel(RECORDING)]


def run(times, decoder=None, now=0.0):
    decoder = decoder or A1Decoder()
    out = []
    for dt in times:
        now += dt
        out.extend(decoder.feed(dt, now))
    return decoder, out, now


def drives(messages):
    return [m for m in messages if isinstance(m, StrokeEvent) and m.phase is StrokePhase.DRIVE_START]


def rowing(messages):
    return [m.live for m in messages if isinstance(m, Sample) and m.live[Live.STROKE_RATE_SPM]]


def test_the_strokes_and_distance_the_s4_counted():
    decoder, messages, _ = run(pulses())
    assert decoder.strokes == len(drives(messages)) == 46
    assert decoder.distance == pytest.approx(496, rel=0.03)  # the paddle's last turns don't count
    rates = sorted(m[Live.STROKE_RATE_SPM] for m in rowing(messages))
    assert rates[len(rates) // 2] == pytest.approx(23, abs=1)
    for m in rowing(messages):  # pace and power belong together
        assert m[Live.POWER_W] == pytest.approx(2.8 * (500 / m[Live.PACE_S_PER_500M]) ** 3)


@pytest.mark.parametrize("pace", [0.65, 1.2])
def test_a_higher_and_a_lower_stroke_rate(pace):
    """The same rowing at 35 and at 19 strokes a minute."""
    decoder, _, _ = run([dt * pace for dt in pulses()])
    assert decoder.strokes == pytest.approx(46, abs=1)


def test_magnets_that_are_not_spaced_evenly():
    """Two magnets, one 15 % early each turn: no strokes that aren't there."""
    decoder, _, _ = run([dt * (0.85 if i % 2 else 1.15) for i, dt in enumerate(pulses())])
    assert decoder.strokes == pytest.approx(46, abs=1)


def test_a_bouncing_switch_counts_once():
    bouncing = [part for dt in pulses() for part in (0.002, 0.001, dt - 0.003)]
    decoder, _, _ = run(bouncing)
    clean, _, _ = run(pulses())
    assert decoder.strokes == clean.strokes
    assert decoder.distance == pytest.approx(clean.distance, abs=1)


def test_the_paddle_turning_on_after_the_last_stroke_is_no_rowing():
    decoder, _, now = run(pulses()[:1500])
    distance = decoder.distance
    messages = []
    for i in range(300):  # ever slower
        dt = 0.06 * 1.01**i
        now += dt
        messages.extend(decoder.feed(dt, now))
    stopped = [m for m in messages if isinstance(m, Sample)][-1]
    assert stopped.live[Live.STROKE_RATE_SPM] == stopped.live[Live.POWER_W] == 0
    assert not decoder.rowing and drives(messages) == []
    assert decoder.distance - distance < 30  # up to six seconds of it, not the whole minute
    # and the next strokes count again, from where it was
    before = decoder.strokes
    run(pulses()[:400], decoder, now)
    assert decoder.strokes > before + 5


def test_a_paddle_standing_still_stops_the_rowing_once():
    decoder, messages, now = run(pulses()[:1000])
    assert decoder.rowing and decoder.idle(now + 0.1) == []
    stopped = decoder.idle(now + 7)
    assert len(stopped) == 1 and stopped[0].live[Live.STROKE_RATE_SPM] == 0
    assert decoder.idle(now + 20) == []
    counters = [m.counters[Counter.DISTANCE_M] for m in [*messages, *stopped] if isinstance(m, Sample)]
    assert counters == sorted(counters)


def test_moving_water_is_no_stroke():
    decoder, messages, _ = run([1.0, 0.7, 0.5, 0.4, 0.4, 0.5, 0.7, 1.0, 2.0] * 5)
    assert messages == [] and decoder.distance == 0


def test_the_first_drive_counts_from_its_first_pulse():
    first = [0.5, 0.3, 0.2, 0.15, 0.12, 0.1, 0.09]
    decoder, messages, _ = run(first)
    assert len(drives(messages)) == 1
    assert decoder.distance == pytest.approx(len(first) * METRES_PER_PULSE, abs=0.21)


def test_the_source_reads_the_pin_and_stamps_with_the_kernel():
    times = [1000.0]
    for dt in pulses()[:600]:
        times.append(times[-1] + dt)
    batches = [[SimpleNamespace(timestamp_ns=round(t * 1e9)) for t in times]]
    request = SimpleNamespace(
        wait_edge_events=lambda timeout: bool(batches),
        read_edge_events=lambda: batches.pop(0),
        release=lambda: None,
    )
    source = WaterRowerA1Source(pin=4, flank="falling")
    source._request = lambda: request
    sent = []

    def send(messages):
        sent.extend(messages)
        source._stop.set()

    source._io_thread(send)
    assert source.name == "WaterRower A1" and source.pin == 4 and source.flank == "falling"
    assert not source.capabilities.force_curve
    expected, messages, _ = run([b - a for a, b in pairwise(times)])
    assert len(drives(sent)) == len(drives(messages)) == expected.strokes + expected.in_drive > 5
    assert sent[0].time >= 1000


def test_replay_and_settings():
    got = []

    async def main():
        source = ReplaySource("waterrower_a1", RECORDING, speed=1000, capture_time=True)
        assert not source.capabilities.force_curve
        await source.run(got.append)

    asyncio.run(main())
    assert len(drives(got)) == 46 and got[-1].live[Live.STROKE_RATE_SPM] == 0
    assert from_dict({"source": {"kind": "waterrower_a1"}}).source.kind == "waterrower_a1"

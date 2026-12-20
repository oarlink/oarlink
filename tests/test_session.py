from oarlink.metrics import (
    Average,
    Capabilities,
    Counter,
    Live,
    Sample,
    SessionState,
    StrokeEvent,
    StrokePhase,
)
from oarlink.session import CounterTracker, SessionManager

CAPS = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.POWER_W}),
    wraps={Counter.STROKES: 65536},
    max_step={Counter.DISTANCE_M: 50, Counter.STROKES: 5},
)


def sample(t, distance=None, strokes=None, **live):
    counters = {}
    if distance is not None:
        counters[Counter.DISTANCE_M] = distance
    if strokes is not None:
        counters[Counter.STROKES] = strokes
    return Sample(time=t, counters=counters, live={Live(k): v for k, v in live.items()})


# ---------------------------------------------------------------- CounterTracker


def feed(c, values, dt=1.0):
    for i, v in enumerate(values):
        c.update(v, i * dt)
    return c


def test_first_value_is_the_starting_total():
    assert feed(CounterTracker(), [500]).total == 500


def test_counts_up():
    assert feed(CounterTracker(), [10, 12, 15]).total == 15


def test_rollover_keeps_counting():
    c = feed(CounterTracker(modulus=65536), [65530, 4])
    assert c.total == 65540 and c.rollovers == 1


def test_restart_of_the_source_keeps_counting():
    # the SmartRow after its 10-minute rest starts again from 0
    c = feed(CounterTracker(), [1000, 3, 10])
    assert c.total == 1010 and c.restarts == 1


def test_short_wild_value_is_ignored():
    c = feed(CounterTracker(max_step=30), [119, 179, 179, 179, 120], dt=0.1)  # ComModule, 9 Dec
    assert c.total == 120 and c.glitches == 3


def test_drop_to_zero_and_back_is_a_blip():
    c = feed(CounterTracker(max_step=30), [58, 59, 0, 60, 61], dt=0.1)  # ComModule, 9 Dec
    assert c.total == 61 and c.restarts == 0


def test_low_blip_that_is_not_zero_counts_nothing_extra():
    c = feed(CounterTracker(max_step=50), [300, 5, 301, 302], dt=0.1)
    assert c.total == 302


def test_lasting_jump_is_counted():
    # Reconnected after the rower counted on: after 3 s the jump is believed and counted.
    c = feed(CounterTracker(max_step=50), [100, *([5000] * 40), 5010], dt=0.1)
    assert c.total == 5010


def test_reset_zeroes_total_but_follows_the_source():
    c = CounterTracker()
    c.update(800, 0)
    c.reset()
    c.update(810, 1)
    assert c.total == 10


# ---------------------------------------------------------------- SessionManager


def test_starts_waiting_and_rows_on_a_new_stroke():
    s = SessionManager(CAPS)
    m = s.on_sample(sample(0, distance=0, strokes=0, stroke_rate_spm=0))
    assert m.state is SessionState.WAITING and not m.moving
    m = s.on_sample(sample(2, distance=8, strokes=1, stroke_rate_spm=24, power_w=150))
    assert m.state is SessionState.ROWING and m.moving
    assert m.stroke_rate_spm == 24 and m.power_w == 150 and m.strokes == 1


def test_standstill_after_ten_seconds_zeroes_live_values():
    s = SessionManager(CAPS)
    s.on_sample(sample(0, distance=0, strokes=0))
    s.on_sample(sample(1, distance=5, strokes=1, stroke_rate_spm=24, power_w=150))
    assert s.tick(10.9).state is SessionState.ROWING
    m = s.tick(11.1)
    assert m.state is SessionState.PAUSED
    assert m.stroke_rate_spm == 0 and m.power_w == 0
    assert m.distance_m == 5 and m.strokes == 1  # totals stay


def test_repeated_old_values_do_not_keep_it_rowing():
    # The SmartRow keeps repeating its last c/d/e records after the rower stops.
    s = SessionManager(CAPS)
    s.on_sample(sample(0, distance=0, strokes=0))
    s.on_sample(sample(1, distance=5, strokes=1, stroke_rate_spm=24))
    for t in range(2, 15):
        m = s.on_sample(sample(t, distance=5, strokes=1, stroke_rate_spm=24))
    assert m.state is SessionState.PAUSED and m.stroke_rate_spm == 0


def test_resume_after_pause():
    s = SessionManager(CAPS)
    s.on_sample(sample(0, distance=0, strokes=0))
    s.on_sample(sample(1, distance=5, strokes=1))
    s.tick(20)
    m = s.on_sample(sample(21, distance=9, strokes=2, stroke_rate_spm=20))
    assert m.state is SessionState.ROWING and m.stroke_rate_spm == 20


def test_reset_sets_totals_to_zero_while_the_rower_keeps_counting():
    s = SessionManager(CAPS)
    s.on_sample(sample(0, distance=1200, strokes=150))
    m = s.reset(1)
    assert m.distance_m == 0 and m.strokes == 0 and m.state is SessionState.WAITING
    m = s.on_sample(sample(3, distance=1208, strokes=151))
    assert m.distance_m == 8 and m.strokes == 1


def test_unsupported_live_values_are_none_not_zero():
    caps = Capabilities(counters=frozenset({Counter.STROKES}), live=frozenset({Live.STROKE_RATE_SPM}))
    m = SessionManager(caps).on_sample(sample(0, strokes=0))
    assert m.power_w is None and m.pace_s_per_500m is None and m.stroke_rate_spm == 0


def test_own_clock_for_sources_without_elapsed_time():
    s = SessionManager(CAPS)
    s.on_sample(sample(0, distance=0, strokes=0))
    s.on_sample(sample(1, distance=4, strokes=1))  # rowing from here
    m = s.on_sample(sample(4, distance=16, strokes=2))
    assert m.elapsed_s == 3
    m = s.tick(30)  # paused at 14.0 s (> 10 s after the stroke at 4 s); time stops
    assert m.state is SessionState.PAUSED


def test_averages():
    s = SessionManager(CAPS)
    s.on_sample(sample(0, distance=0, strokes=0))
    s.on_sample(sample(1, distance=0, strokes=1, power_w=100))
    m = s.on_sample(sample(3, distance=10, strokes=2, power_w=200))
    assert m.avg_power_w == 100  # 2 s at 100 W (the power before this sample)
    assert m.avg_pace_s_per_500m == 2 / 10 * 500


def test_device_averages_are_used_only_until_a_reset():
    caps = Capabilities(counters=frozenset({Counter.STROKES}), averages=frozenset({Average.AVG_POWER_W}))
    s = SessionManager(caps)
    m = s.on_sample(Sample(time=0, counters={Counter.STROKES: 3}, averages={Average.AVG_POWER_W: 140}))
    assert m.avg_power_w == 140
    assert s.reset(1).avg_power_w is None


def test_a_strap_takes_over_from_the_rower():
    s = SessionManager(CAPS)
    assert s.on_sample(Sample(time=0, heart_rate_bpm=118)).heart_rate_bpm == 118
    s.on_heart_rate(125, 0.5, "ble_strap")
    assert s.tick(0.6).heart_rate_bpm == 125 and s.hr_source == "ble_strap"


def test_after_a_silence_the_order_decides():
    s = SessionManager(CAPS)
    s.on_heart_rate(125, 0, "ble_strap")
    s.on_heart_rate(124, 0, "ant_strap")
    s.tick(0.1)
    assert s.hr_source == "ble_strap"  # the first to arrive
    m = s.tick(6)  # both silent
    assert m.heart_rate_bpm is None and s.hr_source is None
    s.on_heart_rate(125, 7, "ble_strap")
    s.on_heart_rate(124, 7, "ant_strap")
    s.hr_source = None  # as after a silence: both fresh, nothing chosen yet
    assert s.tick(7.1).heart_rate_bpm == 124 and s.hr_source == "ant_strap"


def test_heart_rate_source_is_kept_while_fresh():
    s = SessionManager(CAPS)
    s.on_heart_rate(125, 0, "ble_strap")
    assert s.tick(0.1).heart_rate_bpm == 125
    s.on_heart_rate(124, 1, "ant_strap")  # higher in the order, but BLE is still fresh
    s.on_heart_rate(126, 1, "ble_strap")
    assert s.tick(1.1).heart_rate_bpm == 126 and s.hr_source == "ble_strap"


def test_heart_rate_falls_back_when_the_source_goes_silent():
    s = SessionManager(CAPS)
    s.on_heart_rate(125, 0, "ble_strap")
    s.tick(0.1)
    for t in range(1, 8):
        s.on_heart_rate(120 + t, t, "ant_strap")
    m = s.tick(7.5)  # BLE silent for 7.5 s
    assert m.heart_rate_bpm == 127 and s.hr_source == "ant_strap"


def test_heart_rate_from_the_rower_only_without_a_strap():
    s = SessionManager(CAPS)
    assert s.on_sample(Sample(time=0, heart_rate_bpm=118)).heart_rate_bpm == 118
    assert s.tick(6).heart_rate_bpm is None  # stale after 5 s


def test_stroke_events_set_flags_once():
    s = SessionManager(CAPS)
    m = s.on_stroke_event(StrokeEvent(0, StrokePhase.DRIVE_START))
    assert m.drive_start and not m.recovery_start
    m = s.on_stroke_event(StrokeEvent(1, StrokePhase.STROKE_COMPLETE, force_curve_n=(0, 16, 32)))
    assert m.stroke_complete and m.force_curve_n == (0, 16, 32)
    assert not s.tick(2).stroke_complete


def test_a_strap_relayed_by_a_concept2_app_takes_over_from_the_rower():
    s = SessionManager(CAPS)
    s.on_sample(Sample(time=0, heart_rate_bpm=118))
    s.on_heart_rate(131, 0.5, "pm5_app")
    assert s.tick(0.6).heart_rate_bpm == 131 and s.hr_source == "pm5_app"
    s.hr_source = None  # after a silence, a strap of our own comes first
    s.on_heart_rate(130, 1, "ble_strap")
    s.on_heart_rate(131, 1, "pm5_app")
    assert s.tick(1.1).heart_rate_bpm == 130 and s.hr_source == "ble_strap"


def test_energy_from_power_when_the_rower_measures_none():
    """The SmartRow sends no energy (Pi test, 12 December 2026: 0 kcal uploaded): it is
    estimated as the PM5 does, kcal/h = 4 * 0.8604 * W + 300 while rowing."""
    s = SessionManager(CAPS)
    assert Counter.ENERGY_KCAL in s.capabilities.counters
    s.on_sample(sample(0, distance=0, strokes=0))
    s.on_sample(sample(1, distance=0, strokes=1, power_w=200))
    m = s.on_sample(sample(61, distance=250, strokes=25, power_w=200))
    assert abs(m.energy_kcal - (4 * 0.8604 * 200 + 300) / 60) < 1e-9  # one minute at 200 W
    assert s.reset(62).energy_kcal == 0


def test_energy_of_the_rower_itself_is_kept():
    caps = Capabilities(
        counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ENERGY_KCAL}),
        live=frozenset({Live.POWER_W}),
    )
    s = SessionManager(caps)
    s.on_sample(Sample(time=0, counters={Counter.ENERGY_KCAL: 0, Counter.STROKES: 0}))
    m = s.on_sample(
        Sample(time=60, counters={Counter.ENERGY_KCAL: 12, Counter.STROKES: 20}, live={Live.POWER_W: 200})
    )
    assert m.energy_kcal == 12 and s.capabilities is caps


def test_no_energy_without_power():
    caps = Capabilities(counters=frozenset({Counter.DISTANCE_M, Counter.STROKES}))
    s = SessionManager(caps)
    s.on_sample(sample(0, distance=0, strokes=0))
    m = s.on_sample(sample(60, distance=200, strokes=20))
    assert m.energy_kcal == 0 and Counter.ENERGY_KCAL not in s.capabilities.counters

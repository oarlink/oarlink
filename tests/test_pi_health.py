# SPDX-License-Identifier: GPL-3.0-only
"""The Pi's own health: room on the card, power, heat, and whether Oarlink keeps up."""

import asyncio
import time

import pytest

from oarlink import pi_health
from oarlink.pi_health import PiHealth


class Pi:
    def __init__(self, root):
        self.root, self.now, self.room = root, 1000.0, 9_000_000_000
        volt = root / "sys/class/hwmon/hwmon1"
        volt.mkdir(parents=True)
        (root / "sys/class/hwmon/hwmon0").mkdir()
        (root / "sys/class/hwmon/hwmon0/name").write_text("cpu_thermal\n")
        (volt / "name").write_text("rpi_volt\n")
        self.alarm = volt / "in0_lcrit_alarm"
        self.alarm.write_text("0\n")
        self.temp = root / "sys/class/thermal/thermal_zone0/temp"
        self.temp.parent.mkdir(parents=True)
        self.temp.write_text("56382\n")
        (root / "proc").mkdir()
        (root / "proc/meminfo").write_text("MemTotal: 926000 kB\nMemAvailable:   650000 kB\n")
        self.health = PiHealth(
            root, root, clock=lambda: self.now, wall=lambda: 1_797_923_144.0, free=lambda p: self.room
        )


@pytest.fixture
def pi(tmp_path):
    return Pi(tmp_path)


def test_a_healthy_pi_has_nothing_to_say(pi):
    pi.health.look()
    pi.health.look_at_power()
    assert pi.health.problems() == []
    assert pi.health.status() == {
        "temperature_c": 56, "free_mb": 9000, "memory_mb": 665, "low_power": False,
        "hitches": 0, "longest_hitch_s": None,
    }  # fmt: skip


def test_a_card_that_fills_up_is_said_before_it_is_full(pi):
    pi.room = 999_000_000
    pi.health.look()
    (text,) = pi.health.problems()
    assert "999 MB left" in text
    pi.room = 2_000_000_000
    pi.health.look()
    assert pi.health.problems() == []


def test_a_short_dip_in_the_power_stays_visible_for_a_day(pi, caplog):
    pi.alarm.write_text("1\n")
    pi.health.look_at_power()
    pi.now += 2
    pi.health.look_at_power()  # still low: one line in the log
    pi.alarm.write_text("0\n")
    pi.now += 2
    pi.health.look_at_power()
    at = time.strftime("%H:%M", time.localtime(1_797_923_144.0))
    assert f"last at {at}" in pi.health.problems()[0] and pi.health.status()["low_power"] is False
    assert caplog.text.count("too little power") == 1
    pi.now += pi_health.POWER_KEPT_S
    assert pi.health.problems() == []


def test_hot_is_two_looks_and_over_when_it_has_cooled_down(pi):
    pi.temp.write_text("81000\n")
    pi.health.look()
    assert pi.health.problems() == []  # a short peak
    pi.health.look()
    assert "too hot" in pi.health.problems()[0]
    pi.temp.write_text("78000\n")
    pi.health.look()
    assert pi.health.problems()  # not on and off around 80
    pi.temp.write_text("74000\n")
    pi.health.look()
    assert pi.health.problems() == []


def test_hitches_count_after_the_start_and_only_when_there_are_several(pi, caplog):
    pi.health.beat(3.0)  # starting
    assert pi.health.status()["hitches"] == 0
    pi.now += 61
    for _ in range(4):
        pi.health.beat(0.8)
        pi.health.beat(0.1)
        pi.now += 5
    assert pi.health.problems() == [] and pi.health.status()["longest_hitch_s"] == 0.8
    pi.health.beat(1.2)
    assert "can't keep up" in pi.health.problems()[0]
    assert caplog.text.count("held up") == 1  # at most a line a minute
    pi.now += pi_health.HITCHES_WITHIN_S + 1
    assert pi.health.problems() == [] and pi.health.status()["hitches"] == 0


def test_another_computer_has_no_such_sensors_and_no_problems(tmp_path):
    health = PiHealth(tmp_path / "gone", tmp_path)
    health.look()
    health.look_at_power()
    assert health.problems() == []
    assert health.status()["temperature_c"] is None and health.status()["low_power"] is None


def test_a_blocked_event_loop_is_noticed(tmp_path, monkeypatch):
    monkeypatch.setattr(pi_health, "BEAT_S", 0.01)
    monkeypatch.setattr(pi_health, "STARTING_S", 0.0)
    monkeypatch.setattr(pi_health, "HITCH_S", 0.1)
    health = PiHealth(tmp_path, tmp_path)

    async def go():
        task = asyncio.create_task(health.run())
        await asyncio.sleep(0.1)
        time.sleep(0.3)
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(go())
    assert health.status()["hitches"] == 1 and health.status()["free_mb"] > 0


def test_bluetooth_blocked_in_the_system_is_said(pi):
    """25 Dec 2026: on a fresh Raspberry Pi OS no radio worked, and no page said why."""
    for n, (kind, soft) in enumerate((("wlan", 1), ("bluetooth", 0), ("bluetooth", 1))):
        radio = pi.root / f"sys/class/rfkill/rfkill{n}"
        radio.mkdir(parents=True)
        (radio / "type").write_text(f"{kind}\n")
        (radio / "soft").write_text(f"{soft}\n")
    pi.health.look()
    (text,) = pi.health.problems()
    assert "Bluetooth is switched off on the Pi" in text
    (pi.root / "sys/class/rfkill/rfkill2/soft").write_text("0\n")
    pi.health.look()  # Wi-Fi's own switch is nobody's business here
    assert pi.health.problems() == []

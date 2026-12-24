# SPDX-License-Identifier: GPL-3.0-only
"""SportPlus rowers with a Cardiofit console, with messages as Rudero's description gives them."""

import asyncio
from types import SimpleNamespace

import pytest

from oarlink.metrics import Counter, Live
from oarlink.rowers import cardiofit, registry
from oarlink.rowers.cardiofit import WHAT_ARE_YOU, CardiofitDecoder
from oarlink.sources.brand_ble import BrandRowerSource

ROWER = bytes.fromhex("4004521801010100b1")  # metric, levels 1 to 24
RATE_28 = bytes.fromhex("20300028000400010000007d")
STROKES_8 = bytes.fromhex("20200008000400010000004d")


def frame(*body):
    return bytes([*body, sum(body) & 0xFF])


def status(flags, number, distance, kcal=0, hr=0, changed=0, level=0):
    digits = bytes.fromhex(f"{number:04d}{distance:04d}{kcal:04d}")
    return frame(0x20, flags, *digits, hr, changed, level)


def rower():
    d = CardiofitDecoder()
    d.feed("c", ROWER, 0.0)
    return d


def test_the_numbers():
    d = rower()
    (rate,) = d.feed("c", RATE_28, 1.0)
    assert rate.live[Live.STROKE_RATE_SPM] == 28 and rate.counters[Counter.DISTANCE_M] == 40
    assert rate.counters[Counter.ENERGY_KCAL] == 1 and rate.heart_rate_bpm is None
    assert Counter.STROKES not in rate.counters  # not said yet, so not zero
    (strokes,) = d.feed("c", STROKES_8, 2.0)
    assert strokes.counters[Counter.STROKES] == 8 and strokes.live[Live.STROKE_RATE_SPM] == 28
    assert strokes.counters[Counter.ELAPSED_S] == 1
    (hr,) = d.feed("c", status(0x20, 9, 5, hr=131), 3.0)
    assert hr.heart_rate_bpm == 131


def test_two_messages_in_one_and_one_in_two():
    d = rower()
    assert len(d.feed("c", RATE_28 + STROKES_8, 1.0)) == 2
    assert d.feed("c", RATE_28[:7], 2.0) == []
    assert len(d.feed("c", RATE_28[7:], 2.1)) == 1


def test_what_is_not_understood_is_left_out():
    d = rower()
    assert d.feed("c", bytes.fromhex("2001050224f9"), 1.0) == []  # one of the console's unknown messages
    assert len(d.feed("c", RATE_28, 2.0)) == 1  # and the next one is read all the same
    assert d.feed("c", RATE_28[:-1] + b"\x00" + bytes(12), 3.0) == []
    pair = bytearray.fromhex("20010502f2ff20010502f200")  # not digits where distance and kcal are
    pair[-1] = sum(pair[:-1]) & 0xFF
    assert d.feed("c", bytes(pair), 4.0) == []


def test_pace_from_the_distance_and_zero_when_standing():
    d = rower()
    for second in range(61):  # 2.5 m/s: 10 m every 4 seconds
        flags, number = (0x30, 24) if second % 2 else (0x20, second // 3)
        (s,) = d.feed("c", status(flags, number, second // 4), float(second))
    assert s.live[Live.PACE_S_PER_500M] == pytest.approx(200, rel=0.03)
    assert s.live[Live.POWER_W] == pytest.approx(43.75, rel=0.1)
    (s,) = d.feed("c", status(0x30, 0, 15), 61.0)
    assert s.live[Live.PACE_S_PER_500M] == 0 and s.live[Live.POWER_W] == 0
    (s,) = d.feed("c", status(0x30, 20, 0), 62.0)  # started again on the console
    assert s.counters[Counter.DISTANCE_M] == 0 and s.live[Live.PACE_S_PER_500M] == 0


def test_no_sprint_from_the_first_steps():
    d = rower()
    paces = []
    for second, tens in enumerate([0, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4, 5]):  # as recorded: 20 m in 2 seconds
        (s,) = d.feed("c", status(0x30, 24, tens), float(second))
        paces.append(s.live[Live.PACE_S_PER_500M])
    assert paces[:5] == [0] * 5 and all(p == 0 or p > 90 for p in paces) and paces[-1] > 0


def test_an_imperial_console():
    d = CardiofitDecoder()
    d.feed("c", frame(0x40, 0x00, 0x52, 24, 1, 1, 1, 0), 0.0)
    (s,) = d.feed("c", status(0x30, 20, 100), 1.0)
    assert s.counters[Counter.DISTANCE_M] == pytest.approx(1609.344)


def test_running_at_a_level_and_the_console_may_change_it():
    d = rower()
    assert d.poll() == [bytes.fromhex("200109002a")]
    d.feed("c", status(0x30, 20, 1, changed=0x40, level=12), 1.0)
    assert d.poll() == [frame(0x20, 0x41, 12, 0)]  # confirmed once
    assert d.poll() == [frame(0x20, 0x01, 12, 0)]
    d.feed("c", status(0x30, 20, 1, changed=0x40, level=99), 2.0)  # there is no such level
    d.feed("c", ROWER, 3.0)  # said again every second: the level stays
    d.poll()
    assert d.poll() == [frame(0x20, 0x01, 12, 0)]


def test_a_brake_set_by_hand_gets_no_level():
    d = CardiofitDecoder()
    d.feed("c", frame(0x40, 0x04, 0x56, 24, 1, 1, 1, 0), 0.0)
    assert d.poll() == [frame(0x20, 0x01, 0, 0)]


@pytest.mark.parametrize("machine", [0x64, 0x78, 0x8C, 0xA0, 0x96, 0x86, 0x00])
def test_nothing_is_ever_sent_to_a_treadmill_or_a_bike(machine):
    d = CardiofitDecoder()
    assert d.poll() == [WHAT_ARE_YOU]  # only this, until it says what it is
    assert d.feed("c", RATE_28, 0.5) == [] and d.poll() == [WHAT_ARE_YOU]
    d.feed("c", frame(0x40, 0x04, machine, 200, 8, 15, 0, 0), 1.0)
    assert d.poll() == [] and d.feed("c", RATE_28, 2.0) == []


def test_only_when_chosen_in_settings():
    assert not [p for p in registry() if p.auto and p.matches("Cardiofit", [])]
    assert [p.id for p in registry() if p.matches("Cardiofit", [])] == ["cardiofit"]


def test_commands_ask_for_an_answer():
    """The console's characteristic takes writes with a response; other rowers' go without."""
    written = []

    class Client:
        is_connected = True
        services = SimpleNamespace(get_service=lambda u: u, get_characteristic=lambda u: u)

        async def start_notify(self, char, callback):
            self.callback = callback

        async def write_gatt_char(self, char, message, response):
            written.append((char, message, response))

    async def scenario():
        client, samples = Client(), []
        source = BrandRowerSource("hci0", protocols=[cardiofit.PROTOCOL])
        await source.serve(client, samples.append)
        await asyncio.sleep(0.05)
        client.callback(None, bytearray(ROWER + RATE_28))
        client.is_connected = False
        await asyncio.sleep(0.15)
        return samples

    samples = asyncio.run(scenario())
    assert written == [(cardiofit.PROTOCOL.write, WHAT_ARE_YOU, True)]
    assert samples[0].live[Live.STROKE_RATE_SPM] == 28

"""The sensors' batteries: levels, warnings, the ANT+ and Bluetooth readings (battery.py)."""

import asyncio
import logging

from oarlink import battery
from oarlink.battery import Batteries, ant_status


def test_levels_and_texts():
    b = Batteries(clock=lambda: 0.0)
    b.report("Polar H10", 85)
    b.report("Seat pod", 15)
    b.report("Tempe", None, "critical")
    b.report("Nothing", None, None)  # nothing known: not listed
    b.report("Odd", 255)  # 0xFF: not known, and no status either
    assert [x["name"] for x in b.all()] == ["Polar H10", "Seat pod", "Tempe"]
    assert {x["name"]: x["level"] for x in b.all()} == {
        "Polar H10": "ok",
        "Seat pod": "low",
        "Tempe": "critical",
    }
    assert b.notes() == [
        "Seat pod battery 15% is low: replace or charge it soon.",
        "Tempe battery is nearly empty: replace or charge it.",
    ]


def test_thresholds():
    b = Batteries()
    for pct, level in ((21, "ok"), (20, "low"), (11, "low"), (10, "critical"), (0, "critical")):
        b.report("x", pct)
        assert b.all()[0]["level"] == level
    b.report("y", None, "low")
    b.report("z", None, "good")
    levels = {x["name"]: x["level"] for x in b.all()}
    assert levels["y"] == "low" and levels["z"] == "ok"


def test_getting_worse_is_warned_once(caplog):
    caplog.set_level(logging.INFO, logger="oarlink.battery")
    b = Batteries()
    b.report("H10", 30)
    b.report("H10", 19)
    b.report("H10", 18)  # still low: no new warning
    b.report("H10", 9)
    b.report("H10", 100)  # a new battery
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [
        "H10 battery 19% is low: replace or charge it soon.",
        "H10 battery 9% is nearly empty: replace or charge it.",
    ]
    assert "H10 battery: 30%" in caplog.text
    assert "H10 battery is fine again (100%)" in caplog.text


def test_ant_status():
    assert ant_status(0x12) == "new"
    assert ant_status(0x23) == "good"
    assert ant_status(0x43) == "low"
    assert ant_status(0xD3) == "critical"  # the resolution bit (0x80) doesn't matter
    assert ant_status(0x03) is None  # 0: unknown
    assert ant_status(0x73) is None  # 7: invalid


class _Client:
    def __init__(self, level=None, notifies=True):
        self.level = level
        self.notifies = notifies
        self.callback = None

    async def read_gatt_char(self, uuid):
        assert uuid == battery.BATTERY_LEVEL
        if self.level is None:
            raise RuntimeError("no Battery service")
        return bytearray([self.level])

    async def start_notify(self, uuid, callback):
        if not self.notifies:
            raise RuntimeError("not notifiable")
        self.callback = callback


def test_bluetooth_battery_level():
    got = []
    client = _Client(77)
    asyncio.run(battery.follow_level(client, got.append))
    client.callback(None, bytearray([76]))
    assert got == [77, 76]

    got.clear()
    asyncio.run(battery.follow_level(_Client(None, notifies=False), got.append))
    assert got == [None]  # no Battery service: not known, and no error


def test_ant_strap_page_7():
    from oarlink.sources.heartrate_ant import AntHeartRateStrap

    async def main():
        got = []
        strap = AntHeartRateStrap(None, lambda *a: None, on_battery=lambda pct, st: got.append((pct, st)))
        strap._loop = asyncio.get_running_loop()
        strap.on_page([0x87, 64, 0x80, 0x33, 0, 0, 0, 60])  # page 7 with the toggle bit
        strap.on_page([0x04, 0, 0, 0, 0, 0, 0, 60])  # another page
        strap.on_page([0x07, 0xFF, 0, 0x43, 0, 0, 0, 60])  # percentage not known, status low
        await asyncio.sleep(0)
        assert got == [(64, "ok"), (None, "low")]

    asyncio.run(main())


def test_ant_temperature_page_82():
    from oarlink.sources.temperature_ant import AntTemperature

    async def main():
        got, temps = [], []
        sensor = AntTemperature(None, lambda c, t: temps.append(c), on_battery=got.append)
        sensor._loop = asyncio.get_running_loop()
        sensor._on_page([82, 0xFF, 0xFF, 0, 0, 0, 0x80, 0x22])
        sensor._on_page([1, 0, 0, 0, 0, 0, 0xEC, 0x05])
        await asyncio.sleep(0)
        assert got == ["good"]
        assert temps == [15.16]

    asyncio.run(main())


def test_low_batteries_go_into_the_session_findings(tmp_path):
    from oarlink.outputs.coach import CoachOutput

    out = CoachOutput(sessions_dir=tmp_path, seat_sensor="off", battery_notes=lambda: ["H10 battery 9% ..."])
    c = out.coach
    c.first_time, c.last_time, c.strokes_total = 100.0, 200.0, 50
    c.session_summary = lambda: {"findings": ["Steady."], "intervals": []}
    assert out.summary(100.0)["findings"] == ["Steady.", "H10 battery 9% ..."]


def test_what_the_sensors_said_is_kept_over_a_restart(tmp_path, caplog):
    path = tmp_path / "batteries.json"
    first = Batteries(clock=lambda: 1000.0, path=path)
    first.report("Tempe", None, "ok")
    first.report("Polar H10", 15)
    again = Batteries(clock=lambda: 2000.0, path=path)
    assert [(b["name"], b["time"]) for b in again.all()] == [("Polar H10", 1000), ("Tempe", 1000)]
    caplog.clear()
    again.report("Polar H10", 14)  # warned before the restart: not again
    assert "is low" not in caplog.text
    path.write_text("not json")
    assert Batteries(path=path).all() == []  # a damaged file: start afresh


def test_a_sensor_not_heard_for_days_is_marked_then_dropped(tmp_path):
    """18 Dec 2026: the strap's old name stayed in Settings beside its new one."""
    from oarlink import battery

    now = [1000.0]
    path = tmp_path / "batteries.json"
    b = Batteries(clock=lambda: now[0], path=path)
    b.report("ANT+ strap", 15, "low")
    b.report("ANT+ strap 50392", 60, "ok")
    now[0] += battery.STALE_S
    b.report("ANT+ strap 50392", 60, "ok")
    listed = {d["name"]: d["stale"] for d in b.all()}
    assert listed == {"ANT+ strap 50392": False}  # the line without a number goes (open point 14)
    assert b.low() == []  # not heard for days: no warning on the page or in the findings
    now[0] += battery.FORGET_S - battery.STALE_S
    assert [d["name"] for d in b.all()] == ["ANT+ strap 50392"]
    assert [d["name"] for d in Batteries(clock=lambda: now[0], path=path).all()] == ["ANT+ strap 50392"]


def test_a_strap_heard_over_ant_and_bluetooth_is_one_line():
    """Open point 14 (21 Dec 2026): the H10 was listed twice. Its ANT+ number 50392 is 0xC4D8,
    in its Bluetooth name Polar H10 07C4D837; a Garmin HRM carries its number as it is."""
    from oarlink.battery import Batteries

    now = [1000.0]
    b = Batteries(clock=lambda: now[0])
    b.report("ANT+ strap", 50, "ok")  # from before its number was known
    b.report("Polar H10 07C4D837", 60)
    now[0] = 1100.0
    b.report("ANT+ strap 50392", 55, "ok")
    b.report("HRM-Pro:123456", 80)
    now[0] = 1200.0
    b.report("ANT+ strap 123456", None, "low")
    b.report("Seat pod", 71)
    rows = {r["name"]: r for r in b.all()}
    assert sorted(rows) == ["HRM-Pro:123456", "Polar H10 07C4D837", "Seat pod"]
    assert rows["Polar H10 07C4D837"]["percent"] == 55  # the newer reading, from ANT+
    assert rows["HRM-Pro:123456"]["status"] == "low"

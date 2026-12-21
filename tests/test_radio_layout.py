"""Which radio does what: a radio per source, the apps' devices per dongle, and what fits."""

from __future__ import annotations

import pytest

from oarlink import radio_layout
from oarlink.radio import Adapter, plan
from oarlink.settings import Settings

BUILTIN = Adapter("hci0", 0, "B8:27:EB:00:00:01", usb=False)
DONGLE = Adapter("hci1", 1, "A8:29:DC:00:00:03", usb=True)
DONGLE2 = Adapter("hci2", 2, "50:91:E3:00:11:22", usb=True)  # a lower MAC: the first for the apps
ALL = [BUILTIN, DONGLE, DONGLE2]


def test_a_source_on_a_dongle_keeps_that_dongle_from_the_apps() -> None:
    p = plan(ALL, sources={"seat_pod": DONGLE2.mac})
    assert (p.central, p.peripheral, p.second) == (BUILTIN, DONGLE, None)
    assert p.source("seat_pod") == DONGLE2 and p.source("rower") == BUILTIN and p.source("strap") == BUILTIN
    assert p.source_radios == [BUILTIN, DONGLE2]
    assert p.peripherals == [DONGLE]


def test_a_source_named_on_the_built_in_radio_is_just_the_default() -> None:
    p = plan(ALL, sources={"strap": "built-in", "rower": ""})
    assert p.sources == {} and p.source("strap") == BUILTIN


def test_with_one_dongle_reading_the_apps_have_no_radio() -> None:
    p = plan([BUILTIN, DONGLE], sources={"rower": DONGLE.mac})
    assert (p.central, p.peripheral, p.source("rower")) == (BUILTIN, None, DONGLE)


def test_the_apps_radio_cannot_read_too() -> None:
    with pytest.raises(RuntimeError):
        plan(ALL, peripheral=DONGLE.mac, sources={"rower": DONGLE.mac})
    with pytest.raises(RuntimeError):
        plan(ALL, sources={"rower": "hci7"})


def settings(**outputs: bool) -> Settings:
    s = Settings()
    for key, value in outputs.items():
        setattr(s.outputs, key, value)
    return s


def test_rowing_apps_first_dongle_the_rest_the_second() -> None:
    s = settings(ftms=True, pm5=True, cps=True, heart_rate_sensor=True, smartrow_copy=True)
    lay = radio_layout.layout(s, ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [
        ("hci2", ["ftms", "pm5"]),
        ("hci1", ["bike", "hr_sensor", "smartrow_copy"]),
    ]


def test_the_second_dongle_only_for_a_device_of_its_own() -> None:
    # only a copy beside the rowing apps: a radio with only a copy would not start
    s = settings(ftms=True, pm5=False, smartrow_copy=True)
    lay = radio_layout.layout(s, ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [("hci2", ["ftms", "smartrow_copy"])]
    assert lay.plan.second is None


def test_capacity_counts_per_radio() -> None:
    s = settings(ftms=True, pm5=True, cps=True, heart_rate_sensor=True, smartrow_copy=True)
    s.heart_rate.ble_strap = True
    rows = {r["radio"]: r for r in radio_layout.capacity(s, ALL, "smartrow")}
    assert rows["hci0"]["role"] == "sources" and rows["hci0"]["items"] == ["Rower", "Bluetooth strap"]
    assert (rows["hci0"]["used"], rows["hci0"]["limit"], rows["hci0"]["exact"]) == (2, 6, False)
    assert (rows["hci2"]["items"], rows["hci2"]["limit"]) == (["FTMS rower", "PM5"], 3)
    assert (
        rows["hci1"]["items"] == ["Bike", "Heart rate sensor", "SmartRow copy"] and rows["hci1"]["over"] == []
    )


def test_too_much_on_one_dongle_shows() -> None:
    s = settings(ftms=True, pm5=True, cps=True, heart_rate_sensor=True, smartrow_copy=True)
    rows = radio_layout.capacity(s, [BUILTIN, DONGLE], "smartrow")
    apps = next(r for r in rows if r["role"] == "apps")
    assert apps["used"] == 5 and apps["over"] == ["Heart rate sensor", "SmartRow copy"]


def test_without_a_dongle_the_built_in_radio_offers_one() -> None:
    rows = radio_layout.capacity(settings(ftms=True, pm5=True), [BUILTIN], "s4")
    assert rows[0]["role"] == "apps" and rows[0]["limit"] == 1 and rows[0]["over"] == ["PM5"]


def test_no_radio_for_the_apps_or_sources_is_said() -> None:
    s = settings(ftms=True, pm5=False, smartrow_copy=False)
    s.radio.rower = DONGLE.mac
    rows = radio_layout.capacity(s, [BUILTIN, DONGLE], "smartrow")
    assert rows[-1]["label"] == "No radio for the apps" and rows[-1]["over"] == ["FTMS rower"]
    assert next(r for r in rows if r["radio"] == "hci1")["items"] == ["Rower"]
    rows = radio_layout.capacity(settings(ftms=True), [BUILTIN], "smartrow")  # one radio: apps only
    assert rows[-1]["label"] == "No radio for the sources"


def test_sources_counted_from_the_settings() -> None:
    s = Settings()
    s.heart_rate.ble_strap = True
    s.coach.enabled, s.coach.seat_sensor = True, "pod"
    assert radio_layout.wanted_sources(s, "s4") == ["strap", "seat_pod"]
    assert radio_layout.wanted_sources(s, "smartrow")[0] == "rower"

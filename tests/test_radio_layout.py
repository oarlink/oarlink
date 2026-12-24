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
    reads = rows["hci0"]["reads"]
    assert rows["hci0"]["apps"] is None and reads["items"] == ["Rower", "Bluetooth strap"]
    assert (reads["used"], reads["limit"], reads["shared"]) == (2, 6, False)
    assert (rows["hci2"]["apps"]["items"], rows["hci2"]["apps"]["limit"]) == (["FTMS rower", "PM5"], 3)
    assert rows["hci1"]["apps"]["items"] == ["Bike", "Heart rate sensor", "SmartRow copy"]
    assert rows["hci1"]["apps"]["over"] == [] and rows["hci1"]["reads"] is None


def test_too_much_on_one_dongle_shows() -> None:
    s = settings(ftms=True, pm5=True, cps=True, heart_rate_sensor=True, smartrow_copy=True)
    rows = radio_layout.capacity(s, [BUILTIN, DONGLE], "smartrow")
    apps = next(r["apps"] for r in rows if r["apps"])
    assert apps["used"] == 3 and apps["items"] == ["FTMS rower", "PM5", "Bike"] and apps["over"] == []
    assert rows[-1]["label"] == "No place left for the apps"
    assert radio_layout.no_place(rows) == ["Heart rate sensor", "SmartRow copy"]


def test_a_full_dongle_sends_a_device_to_the_other_one() -> None:
    # 21 Dec 2026 (UX review): the user says what to offer, Oarlink finds the room
    s = settings(ftms=True, pm5=True, cps=True, heart_rate_sensor=True, smartrow_copy=True)
    s.coach.enabled, s.coach.seat_sensor, s.outputs.seat_pod_copy = True, "pod", True
    lay = radio_layout.layout(s, ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [
        ("hci2", ["ftms", "pm5", "pod_copy"]),
        ("hci1", ["bike", "hr_sensor", "smartrow_copy"]),
    ]
    assert lay.unplaced == []


def test_where_it_fits_the_places_stay_as_before() -> None:
    s = settings(ftms=True, pm5=True, cps=True, smartrow_copy=True)
    lay = radio_layout.layout(s, ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [
        ("hci2", ["ftms", "pm5"]),
        ("hci1", ["bike", "smartrow_copy"]),
    ]


def test_a_copy_goes_beside_another_device_while_there_is_room() -> None:
    lay = radio_layout.layout(settings(ftms=True, pm5=True, smartrow_copy=True), ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [("hci2", ["ftms", "pm5", "smartrow_copy"])]
    assert lay.plan.second is None
    s = settings(ftms=True, pm5=True, cps=True, heart_rate_sensor=True, smartrow_copy=True)
    s.coach.enabled, s.coach.seat_sensor, s.outputs.seat_pod_copy = True, "pod", True
    s.outputs.ftms_bike = True
    lay = radio_layout.layout(s, [BUILTIN, DONGLE], "smartrow")
    assert lay.groups[0][1] == ["ftms", "pm5", "bike"]
    assert lay.unplaced == ["hr_sensor", "smartrow_copy", "pod_copy"]


def test_a_copy_needs_no_other_device() -> None:
    """24 Dec 2026, David: the SmartRow app's copy disappeared with FTMS and PM5 off."""
    alone = settings(ftms=False, pm5=False, smartrow_copy=True)
    lay = radio_layout.layout(alone, ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [("hci2", ["smartrow_copy"])]
    assert lay.unplaced == [] and lay.plan.second is None
    full = settings(ftms=True, pm5=True, smartrow_copy=True)
    full.coach.enabled, full.coach.seat_sensor, full.outputs.seat_pod_copy = True, "pod", True
    lay = radio_layout.layout(full, ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [
        ("hci2", ["ftms", "pm5", "smartrow_copy"]),
        ("hci1", ["pod_copy"]),
    ]


def test_the_heart_rate_sensor_needs_no_other_device() -> None:
    """24 Dec 2026, David: Oarlink HR for the SmartRow app beside its copy, without FTMS or PM5."""
    s = settings(ftms=False, pm5=False, heart_rate_sensor=True, smartrow_copy=False)
    for adapters, name in ((ALL, "hci2"), ([BUILTIN, DONGLE], DONGLE.name), ([BUILTIN], "hci0")):
        lay = radio_layout.layout(s, adapters, "smartrow")
        assert [(a.name, keys) for a, keys in lay.groups] == [(name, ["hr_sensor"])]
        assert lay.unplaced == []
    s.outputs.smartrow_copy = True
    lay = radio_layout.layout(s, ALL, "smartrow")
    assert [(a.name, keys) for a, keys in lay.groups] == [("hci2", ["hr_sensor", "smartrow_copy"])]


def test_the_built_in_radio_is_left_alone_for_a_copy_it_cannot_offer() -> None:
    lay = radio_layout.layout(settings(ftms=False, pm5=False, smartrow_copy=True), [BUILTIN], "smartrow")
    assert not any(keys for _, keys in lay.groups) and lay.unplaced == []
    assert lay.plan.peripheral is None and lay.plan.source("rower") == BUILTIN


def test_an_auto_rower_is_counted_but_said() -> None:
    s = settings(ftms=True, pm5=False, smartrow_copy=False)
    rows = radio_layout.capacity(s, ALL, "auto")
    assert rows[0]["reads"]["items"][0] == "Rower, if it is a Bluetooth one"


def test_one_radio_offers_one_device_and_reads_the_sources_too() -> None:
    s = settings(ftms=True, pm5=True, smartrow_copy=False)
    s.heart_rate.ble_strap = True
    lay = radio_layout.layout(s, [BUILTIN], "smartrow")
    assert lay.plan.shared and lay.plan.source("rower") == BUILTIN and lay.plan.source("strap") == BUILTIN
    row = radio_layout.capacity(s, [BUILTIN], "smartrow")[0]
    assert row["apps"]["limit"] == 1 and row["apps"]["over"] == ["PM5"]
    assert row["reads"] == {"items": ["Rower", "Bluetooth strap"], "used": 2, "limit": 1, "shared": True}


def test_one_radio_without_apps_stays_with_bluez() -> None:
    s = settings(ftms=False, pm5=False, smartrow_copy=False)
    lay = radio_layout.layout(s, [BUILTIN], "smartrow")
    assert (lay.plan.central, lay.plan.peripheral, lay.plan.shared) == (BUILTIN, None, False)
    assert lay.plan.source("rower") == BUILTIN


def test_no_radio_for_the_apps_is_said() -> None:
    s = settings(ftms=True, pm5=False, smartrow_copy=False)
    s.radio.rower = DONGLE.mac
    rows = radio_layout.capacity(s, [BUILTIN, DONGLE], "smartrow")
    assert rows[-1]["label"] == "No radio for the apps" and rows[-1]["missing"] == ["FTMS rower"]
    assert next(r for r in rows if r["radio"] == "hci1")["reads"]["items"] == ["Rower"]


def test_sources_counted_from_the_settings() -> None:
    s = Settings()
    s.heart_rate.ble_strap = True
    s.coach.enabled, s.coach.seat_sensor = True, "pod"
    assert radio_layout.wanted_sources(s, "s4") == ["strap", "seat_pod"]
    assert radio_layout.wanted_sources(s, "smartrow")[0] == "rower"

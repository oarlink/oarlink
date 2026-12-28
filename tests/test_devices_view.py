"""The Devices page's view (devices_view.py): a tile per role, the apps, the radios' places."""

from __future__ import annotations

from oarlink import devices_view
from oarlink.settings import Settings


def status(**kw):
    base = {
        "source": {"name": "SmartRow", "connected": True},
        "metrics": {
            "stroke_rate_spm": 24.4,
            "heart_rate_bpm": 138,
            "heart_rate_source": "ant_strap",
            "temperature_c": 15.6,
            "force_curve_n": [1, 2],
        },
        "outputs": {
            "ble": {
                "devices": [
                    {"label": "FTMS rower", "name": "Oarlink", "apps": 1, "state": "connected"},
                    {"label": "PM5", "name": "PM5 431099999", "apps": 0, "state": "advertising"},
                ]
            },
            "ANT+": {},
        },
    }
    base.update(kw)
    return base


ROWS = [
    {
        "radio": "hci0",
        "label": "Built-in radio",
        "apps": None,
        "reads": {"items": ["Rower", "Bluetooth strap"], "used": 2, "limit": 6, "shared": False},
    },
    {
        "radio": "hci2",
        "label": "Dongle 11:22",
        "apps": {"items": ["FTMS rower", "PM5"], "used": 2, "limit": 3, "over": []},
        "reads": None,
    },
]


def test_a_tile_per_role_and_the_apps():
    s = Settings()
    s.source.kind = "smartrow"
    batteries = [{"name": "Polar H10", "percent": 80, "level": "ok", "stale": False}]
    v = devices_view.build(status(), s, batteries, ROWS, [])
    rower, hr = v["devices"][0], v["devices"][1]
    assert (rower["name"], rower["state"], rower["level"]) == ("SmartRow", "Connected", "ok")
    assert "Via: Built-in radio" in rower["facts"] and "24 strokes a minute" in rower["facts"]
    assert (hr["name"], hr["state"]) == (
        "138 bpm",
        "From the ANT+ strap",
    ) and "Polar H10: Battery 80 %" in hr["facts"]
    assert [a["state"] for a in v["apps"]] == [
        "1 app connected",
        "Offered, no app yet",
        "Offered once your SmartRow is awake",  # its copy needs the pulley's own layout
        "Sending",
    ]
    assert (v["radios"]["apps_used"], v["radios"]["apps_limit"], v["radios"]["missing"]) == (2, 3, [])


def test_what_is_missing_says_what_to_do():
    s = Settings()
    s.source.kind = "pm5"
    st = status(source={"name": "looking for a rower", "connected": False}, metrics={"force_curve_n": []})
    st["outputs"].pop("ANT+")
    rows = [
        *ROWS,
        {
            "radio": None,
            "label": "No place left for the apps",
            "apps": None,
            "reads": None,
            "missing": ["Heart rate sensor"],
        },
    ]
    v = devices_view.build(st, s, [], rows, ["The SD card is full."])
    rower, hr = v["devices"][0], v["devices"][1]
    assert rower["level"] == "warn" and "pull the handle" in rower["state"]
    assert "Force curve: yes, the coach can work" in rower["facts"]  # a PM5 gives one
    assert hr["level"] == "warn" and "wet the electrodes, then put it on" in hr["state"]
    assert v["apps"][-1]["level"] == "warn" and "ANT+ stick not found" in v["apps"][-1]["state"]
    assert v["radios"]["missing"] == ["Heart rate sensor"] and v["problems"] == ["The SD card is full."]


def test_the_seat_and_room_show_only_when_used():
    s = Settings()
    s.coach.seat_sensor = "off"
    s.temperature.ant = False
    roles = [d["role"] for d in devices_view.build(status(), s, [], ROWS, [])["devices"]]
    assert roles == ["Rower", "Heart rate"]
    s.coach.seat_sensor = "pod"
    s.temperature.ant = True
    pod = {"name": "Seat pod", "percent": 12, "level": "low", "stale": False}
    tiles = devices_view.build(status(), s, [pod], ROWS, [])["devices"]
    assert [d["role"] for d in tiles] == ["Rower", "Heart rate", "Seat", "Room"]
    assert tiles[2]["level"] == "warn" and "Battery 12 %" in tiles[2]["facts"]
    assert tiles[3]["name"] == "15.6 °C"


def test_the_motion_sensor_shows_its_battery_and_not_as_a_strap():
    from oarlink import devices_view

    s = Settings()
    assert devices_view.motion_tile(s, [], 1000.0) is None
    s.witmotion.enabled = True
    assert "Not connected" in str(devices_view.motion_tile(s, [], 1000.0))
    b = {"name": "Motion sensor", "percent": 75, "status": None, "time": 900.0, "level": "ok"}
    tile = devices_view.motion_tile(s, [b], 1000.0)
    assert "Connected" in str(tile) and "Battery 75 %" in str(tile)
    assert "Battery" not in str(devices_view.heart_rate_tile({}, s, [b]))


def test_only_the_apps_count_as_no_place():
    rows = [
        {
            "radio": None,
            "label": "No radio for the sources",
            "apps": None,
            "reads": None,
            "missing": ["Rower"],
        },
        {
            "radio": None,
            "label": "No place left for the apps",
            "apps": None,
            "reads": None,
            "missing": ["PM5"],
        },
    ]
    r = devices_view.radios(rows)
    assert (r["missing"], r["no_radio"]) == (["PM5"], ["Rower"])


def test_a_rower_not_found_is_named_as_chosen_and_an_old_pod_reading_is_asleep():
    s = Settings()
    s.source.kind, s.coach.seat_sensor = "smartrow", "pod"
    st = status(source={"name": "looking for a rower", "connected": False}, time=10_000.0)
    pod = {"name": "Seat pod", "percent": 71, "level": "ok", "stale": False, "time": 1_000.0}
    tiles = devices_view.build(st, s, [pod], ROWS, [])["devices"]
    assert tiles[0]["name"] == "SmartRow"
    assert (tiles[2]["state"], tiles[2]["level"]) == ("Oarlink connects it at your first stroke", "off")


def test_the_signal_at_connection_shows_per_device():
    s = Settings()
    s.source.kind, s.coach.seat_sensor = "smartrow", "pod"
    pod = {"name": "Seat pod", "percent": 71, "level": "ok", "stale": False, "time": 0.0}
    tiles = devices_view.build(status(), s, [pod], ROWS, [], {"rower": -62, "strap": None, "seat_pod": -88})[
        "devices"
    ]
    assert "Good signal (-62 dBm)" in tiles[0]["facts"] and tiles[0]["signal_dbm"] == -62
    assert not any("dBm" in f for f in tiles[1]["facts"])
    assert "Weak signal (-88 dBm)" in tiles[2]["facts"]


def test_the_rowers_name_without_how_it_was_chosen():
    """22 Dec 2026: on the rower "(chosen automatically)" says nothing and fills the header."""
    from oarlink.devices_view import plain_name
    from oarlink.web import page_status

    assert (
        plain_name("SmartRow (chosen automatically)") == "SmartRow"
        and plain_name("looking for a rower") == ""
    )
    page = page_status({"source": {"name": "smartrow (chosen automatically)", "connected": True}}, None)
    assert page["pulley"] == "SmartRow"
    assert (
        page_status({"source": {"name": "looking for a rower", "connected": False}}, None)["pulley"] is None
    )


def test_a_smartrow_found_by_itself_has_a_force_curve():
    """The Devices page said "No force curve" for it between strokes: it went by the setting, auto."""
    st = status(
        source={"name": "SmartRow (chosen automatically)", "connected": True}, metrics={"force_curve_n": []}
    )
    tile = devices_view.rower_tile(st, Settings(), None)
    assert tile["name"] == "SmartRow" and any("the coach can work" in f for f in tile["facts"])
    st = status(source={"name": "looking for a rower", "connected": False}, metrics={"force_curve_n": []})
    assert not any("orce curve" in f for f in devices_view.rower_tile(st, Settings(), None)["facts"])


def test_the_smartrow_copy_is_listed_before_it_can_be_offered():
    """22 Dec 2026: it needs the pulley's own layout, so it was missing from the list until then."""
    s = Settings()
    s.outputs.smartrow_copy = True

    def names(st):
        return [a["what"] for a in devices_view.apps_list(st, s)]

    st = status(source={"name": "looking for a rower", "connected": False})
    (row,) = [a for a in devices_view.apps_list(st, s) if a["what"] == "copy of the pulley"]
    assert row["name"] == "SmartRow" and "awake" in row["state"]
    st["outputs"]["ble"]["devices"].append({"label": "copy of the pulley", "name": "SmartRow", "apps": 0})
    assert names(st).count("copy of the pulley") == 1  # offered now: once, with its own state
    st["outputs"]["ble"]["devices"] = []  # the only thing on the radio (24 Dec 2026)
    assert names(st).count("copy of the pulley") == 1
    st["outputs"]["ble"]["sets"] = False  # the built-in radio can't offer it
    assert "copy of the pulley" not in names(st)
    other = status(source={"name": "WaterRower S4 (chosen automatically)", "connected": True})
    assert "copy of the pulley" not in names(other)  # another rower: there is no pulley to copy
    s.outputs.smartrow_copy = False
    assert "copy of the pulley" not in names(
        status(source={"name": "looking for a rower", "connected": False})
    )

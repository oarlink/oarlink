# SPDX-License-Identifier: GPL-3.0-only
"""What Oarlink is connected to, per role, for the Devices page and the setup's last check.

UX review of 21 Dec 2026 (U1): the state was spread over the header, a table in Settings, the
problem bar, the battery bar and a line about the dongles. This puts it in one place: a tile per
role (rower, heart rate, seat, room), what Oarlink offers the apps, and the radios' places.
Pure: it takes the status (app.App.status_dict), the settings, the batteries and the radio rows
(radio_layout.capacity) and returns plain JSON.
"""

from __future__ import annotations

from typing import Any

from .settings import Settings

CURVE_KINDS = ("smartrow", "pm5", "pm_usb", "flywheel")  # rowers that give a force curve
HEART_RATE_FROM = {
    "ant_strap": "From the ANT+ strap",
    "ble_strap": "From the Bluetooth strap",
    "pm5_app": "Through ErgData",
    "rower": "From the rower",
}
OTHER_BATTERIES = ("Seat pod", "Temperature sensor", "Motion sensor")
MOTION_SEEN_S = 660.0  # the motion sensor is asked every 5 minutes
SEEN_S = 300.0  # a battery read this recently: the device is there now
KIND_NAMES = {
    "auto": "Rower",
    "smartrow": "SmartRow",
    "s4": "WaterRower S4",
    "pm5": "Concept2 PM5",
    "pm_usb": "Concept2 on USB",
    "ftms": "Bluetooth rower",
    "commodule": "WaterRower ComModule",
    "flywheel": "Flywheel sensor",
    "waterrower_a1": "WaterRower A1",
    "fdf": "First Degree Fitness",
    "ble_rower": "Rower",  # one of the brands below, found by itself
    "domyos": "Domyos",
    "echelon": "Echelon",
    "fitshow": "FitShow",
    "iconsole": "iConsole",
    "kettler": "Kettler Coach S",
    "fitplus": "Merach",
    "nordictrack": "NordicTrack",
    "pafers": "Pafers",
    "proform": "ProForm",
    "proform_750r": "ProForm 750R",
    "proform_sport_rl": "ProForm Sport RL",
    "proform_pfrw48120": "ProForm Sport RL",
    "skandika": "Skandika Venn",
    "sportsplus": "SportPlus",
    "cardiofit": "SportPlus",
    "sportstech": "Sportstech",
}

# What gets a rower to show up, on every page that waits for one: Live, Devices and the first setup
WAKE = {
    "smartrow": "Pull the handle once to wake the SmartRow",
    "s4": "Press a key on the monitor to wake it",
    "pm5": "Press a button on the monitor, or pull the handle once",
    "pm_usb": "Press a button on the monitor, or pull the handle once",
    "fdf": "Turn on the monitor, with its USB cable in the Pi",
}
WAKE_ANY = "Pull the handle once, or turn on the rower's monitor"


def wake_hint(kind: str) -> str:
    """For the kind of rower in the settings; one that fits them all while Oarlink finds it by itself."""
    return WAKE.get(kind, WAKE_ANY)


def signal_text(dbm: int) -> str:
    """How a signal reads, each a sentence of its own to translate: good from -70 dBm, fair to -85, weak
    below (the pod worked at -92 on 21 Dec 2026, with a gap now and then)."""
    if dbm >= -70:
        return f"Good signal ({dbm} dBm)"
    if dbm >= -85:
        return f"Fair signal ({dbm} dBm)"
    return f"Weak signal ({dbm} dBm)"


def _battery(batteries: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return next((b for b in batteries if b.get("name") == name), None)


def _battery_fact(b: dict[str, Any] | None) -> str | None:
    if b is None or b.get("percent") is None:
        return None
    said = f"Battery {b['percent']} %"
    return f"{said} (not seen lately)" if b.get("stale") else said


def _tile(
    role: str, name: str, state: str, level: str, facts: list[str | None], fix: tuple[str, str] | None
) -> dict[str, Any]:
    return {
        "role": role,
        "name": name,
        "state": state,
        "level": level,  # ok | warn | off
        "facts": [f for f in facts if f],
        "fix": {"label": fix[0], "href": fix[1]} if fix else None,
    }


def plain_name(name: str) -> str:
    """The rower's name for a page: without "(chosen automatically)"; empty while none is found yet."""
    name = name.removesuffix(" (chosen automatically)")
    return "" if name == "looking for a rower" else name


def rower_tile(status: dict[str, Any], s: Settings, radio_label: str | None) -> dict[str, Any]:
    source = status.get("source") or {}
    m = status.get("metrics") or {}
    connected = bool(source.get("connected"))
    kind = s.source.kind
    found = plain_name(str(source.get("name") or "")) if connected else ""
    name = found or KIND_NAMES[kind]
    # chosen automatically: the rower found says it, not the setting
    curve = bool(m.get("force_curve_n")) or kind in CURVE_KINDS or found.lower() in CURVE_KINDS
    facts = [
        radio_label,
        ("Force curve: yes, the coach can work" if curve else "No force curve: the coach stays quiet")
        if connected or curve
        else None,
        f"{round(m['stroke_rate_spm'])} strokes a minute" if connected and m.get("stroke_rate_spm") else None,
    ]
    if connected:
        state, level = "Connected", "ok"
    else:
        state, level = f"Looking for it… {wake_hint(kind)}", "warn"
    return _tile("Rower", name, state, level, facts, ("Other rower", "/settings#rower"))


def heart_rate_tile(status: dict[str, Any], s: Settings, batteries: list[dict[str, Any]]) -> dict[str, Any]:
    m = status.get("metrics") or {}
    bpm, source = m.get("heart_rate_bpm"), m.get("heart_rate_source")
    straps = [b for b in batteries if b.get("name") not in OTHER_BATTERIES]
    wanted = s.heart_rate.ant_strap or s.heart_rate.ble_strap
    names = " or ".join(
        n for n, on in (("ANT+", s.heart_rate.ant_strap), ("Bluetooth", s.heart_rate.ble_strap)) if on
    )
    facts = [_battery_fact(b) and f"{b['name']}: {_battery_fact(b)}" for b in straps]
    if bpm:
        return _tile(
            "Heart rate",
            f"{bpm} bpm",
            HEART_RATE_FROM.get(str(source), "From a strap"),
            "ok",
            facts,
            ("Change", "/settings#heart-rate"),
        )
    if not wanted:
        return _tile("Heart rate", "No strap", "Turned off", "off", [], ("Turn on", "/settings#heart-rate"))
    return _tile(
        "Heart rate",
        "Strap",
        f"Looking for your {names} strap… wet the electrodes, then put it on",
        "warn",
        facts,
        ("Change", "/settings#heart-rate"),
    )


def seat_tile(
    s: Settings, batteries: list[dict[str, Any]], radio_label: str | None, now: float
) -> dict[str, Any] | None:
    """The seat sensor: a Quiske pod or a TF-Luna lidar. With "auto", only once a pod was seen."""
    sensor = s.coach.seat_sensor
    if not s.coach.enabled or sensor == "off":
        return None
    if sensor.startswith("/dev/"):
        return _tile("Seat", "Lidar", "On", "ok", [f"TF-Luna on {sensor}"], ("Change", "/settings#sensors"))
    b = _battery(batteries, "Seat pod")
    if sensor == "auto" and b is None:
        return None
    seen = b is not None and now - float(b.get("time") or 0) < SEEN_S
    low = b is not None and b.get("level") in ("low", "critical")
    # the pod is always on; Oarlink connects it only while rowing, to spare its battery (seat_pod.py)
    state = "Connected" if seen else "Oarlink connects it at your first stroke"
    return _tile(
        "Seat",
        "Seat pod",
        state,
        "warn" if low else "ok" if seen else "off",
        [_battery_fact(b), radio_label],
        ("Change", "/settings#sensors"),
    )


def motion_tile(s: Settings, batteries: list[dict[str, Any]], now: float) -> dict[str, Any] | None:
    """The WitMotion sensor, when turned on: its battery is asked every few minutes while connected."""
    if not s.witmotion.enabled:
        return None
    b = _battery(batteries, "Motion sensor")
    seen = b is not None and now - float(b.get("time") or 0) < MOTION_SEEN_S
    low = b is not None and b.get("level") in ("low", "critical")
    return _tile(
        "Motion",
        "WitMotion sensor",
        "Connected" if seen else "Not connected: switch the sensor on",
        "warn" if low or not seen else "ok",
        [_battery_fact(b)],
        ("Change", "/settings#sensors"),
    )


def room_tile(status: dict[str, Any], s: Settings, batteries: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not s.temperature.ant:
        return None
    t = (status.get("metrics") or {}).get("temperature_c")
    b = _battery(batteries, "Temperature sensor")
    if t is None:
        return _tile(
            "Room",
            "Temperature sensor",
            "Not seen yet",
            "warn",
            ["ANT+"],
            ("Turn off", "/settings#heart-rate"),
        )
    return _tile("Room", f"{t:.1f} °C", "Temperature sensor", "ok", ["ANT+", _battery_fact(b)], None)


def _copy_to_come(status: dict[str, Any], s: Settings, ble: dict[str, Any]) -> bool:
    """The copy of the pulley is on, but not offered yet: no SmartRow has connected so far."""
    if not s.outputs.smartrow_copy or s.source.kind not in ("auto", "smartrow") or "devices" not in ble:
        return False
    if ble.get("sets") is False:
        return False  # the built-in radio can't offer a copy
    if any("pulley" in str(d.get("label")) or "SmartRow" in str(d.get("label")) for d in ble["devices"]):
        return False  # there, or listed as without a place
    source = status.get("source") or {}
    found = plain_name(str(source.get("name") or ""))
    return not source.get("connected") or found.lower() == "smartrow"


def apps_list(status: dict[str, Any], s: Settings) -> list[dict[str, Any]]:
    """What Oarlink offers the apps, each with whether an app is connected."""
    outputs = status.get("outputs") or {}
    out: list[dict[str, Any]] = []
    ble = outputs.get("ble") or {}
    for d in ble.get("devices") or []:
        apps = int(d.get("apps") or 0)
        state = d.get("state") or ""
        if state == "no place":
            text, level = "No place left on the dongles", "warn"
        elif apps:
            text, level = f"{apps} app{'s' if apps > 1 else ''} connected", "ok"
        else:
            text, level = "Offered, no app yet", "off"
        out.append(
            {"name": d.get("name") or d.get("label"), "what": d.get("label"), "state": text, "level": level}
        )
    if _copy_to_come(status, s, ble):
        # Its layout is taken from the pulley itself, so it is there only once that has connected
        # (22 Dec 2026, David: why isn't the SmartRow copy in the list?)
        out.append(
            {
                "name": "SmartRow",
                "what": "copy of the pulley",
                "state": "Offered once your SmartRow is awake",
                "level": "off",
            }
        )
    if ble.get("failed"):
        out.append(
            {
                "name": "Bluetooth for apps",
                "what": "",
                "state": f"Did not start: {ble['failed']}",
                "level": "warn",
            }
        )
    if s.outputs.ant:
        ant = outputs.get("ANT+")
        if ant is None or (isinstance(ant, dict) and ant.get("failed")):
            why = ant.get("failed") if isinstance(ant, dict) else None
            out.append(
                {
                    "name": "ANT+ rower",
                    "what": "Garmin and other watches",
                    "state": "ANT+ stick not found: plug it in, or turn ANT+ off"
                    + (f" ({why})" if why else ""),
                    "level": "warn",
                }
            )
        else:
            out.append(
                {"name": "ANT+ rower", "what": "Garmin and other watches", "state": "Sending", "level": "ok"}
            )
    return out


def radios(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The radios' places for the apps, from radio_layout.capacity()."""
    used = sum((r["apps"] or {}).get("used", 0) for r in rows)
    limit = sum((r["apps"] or {}).get("limit", 0) for r in rows)
    missing = [x for r in rows if r.get("missing") and "apps" in r["label"] for x in r["missing"]]
    no_radio = [x for r in rows if r.get("missing") and "sources" in r["label"] for x in r["missing"]]
    return {"rows": rows, "apps_used": used, "apps_limit": limit, "missing": missing, "no_radio": no_radio}


def build(
    status: dict[str, Any],
    s: Settings,
    batteries: list[dict[str, Any]],
    radio_rows: list[dict[str, Any]],
    problems: list[str],
    signals: dict[str, int | None] | None = None,
) -> dict[str, Any]:
    signals = signals or {}

    def radio_of(item: str) -> str | None:
        for r in radio_rows:
            if item in ((r.get("reads") or {}).get("items") or []):
                return f"Via: {r['label']}"
        return None

    rower_radio = radio_of("Rower") or radio_of("Rower, if it is a Bluetooth one")
    tiles = [
        rower_tile(
            status,
            s,
            rower_radio if s.source.kind != "auto" or (status.get("source") or {}).get("connected") else None,
        ),
        heart_rate_tile(status, s, batteries),
        seat_tile(s, batteries, radio_of("Seat pod"), float(status.get("time") or 0)),
        motion_tile(s, batteries, float(status.get("time") or 0)),
        room_tile(status, s, batteries),
    ]
    # the signal each Bluetooth device had when Oarlink last connected to it (open point 13)
    for tile, role in ((tiles[0], "rower"), (tiles[1], "strap"), (tiles[2], "seat_pod")):
        dbm = signals.get(role)
        if tile is not None and isinstance(dbm, int):
            said = signal_text(dbm)
            tile["facts"].append(f"Bluetooth strap: {said}" if role == "strap" else said)
            tile["signal_dbm"] = dbm
    return {
        "devices": [t for t in tiles if t is not None],
        "apps": apps_list(status, s),
        "radios": radios(radio_rows),
        "problems": problems,
    }


ROLE_LABELS = {"rower": "Rower", "strap": "Heart rate strap", "seat_pod": "Seat pod"}


def known_list(known: Any, s: Settings) -> list[dict[str, Any]]:
    """My devices (known_devices.KnownDevices): what Oarlink has used, newest first, and whether a
    setting holds on to it (only that one is used then)."""
    held = {
        "rower": s.source.rower_address.upper(),
        "strap": s.heart_rate.strap_address.upper(),
        "seat_pod": s.coach.seat_pod_address.upper(),
    }
    out = []
    for role, label in ROLE_LABELS.items():
        for e in sorted(known.entries(role), key=lambda e: -e["last"]):
            out.append(
                {
                    "role": role,
                    "role_label": label,
                    "name": e["name"] or e["address"],
                    "address": e["address"],
                    "by": e["by"],
                    "key": e["address"] if e["by"] == "address" else e["name"],
                    "last": e["last"],
                    "only_this": bool(e["address"]) and e["address"] == held[role],
                }
            )
    return out

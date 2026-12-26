# SPDX-License-Identifier: GPL-3.0-only
"""What goes on which Bluetooth radio, for the start and for the Settings page.

One place decides which devices Oarlink offers the apps on which dongle, and which radio reads
which source, so the Settings page shows what Oarlink will do (open point 14, 21 Dec 2026).
Each device offered to apps is one advertising set: a UB500 holds three, the built-in radio one
(radio.APP_PLACES_*). Sources are read over BlueZ: the built-in radio read 6 and a dongle 3 without
loss in the radio test (radio.SOURCES_TESTED).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any

from . import radio
from .settings import BRAND_KINDS, Settings

ROWING = ("ftms", "pm5")  # the rowing apps' devices: on the first dongle while it has room
COPIES = ("smartrow_copy", "pod_copy")  # pulley_copy, pod_copy: only a dongle can offer them
LABELS = {
    "ftms": "FTMS rower",
    "pm5": "PM5",
    "bike": "Bike",
    "hr_sensor": "Heart rate sensor",
    "smartrow_copy": "SmartRow copy",
    "pod_copy": "Quiske copy",
    "rower": "Rower",
    "strap": "Bluetooth strap",
    "seat_pod": "Seat pod",
}
BLE_ROWERS = ("auto", "smartrow", "ftms", "commodule", "pm5", *BRAND_KINDS)


@dataclass
class Layout:
    plan: radio.Plan
    groups: list[tuple[radio.Adapter, list[str]]] = field(default_factory=list)  # apps: radio, device keys
    unplaced: list[str] = field(default_factory=list)  # wanted for apps, but no radio for them


def wanted_for_apps(s: Settings, kind: str | None = None) -> list[str]:
    """The devices Oarlink offers the apps over Bluetooth, in the order they are placed."""
    o = s.outputs
    kind = kind or s.source.kind
    out = [k for k in ROWING if getattr(o, k)]
    if o.cps or o.csc or o.ftms_bike:
        out.append("bike")
    if o.heart_rate_sensor:
        out.append("hr_sensor")
    if o.smartrow_copy and kind in ("auto", "smartrow"):
        out.append("smartrow_copy")
    if o.seat_pod_copy and s.coach.enabled and s.coach.seat_sensor == "pod":
        out.append("pod_copy")
    return out


def wanted_sources(s: Settings, kind: str | None = None) -> list[str]:
    """The sources read over Bluetooth."""
    out = []
    if (kind or s.source.kind) in BLE_ROWERS:
        out.append("rower")
    if s.heart_rate.ble_strap:
        out.append("strap")
    if s.coach.enabled and (s.coach.seat_sensor == "pod" or s.coach.pod_beside):
        out.append("seat_pod")
    return out


def source_specs(s: Settings) -> dict[str, str]:
    return {"rower": s.radio.rower, "strap": s.radio.strap, "seat_pod": s.radio.seat_pod}


def layout(s: Settings, adapters: list[radio.Adapter], kind: str | None = None) -> Layout:
    """The radio plan for these settings, and the apps' devices per radio."""
    r = s.radio
    plan = radio.plan(adapters, r.central, r.peripheral, r.second_peripheral, source_specs(s))
    apps = wanted_for_apps(s, kind)
    if all(k in COPIES for k in apps) and not any(a.usb for a in (plan.peripheral, plan.second) if a):
        apps = []  # only copies and no dongle: nothing the built-in radio could offer
    if plan.peripheral is None:
        return Layout(plan, [], apps)
    if plan.shared and not apps:
        # one radio and nothing for apps: BlueZ keeps it and reads the sources as usual
        return Layout(radio.Plan(plan.peripheral, None, sources=plan.sources))
    if not plan.peripheral.usb:
        # the built-in radio has no advertising sets: it offers one device, the one the settings
        # choose (outputs.one_radio_profile), so everything goes to it and capacity() says what's over
        return Layout(dataclasses.replace(plan, second=None), [(plan.peripheral, apps)])
    radios = [a for a in (plan.peripheral, plan.second) if a is not None]
    groups, unplaced = place(apps, radios)
    used = [(a, g) for a, g in groups if g]
    second = plan.second if any(a is plan.second for a, _ in used) else None
    return Layout(dataclasses.replace(plan, second=second), used or [(plan.peripheral, [])], unplaced)


Groups = list[tuple[radio.Adapter, list[str]]]


def place(apps: list[str], radios: list[radio.Adapter]) -> tuple[Groups, list[str]]:
    """Put each device for apps on a dongle with a free place, so the user only says what Oarlink
    offers (UX review of 21 Dec 2026: no radio choices for apps). Where it fits, the places stay as
    before, so a watch that paired finds its device where it was: the rowing apps' devices on the
    first dongle, the cycling profiles and the heart rate sensor on the second (17 Dec 2026: the
    rowing apps keep the first dongle's room), the copies on the last. A full dongle sends a device
    to the other one. A copy goes beside another device while there is room, so one dongle does for
    most; else on a dongle of its own (24 Dec 2026, David: the SmartRow app's copy without FTMS or
    PM5). What fits nowhere is returned as unplaced."""
    groups: Groups = [(a, []) for a in radios]
    room = {a.name: radio.APP_PLACES_DONGLE if a.usb else radio.APP_PLACES_BUILT_IN for a in radios}
    unplaced: list[str] = []
    rowing = [k for k in apps if k in ROWING]
    others = [k for k in apps if k not in ROWING and k not in COPIES]
    copies = [k for k in apps if k in COPIES]

    def put(key: str, order: Groups) -> None:
        for a, g in order:
            if len(g) < room[a.name]:
                g.append(key)
                return
        unplaced.append(key)

    for k in rowing:
        put(k, groups)
    for k in others:
        put(k, groups[::-1] if rowing else groups)
    for k in copies:
        put(k, [x for x in groups[::-1] if x[1]] + [x for x in groups if not x[1]])
    return groups, unplaced


def label(a: radio.Adapter) -> str:
    return "Built-in radio" if not a.usb else f"Dongle {(a.mac or a.name)[-5:]}"


def capacity(s: Settings, adapters: list[radio.Adapter], kind: str | None = None) -> list[dict[str, Any]]:
    """Per radio: what it offers the apps and what it reads, and how much fits; for Settings.
    Each row: radio, mac, label, apps {items, used, limit, over} or None, reads {items, used,
    limit, shared} or None; then a row with `missing` for what has no radio at all."""
    lay = layout(s, adapters, kind)
    plan, sources = lay.plan, wanted_sources(s, kind)
    # "Let Oarlink find it" may end on a USB rower, which needs no radio: counted, but said (UX review U3)
    auto = (kind or s.source.kind) == "auto"
    names = dict(LABELS, rower="Rower, if it is a Bluetooth one") if auto else LABELS
    rows: list[dict[str, Any]] = []
    for a in adapters:
        row: dict[str, Any] = {"radio": a.name, "mac": a.mac, "label": label(a), "apps": None, "reads": None}
        group = next((g for adapter, g in lay.groups if adapter.name == a.name), None)
        if group is not None:
            limit = radio.APP_PLACES_DONGLE if a.usb else radio.APP_PLACES_BUILT_IN
            row["apps"] = {
                "items": [LABELS[k] for k in group],
                "used": len(group),
                "limit": limit,
                "over": [LABELS[k] for k in group[limit:]],
            }
        reads = [k for k in sources if (src := plan.source(k)) is not None and src.name == a.name]
        if any(x.name == a.name for x in plan.source_radios):
            together = group is not None
            row["reads"] = {
                "items": [names[k] for k in reads],
                "used": len(reads),
                "limit": radio.SOURCES_TESTED_SHARED if together else radio.SOURCES_TESTED[a.usb],
                "shared": together,
            }
        rows.append(row)
    missing_apps = [LABELS[k] for k in lay.unplaced]
    title = "No place left for the apps" if plan.peripheral is not None else "No radio for the apps"
    missing_sources = [names[k] for k in sources if plan.source(k) is None]
    if missing_apps:
        rows.append(_missing(title, missing_apps))
    if missing_sources:
        rows.append(_missing("No radio for the sources", missing_sources))
    return rows


def no_place(rows: list[dict[str, Any]]) -> list[str]:
    """Everything that has no place, from capacity()."""
    out: list[str] = []
    for r in rows:
        out += r.get("missing") or (r["apps"] or {}).get("over") or []
    return out


def _missing(title: str, items: list[str]) -> dict[str, Any]:
    return {"radio": None, "mac": None, "label": title, "apps": None, "reads": None, "missing": items}

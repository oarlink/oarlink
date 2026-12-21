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

ROWING = ("ftms", "pm5")  # the rowing apps' devices: on the first dongle
COPIES = ("smartrow_copy", "pod_copy")  # offered on the last radio for apps (pulley_copy, pod_copy)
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
BLE_ROWERS = ("auto", "smartrow", "ftms", "pm5", *BRAND_KINDS)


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
    if o.heart_rate_sensor and (o.ftms or o.pm5):
        out.append("hr_sensor")
    if out and o.smartrow_copy and kind in ("auto", "smartrow"):
        out.append("smartrow_copy")
    if out and o.seat_pod_copy and s.coach.enabled and s.coach.seat_sensor == "pod":
        out.append("pod_copy")
    return out


def wanted_sources(s: Settings, kind: str | None = None) -> list[str]:
    """The sources read over Bluetooth."""
    out = []
    if (kind or s.source.kind) in BLE_ROWERS:
        out.append("rower")
    if s.heart_rate.ble_strap:
        out.append("strap")
    if s.coach.enabled and s.coach.seat_sensor == "pod":
        out.append("seat_pod")
    return out


def source_specs(s: Settings) -> dict[str, str]:
    return {"rower": s.radio.rower, "strap": s.radio.strap, "seat_pod": s.radio.seat_pod}


def layout(s: Settings, adapters: list[radio.Adapter], kind: str | None = None) -> Layout:
    """The radio plan for these settings, and the apps' devices per radio."""
    r = s.radio
    plan = radio.plan(adapters, r.central, r.peripheral, r.second_peripheral, source_specs(s))
    apps = wanted_for_apps(s, kind)
    if plan.peripheral is None:
        return Layout(plan, [], apps)
    if plan.shared and not apps:
        # one radio and nothing for apps: BlueZ keeps it and reads the sources as usual
        return Layout(radio.Plan(plan.peripheral, None, sources=plan.sources))
    rowing = [k for k in apps if k in ROWING]
    rest = [k for k in apps if k not in ROWING]
    # The second dongle only when the cycling profiles, the heart rate sensor or the copies would
    # share the first with the rowing apps' devices: the rowing apps keep the first dongle's room
    # (17 Dec 2026: with the pulley's copy waiting there, a second app found no place).
    # A copy is added later to the last radio's output, which needs a device of its own to start
    # with: a second dongle with only copies on it would not start.
    if plan.second is not None and rowing and any(k not in COPIES for k in rest):
        return Layout(plan, [(plan.peripheral, rowing), (plan.second, rest)])
    first = plan.peripheral
    return Layout(dataclasses.replace(plan, second=None), [(first, apps)])


def label(a: radio.Adapter) -> str:
    return "Built-in radio" if not a.usb else f"Dongle {(a.mac or a.name)[-5:]}"


def capacity(s: Settings, adapters: list[radio.Adapter], kind: str | None = None) -> list[dict[str, Any]]:
    """Per radio: what it offers the apps and what it reads, and how much fits; for Settings.
    Each row: radio, mac, label, apps {items, used, limit, over} or None, reads {items, used,
    limit, shared} or None; then a row with `missing` for what has no radio at all."""
    lay = layout(s, adapters, kind)
    plan, sources = lay.plan, wanted_sources(s, kind)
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
                "items": [LABELS[k] for k in reads],
                "used": len(reads),
                "limit": radio.SOURCES_TESTED_SHARED if together else radio.SOURCES_TESTED[a.usb],
                "shared": together,
            }
        rows.append(row)
    missing_apps = [LABELS[k] for k in lay.unplaced]
    missing_sources = [LABELS[k] for k in sources if plan.source(k) is None]
    if missing_apps:
        rows.append(_missing("No radio for the apps", missing_apps))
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

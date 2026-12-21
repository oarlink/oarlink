"""My devices (known_devices.py): by address when it stays, by name when it changes."""

from __future__ import annotations

import json

from oarlink.known_devices import KnownDevices, rotates

PULLEY = "E1:2B:3C:4D:5E:6F"  # random static (11): stays
PHONE = "5A:11:22:33:44:55"  # resolvable private (01): changes
PHONE_LATER = "6B:99:88:77:66:55"


def test_which_addresses_change():
    assert not rotates(PULLEY) and rotates(PHONE)
    assert not rotates(PHONE, "public")  # a public address can start with any bits
    assert rotates("1A:00:00:00:00:01", "random") and not rotates("1A:00:00:00:00:01")


def test_a_phone_is_known_by_its_name_a_pulley_by_its_address(tmp_path):
    k = KnownDevices(tmp_path / "known-devices.json")
    k.remember("rower", PULLEY, "SmartRow 1234")
    k.remember("rower", PHONE, "SmartRow app")
    assert k.knows("rower", PULLEY, "something else")
    assert k.knows("rower", PHONE_LATER, "SmartRow app")
    assert not k.knows("rower", "E1:00:00:00:00:00", "SmartRow 9999")
    again = KnownDevices(tmp_path / "known-devices.json")
    assert [(e["name"], e["by"]) for e in again.entries("rower")] == [
        ("SmartRow 1234", "address"),
        ("SmartRow app", "name"),
    ]


def test_forget_one_or_all(tmp_path):
    k = KnownDevices(tmp_path / "known-devices.json")
    k.remember("strap", "A0:9E:1A:00:00:01", "Polar H10 A")
    k.remember("strap", "A0:9E:1A:00:00:02", "Polar H10 B")
    assert k.forget("strap", "a0:9e:1a:00:00:01") and [e["name"] for e in k.entries("strap")] == [
        "Polar H10 B"
    ]
    assert k.forget("strap") and k.entries("strap") == []
    assert not k.forget("strap")


def test_the_old_strap_file_is_taken_over(tmp_path):
    (tmp_path / "heart-rate-straps.json").write_text(
        json.dumps({"straps": {"A0:9E:1A:00:00:01": "Polar H10"}})
    )
    k = KnownDevices(tmp_path / "known-devices.json")
    assert k.knows("strap", "A0:9E:1A:00:00:01", None)


def test_a_known_rower_goes_first_then_a_new_one_after_a_while(tmp_path, monkeypatch):
    """21 Dec 2026: as for the strap, a rower (or seat pod) Oarlink knows is taken before a new one."""
    from types import SimpleNamespace as NS

    from oarlink import known_devices

    k = KnownDevices(tmp_path / "known-devices.json")
    k.remember("rower", PULLEY, "SmartRow 1234")
    monkeypatch.setattr(known_devices, "ACTIVE", k)
    now = [0.0]
    p = known_devices.Preference("rower", wait_s=30, clock=lambda: now[0])
    mine, other = NS(address=PULLEY, name=None), NS(address="E1:00:00:00:00:09", name=None)
    adv = NS(local_name="SmartRow")
    assert not p.allows(other, adv)  # the known one gets its chance first
    now[0] = 20
    assert p.allows(mine, adv)
    now[0] = 45
    assert not p.allows(other, adv)  # the known one was heard 25 s ago
    now[0] = 51
    assert p.allows(other, adv)
    assert known_devices.Preference("seat_pod").allows(other, adv)  # no pod known: any pod

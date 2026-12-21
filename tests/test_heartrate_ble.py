"""Which Bluetooth strap Oarlink takes: one it used before at any signal, another only close by.
16 Dec 2026: with the H10 off, Oarlink connected to a passer-by's Garmin Forerunner."""

import json
import logging
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("bleak")

from oarlink.protocols import heartrate
from oarlink.sources.heartrate_ble import STRONG_RSSI_DBM, HeartRateStrap

H10 = "A0:9E:1A:12:34:56"
STRANGER = "64:A3:37:00:00:01"


def strap(tmp_path, known=None):
    memory = tmp_path / "heart-rate-straps.json"
    if known is not None:
        memory.write_text(json.dumps({"straps": known}), encoding="utf-8")
    return HeartRateStrap("hci0", lambda *_: None, hub=NS(), memory=memory), memory


def seen(address, rssi, uuids=(heartrate.SERVICE_UUID,), name="Forerunner"):
    return NS(address=address, name=name), NS(service_uuids=list(uuids), rssi=rssi, local_name=name)


def test_a_strap_used_before_is_taken_at_any_signal(tmp_path):
    s, _ = strap(tmp_path, {H10.lower(): "Polar H10"})
    assert s.wanted(*seen(H10, -95, name="Polar H10"))


def test_a_new_strap_only_close_by(tmp_path, caplog):
    s, _ = strap(tmp_path)
    with caplog.at_level(logging.INFO, logger="oarlink.sources.heartrate_ble"):
        assert not s.wanted(*seen(STRANGER, STRONG_RSSI_DBM - 10))
        assert not s.wanted(*seen(STRANGER, STRONG_RSSI_DBM - 12))
    assert caplog.text.count("too far away") == 1  # once per device
    assert s.wanted(*seen(STRANGER, STRONG_RSSI_DBM + 5))
    assert not s.wanted(*seen(STRANGER, -40, uuids=("00001826-0000-1000-8000-00805f9b34fb",)))


def test_the_strap_in_use_is_remembered(tmp_path):
    s, memory = strap(tmp_path)
    s.remember(H10, "Polar H10")
    kept = json.loads(memory.read_text(encoding="utf-8"))["strap"]
    assert [(e["address"], e["name"], e["by"]) for e in kept] == [(H10, "Polar H10", "address")]
    again, _ = strap(tmp_path)
    assert again.wanted(*seen(H10, -95, name="Polar H10"))


def test_a_damaged_memory_starts_afresh(tmp_path, caplog):
    memory = tmp_path / "heart-rate-straps.json"
    memory.write_text("{not json", encoding="utf-8")
    s = HeartRateStrap("hci0", lambda *_: None, hub=NS(), memory=memory)
    assert s.known == {} and "starting afresh" in caplog.text


def test_a_new_strap_waits_while_the_known_one_is_around(tmp_path, caplog):
    """19 Dec 2026: the H10 was around but busy, and Oarlink took a device passing on its heart rate."""
    from oarlink.sources.heartrate_ble import KNOWN_GONE_S

    now = [0.0]
    memory = tmp_path / "heart-rate-straps.json"
    memory.write_text(json.dumps({"straps": {H10: "Polar H10"}}), encoding="utf-8")
    s = HeartRateStrap("hci0", lambda *_: None, hub=NS(), memory=memory, clock=lambda: now[0])
    relay = "D8:8B:43:00:00:01"
    with caplog.at_level(logging.INFO, logger="oarlink.sources.heartrate_ble"):
        assert not s.wanted(*seen(relay, -61, name="nrf51422_HRM"))  # just started: the H10 first
        now[0] = 100.0
        assert s.wanted(*seen(H10, -75, name="Polar H10"))
        now[0] = 100.0 + KNOWN_GONE_S - 1
        assert not s.wanted(*seen(relay, -61, name="nrf51422_HRM"))
    assert caplog.text.count("hasn't used; it is taken once Polar H10") == 1
    now[0] = 100.0 + KNOWN_GONE_S + 1  # the H10 gone for two minutes: a new strap may be one
    assert s.wanted(*seen(relay, -61, name="nrf51422_HRM"))

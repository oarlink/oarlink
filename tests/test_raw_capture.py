"""The raw messages of the pulley and the pod beside each session (21 Dec 2026)."""

from __future__ import annotations

from oarlink.raw_capture import RawLog, RawWriter


def test_messages_are_saved_with_the_sessions_time(tmp_path):
    log = RawLog()
    log.add(bytes.fromhex("7801"), t=99.0)  # before the session (and its lead): left out
    log.add(bytes.fromhex("7802"), t=110.5)
    log.add(bytes.fromhex("7803"), t=111.0)
    w = RawWriter(str(tmp_path), log, ".smartrow.csv")
    assert w.update(("2026-12-21T180000", 110.0)) == 2
    log.add(bytes.fromhex("7804"), t=112.25)
    assert w.update(("2026-12-21T180000", 110.0)) == 1
    lines = (tmp_path / "2026-12-21T180000.smartrow.csv").read_text().splitlines()
    assert lines == ["t,hex", "0.500,7802", "1.000,7803", "2.250,7804"]


def test_the_witmotion_is_found_by_name_or_service_and_kept_raw():
    from types import SimpleNamespace as NS

    from oarlink import raw_capture
    from oarlink.sources.witmotion_ble import SERVICE, WitMotion, is_witmotion

    assert is_witmotion(NS(name="WT901BLE67"), NS(local_name=None, service_uuids=[]))
    assert is_witmotion(NS(name=None), NS(local_name=None, service_uuids=[SERVICE.upper()]))
    assert not is_witmotion(NS(name="Polar H10"), NS(local_name="Polar H10", service_uuids=[]))
    w = WitMotion("hci0", hub=NS())
    before = raw_capture.WITMOTION.seq
    w.on_data(bytes.fromhex("556116001c07d203feff0100feffe22b86fff48e"))
    assert raw_capture.WITMOTION.seq == before + 1 and w.packets == 1
    assert raw_capture.WITMOTION.rows[-1][2].startswith("5561")


def test_the_witmotions_battery_is_read_from_its_answer():
    from oarlink.sources.witmotion_ble import battery_pct

    data = bytes.fromhex("556116001c07d203feff0100feffe22b86fff48e")

    def answer(value):
        return bytes([0x55, 0x71, 0x64, 0x00]) + value.to_bytes(2, "little") + bytes(14)

    assert battery_pct(data) is None
    assert battery_pct(data + answer(387) + data) == 75  # between the measurements
    assert [battery_pct(answer(v)) for v in (414, 396, 371, 345, 300, 0)] == [100, 100, 20, 5, 0, None]


def test_what_apps_write_to_the_pulley_is_kept(tmp_path):
    """Open point 8: each write of an app on the pulley's copy, with its handle, beside the session."""
    from oarlink import raw_capture
    from oarlink.pulley import PulleyBridge

    sent = []
    bridge = PulleyBridge()
    bridge.to_pulley = lambda handle, data: sent.append((handle, data))
    before = raw_capture.PULLEY_WRITES.seq
    bridge.from_app(0x13, b"$")
    assert sent == [(0x13, b"$")]  # still passed on: this only measures
    row = raw_capture.PULLEY_WRITES.since(before)[-1]
    assert row[2] == "19,24"
    log = raw_capture.WriteLog()
    log.add_write(0x13, b"$", t=101.0)
    w = raw_capture.RawWriter(str(tmp_path), log, ".pulleywrites.csv")
    assert w.update(("2026-12-21T180000", 100.0)) == 1
    lines = (tmp_path / "2026-12-21T180000.pulleywrites.csv").read_text().splitlines()
    assert lines == ["t,handle,hex", "1.000,19,24"]


def test_raw_data_is_off_unless_asked_for(tmp_path):
    """22 Dec 2026 (David): an ordinary installation keeps no raw data; it is for development."""
    from oarlink import raw_capture
    from oarlink.outputs.coach import CoachOutput
    from oarlink.settings import Settings, from_dict

    assert not Settings().sessions.raw_data
    # the WitMotion and the phone on the handle give nothing else, so they are off with it
    off = from_dict({"witmotion": {"enabled": True}, "handle": {"enabled": True}})
    assert not off.witmotion.enabled and not off.handle.enabled
    on = from_dict(
        {"sessions": {"raw_data": True}, "witmotion": {"enabled": True}, "handle": {"enabled": True}}
    )
    assert on.witmotion.enabled and on.handle.enabled
    assert not from_dict({"sessions": {"save": False, "raw_data": True}}).sessions.raw_data

    try:
        raw_capture.use(False)
        seq = raw_capture.POD.seq
        raw_capture.POD.add(b"\x01")
        raw_capture.PULLEY_WRITES.add_write(3, b"\x01")
        assert raw_capture.POD.seq == seq
    finally:
        raw_capture.use(True)

    for raw in (False, True):
        coach = CoachOutput(sessions_dir=tmp_path, seat_sensor="pod", raw_data=raw)
        assert coach.seat is not None  # the seat is timed either way
        assert (coach.seat_writer is not None) == (coach.pod_writer is not None) == raw

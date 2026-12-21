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

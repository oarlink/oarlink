"""The watchdog: says Oarlink is well only while the app itself runs, and restarts one grown too large."""

import re
import socket
from pathlib import Path

import pytest

from oarlink import watchdog
from oarlink.watchdog import Watchdog

UNIT = Path(watchdog.__file__).parents[2] / "deploy" / "oarlink.service"


class World:
    def __init__(self):
        self.now, self.tick, self.rowing, self.mb = 0.0, None, False, 85.0
        self.told, self.restarts = [], 0
        self.dog = Watchdog(
            last_tick=lambda: self.tick,
            idle=lambda: not self.rowing,
            restart=self.restart,
            clock=lambda: self.now,
            tell=lambda m: bool(self.told.append(m)),
            memory=lambda: self.mb,
        )

    def restart(self):
        self.restarts += 1

    def well(self):
        self.told.clear()
        self.dog.check()
        return bool(self.told) and self.told[-1].endswith("WATCHDOG=1")


def test_a_start_gets_five_minutes_and_a_running_app_must_tick(caplog):
    w = World()
    assert w.well()
    w.now = 299
    assert w.well()
    w.now = 301  # 21 Dec 2026: a call at the start that never came back
    assert not w.well() and "hangs" in caplog.text
    w.tick = 301.0
    assert w.well()
    w.now = 331.5  # the loop runs (this check does), the app does not
    assert not w.well()
    w.tick = 331.0
    assert w.well()


def test_too_much_memory_restarts_only_while_nobody_rows():
    w = World()
    w.dog.check()
    assert w.restarts == 0
    w.mb, w.rowing = 500.0, True
    w.dog.check()
    assert w.restarts == 0
    w.rowing = False
    w.dog.check()
    assert w.restarts == 1
    w.mb = None  # a system that doesn't say
    w.dog.check()
    assert w.restarts == 1


def test_oarlink_switches_the_watchdog_on_itself():
    w = World()
    w.dog.check()
    w.dog.check()
    assert w.told == ["WATCHDOG_USEC=60000000\nWATCHDOG=1", "WATCHDOG=1"]
    assert watchdog.HANGS_S >= 3 * watchdog.EVERY_S  # room for a missed beat


def test_the_unit_lets_it_but_does_not_kill_an_older_version():
    unit = UNIT.read_text()
    assert re.search(r"^NotifyAccess=main$", unit, re.M) and re.search(r"^Restart=always$", unit, re.M)
    assert not re.search(r"^WatchdogSec", unit, re.M)  # an older version, put back, says nothing


def test_no_systemd_is_no_trouble(monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    assert watchdog.notify("WATCHDOG=1") is False


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="needs Unix sockets")
def test_systemd_gets_the_message(tmp_path, monkeypatch):
    path = str(tmp_path / "notify")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.bind(path)
        monkeypatch.setenv("NOTIFY_SOCKET", path)
        assert watchdog.notify("WATCHDOG=1")
        assert s.recv(64) == b"WATCHDOG=1"

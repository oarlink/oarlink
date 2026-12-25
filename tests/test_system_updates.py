# SPDX-License-Identifier: GPL-3.0-only
"""What Settings and the alerts say about the Pi's own security updates."""

import json
import os
import time

import pytest

from oarlink.system_updates import HELPER, STATUS, STUCK_S, SystemUpdates

NIGHT = 1_798_000_000.0


@pytest.fixture
def pi(tmp_path):
    def make(started=NIGHT - 86400, now=NIGHT + 3600, **found):
        path = tmp_path / STATUS
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(found))
        os.utime(path, (NIGHT, NIGHT))
        (tmp_path / "proc").mkdir(exist_ok=True)
        (tmp_path / "proc/stat").write_text(f"cpu 1 2 3\nbtime {started:.0f}\n")
        return SystemUpdates(tmp_path, clock=lambda: now)

    return make


def test_nothing_is_said_where_they_are_off(pi, tmp_path):
    assert SystemUpdates(tmp_path / "none").status() is None
    off = pi(on=False, failed_in_a_row=9, message="x")
    assert off.status() is None and off.problems() == []


def test_a_good_night(pi):
    updates = pi(on=True, time=NIGHT, ok=True, installed=["libc6 2"], installed_at=NIGHT, waiting=["bluez"],
                 failed_in_a_row=0, restart_needed=True)  # fmt: skip
    said = updates.status()
    assert said["ok"] and said["waiting"] == 1 and said["restart_needed"] is True
    assert updates.problems() == []


def test_a_pi_started_since_needs_no_restart(pi):
    assert pi(started=NIGHT + 60, on=True, restart_needed=True).status()["restart_needed"] is False


def test_one_failed_night_is_no_alert_and_two_are(pi):
    assert pi(on=True, failed_in_a_row=1, message="no list").problems() == []
    (text,) = pi(on=True, failed_in_a_row=2, message="no list").problems()
    assert "2 nights in a row: no list" in text


def test_nights_that_never_come(pi):
    assert pi(on=True, now=NIGHT + 3 * 86400).problems() == []
    (text,) = pi(on=True, now=NIGHT + 5 * 86400).problems()
    assert "not run for days" in text
    # back on after a holiday: the first night is still to come
    assert pi(on=True, started=NIGHT + 5 * 86400 - 60, now=NIGHT + 5 * 86400).problems() == []


def test_a_damaged_file_is_nothing(pi, tmp_path):
    updates = pi(on=True)
    (tmp_path / STATUS).write_text("{")
    assert updates.status() is None and updates.problems() == []


def test_the_switch_asks_the_helper(tmp_path):
    now = [time.time()]
    updates = SystemUpdates(tmp_path, clock=lambda: now[0], state=tmp_path / "state")
    assert updates.status() is None and "doesn't have" in updates.switch(True)  # no helper here
    unit = tmp_path / HELPER
    unit.parent.mkdir(parents=True)
    unit.touch()
    assert updates.status() == {"on": False, "reason": "", "asked": "", "stuck": False}
    assert updates.switch(True) is None
    assert (tmp_path / "state/os-updates/request").read_text() == "on\n"
    assert updates.status()["asked"] == "on" and "still" in updates.switch(False)
    now[0] += STUCK_S + 60  # the helper never came
    assert updates.status()["stuck"] and updates.switch(False) is None
    updates.request.unlink()  # as the helper does when it is done
    assert updates.status()["asked"] == ""


def test_why_they_could_not_be_turned_on(pi, tmp_path):
    updates = pi(on=False, reason="no-security-archive")
    (tmp_path / HELPER).parent.mkdir(parents=True)
    (tmp_path / HELPER).touch()
    assert updates.status()["reason"] == "no-security-archive" and updates.problems() == []

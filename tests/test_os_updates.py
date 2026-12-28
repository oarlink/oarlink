# SPDX-License-Identifier: GPL-3.0-only
"""deploy/os_updates.py: when it installs, what it may, and how it goes on and off. The real packages
are tried in tests/debian/os_updates.sh, in a Debian of its own."""

import contextlib
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "os_updates.py"
DEBIAN_SECURITY = "release v=13,o=Debian,a=stable-security,n=trixie-security,l=Debian-Security,c=main,b=arm64"


class Pi:
    """The script on folders of its own, with answers for the commands it gives."""

    def __init__(self, module, root):
        self.module, self.root, self.calls = module, root, []
        self.answers = {"apt-cache policy": DEBIAN_SECURITY}
        self.fails = set()
        self.packages = {"libc6:arm64": "2.41-12", "bluez": "5.82"}
        self.rounds, self.went = [], "done"

    def command(self, *args, env=None):
        line = " ".join(args)
        self.calls.append(line)
        if args[0] == "dpkg-query":
            out = "".join(f"{n} {v}\n" for n, v in self.packages.items())
        else:
            out = next((a for start, a in self.answers.items() if line.startswith(start)), "")
        code = int(any(line.startswith(start) for start in self.fails))
        return subprocess.CompletedProcess(args, code, out, "")

    def install_round(self, origins, only, stop, dry):
        self.rounds.append((origins, only, dry))
        if not dry and only:
            self.packages["libc6:arm64"] = "2.41-13"
        return self.went

    def oarlink(self, state, age=0):
        path = self.root / "run/oarlink/status.json"
        metrics = None if state is None else {"state": state}
        path.write_text(json.dumps({"time": time.time() - age, "metrics": metrics}), encoding="utf-8")

    @property
    def status(self):
        return json.loads((self.root / "var/lib/oarlink-os-updates/status.json").read_text(encoding="utf-8"))

    def ask(self, word):
        request = self.root / "var/lib/oarlink/os-updates/request"
        request.write_text(word, encoding="utf-8")
        code = self.module.asked_on_the_web()
        assert not request.exists()  # else systemd would start it again and again
        return code


@pytest.fixture
def pi(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("os_updates", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for folder in ("run/oarlink", "run/lock", "proc/1", "var/lib/oarlink/os-updates"):
        (tmp_path / folder).mkdir(parents=True)
    pi = Pi(module, tmp_path)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "command", pi.command)
    monkeypatch.setattr(module, "install_round", pi.install_round)
    monkeypatch.setattr(module, "locked", contextlib.nullcontext)
    monkeypatch.setattr(module, "OARLINK_STARTS_S", 0)
    monkeypatch.setattr(module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(module.signal, "signal", lambda *_: None)
    monkeypatch.setattr(module.os, "O_NOFOLLOW", getattr(module.os, "O_NOFOLLOW", 0), raising=False)
    monkeypatch.setattr(module.os, "O_NONBLOCK", getattr(module.os, "O_NONBLOCK", 0), raising=False)
    return pi


@pytest.mark.parametrize(
    ("state", "age", "rows"),
    [
        ("rowing", 0, True),
        ("paused", 0, True),
        ("waiting", 0, False),
        (None, 0, False),
        ("rowing", 120, False),
    ],
)
def test_whether_someone_rows(pi, state, age, rows):
    pi.oarlink(state, age)
    assert pi.module.someone_rows() is rows


def test_nobody_rows_without_oarlink_or_with_a_broken_file(pi):
    assert not pi.module.someone_rows()
    for text in ("", "[]", '{"time": null}', '{"metrics": 3, "time": 1}'):
        (pi.root / "run/oarlink/status.json").write_text(text, encoding="utf-8")
        assert not pi.module.someone_rows()


def test_nothing_is_touched_while_someone_rows(pi):
    pi.oarlink("rowing")
    assert pi.module.run() == 0
    assert pi.calls == [] and pi.rounds == [] and pi.status["skipped"]


def test_a_night(pi):
    pi.answers["apt-get -s"] = "Inst bluez [5.82] (5.83 Raspberry Pi Foundation:stable [arm64])\nConf bluez\n"
    assert pi.module.run() == 0
    (debian, raspberry_pi) = pi.rounds
    assert debian[1] == () and "Debian-Security" in debian[0][0]
    assert "libc6" in raspberry_pi[1] and "Raspberry Pi" in raspberry_pi[0][0]
    status = pi.status
    assert status["ok"] and status["installed"] == ["libc6:arm64 2.41-13"] and status["waiting"] == ["bluez"]
    assert status["restart_needed"] is False
    assert not any("restart" in call for call in pi.calls)  # neither the Pi nor Oarlink


def test_trying_changes_nothing(pi):
    assert pi.module.run(dry=True) == 0
    assert all(dry for *_, dry in pi.rounds) and len(pi.rounds) == 2
    assert not (pi.root / "var/lib/oarlink-os-updates").exists()


def test_failures_are_counted_until_a_good_night(pi):
    pi.fails.add("apt-get update")
    assert pi.module.run() == pi.module.run() == 1
    assert pi.status["failed_in_a_row"] == 2 and "could not be fetched" in pi.status["message"]
    assert pi.rounds == []
    pi.fails.clear()
    pi.went = "failed"
    assert pi.module.run() == 1 and len(pi.rounds) == 1  # no second round on top of a failed one
    pi.went = "done"
    assert pi.module.run() == 0 and pi.status["failed_in_a_row"] == 0 and pi.status["ok"]


def test_a_full_card(pi, monkeypatch):
    monkeypatch.setattr(pi.module, "ROOM_MB", 1e12)
    assert pi.module.run() == 1 and pi.calls == [] and "SD card" in pi.status["message"]


def test_a_library_that_was_replaced(pi):
    maps = pi.root / "proc/1/maps"
    gone = "7f1 r-xp 0 b3:02 11 /usr/lib/aarch64-linux-gnu/libssl.so.3 (deleted)\n"
    maps.write_text("7f0 r-xp 0 b3:02 10 /usr/lib/aarch64-linux-gnu/libc.so.6\n", encoding="utf-8")
    assert not pi.module.restart_needed()
    maps.write_text(
        "7f1 rw-s 0 00:01 9 /memfd:x (deleted)\n7f1 rw-s 0 0:1 9 /tmp/a.so (deleted)\n", encoding="utf-8"
    )
    assert not pi.module.restart_needed()
    maps.write_text(gone, encoding="utf-8")
    assert pi.module.restart_needed()


@pytest.mark.skipif(sys.platform == "win32", reason="file locks as on Linux")
@pytest.mark.parametrize("state", ["waiting", "rowing"])
def test_oarlink_restarts_for_a_new_library_when_nobody_rows(pi, state):
    pi.oarlink(state)
    pi.answers |= {"systemctl show": "1\n", "systemctl is-active": "active\n"}
    (pi.root / "proc/1/maps").write_text(
        "1 r-xp 0 b3:02 1 /usr/lib/x/libssl.so.3 (deleted)\n", encoding="utf-8"
    )
    assert pi.module.renew_oarlink() == ""
    assert ("systemctl restart oarlink" in pi.calls) is (state == "waiting")
    pi.answers["systemctl is-active"] = "failed\n"
    assert bool(pi.module.renew_oarlink()) is (state == "waiting")


def test_on_and_off(pi):
    assert pi.module.turn_on() == 0
    assert "systemctl enable --now oarlink-os-updates.timer" in pi.calls and pi.status["on"] is True
    assert pi.module.turn_off() == 0
    off, stop = pi.calls[-2:]
    assert off == "systemctl disable --now oarlink-os-updates.timer" and "stop" in stop
    assert pi.status["on"] is False


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ({"apt-config": 'APT::Periodic::Unattended-Upgrade "1";\n'}, "own"),
        (
            {"apt-cache policy": "release o=Raspbian,a=stable,n=trixie,l=Raspbian,c=main,b=armhf"},
            "no-security-archive",
        ),
    ],
)
def test_not_where_it_does_not_belong(pi, answers, reason):
    pi.answers |= answers
    assert pi.module.turn_on() == 1
    assert pi.status["on"] is False and pi.status["reason"] == reason
    assert not any(call.startswith(("systemctl", "apt-get")) for call in pi.calls)


def test_the_web_page_can_ask_for_three_words_only(pi):
    assert pi.ask("run") == 0 and pi.calls == []  # not while it is off
    assert pi.ask("on\n") == 0 and pi.status["on"]
    assert pi.ask("run") == 0 and pi.calls[-1] == "systemctl start --no-block oarlink-os-updates.service"
    assert pi.ask("off") == 0 and not pi.status["on"]
    before = len(pi.calls)
    for word in ("", "on; reboot", "try", "\u0000"):
        assert pi.ask(word) == 0
    assert len(pi.calls) == before
    assert pi.module.asked_on_the_web() == 0  # nothing asked


def test_the_rules(pi):
    m = pi.module
    text = m.rules(m.RASPBERRY_PI, m.FROM_RASPBERRY_PI)
    assert text.startswith("#clear Unattended-Upgrade;")  # the computer's own rules don't count
    assert 'Automatic-Reboot "false"' in text and "Whitelist-Strict" in text
    assert "Whitelist" not in m.rules(m.DEBIAN, ())
    never = [re.compile(f"^{re.escape(name)}") for name in m.BY_HAND]
    risky = (
        "linux-image-rpi-v8 bluez bluez-firmware wpasupplicant network-manager raspi-firmware libbluetooth3"
    )
    for name in risky.split():
        assert any(rule.match(name) for rule in never), name
    assert not any(rule.match(name) for rule in never for name in m.FROM_RASPBERRY_PI)


def test_the_units_are_off_until_asked():
    install = (SCRIPT.parent / "install.sh").read_text(encoding="utf-8")
    enabled = " ".join(re.findall(r"(?:systemctl enable|switch_on)[^\n]*", install))
    assert "oarlink-os-updates-request.path" in enabled and "oarlink-os-updates.timer" not in enabled
    unit = (SCRIPT.parent / "oarlink-os-updates.service").read_text(encoding="utf-8")
    assert "KillMode=process" in unit  # stopping it must not cut off dpkg

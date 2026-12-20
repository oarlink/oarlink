# SPDX-License-Identifier: GPL-3.0-only
"""oarlink-setup (setup_pi.py): install.sh from the package, this version from PyPI."""

import os
import sys

from oarlink import __version__, setup_pi


def as_root_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    calls = []
    monkeypatch.setattr(setup_pi.subprocess, "call", lambda cmd, env: calls.append((cmd, env)) or 0)
    return calls


def test_it_runs_install_sh_for_this_version(monkeypatch):
    calls = as_root_on_linux(monkeypatch)
    assert setup_pi.main(["--enable"]) == 0
    ((cmd, env),) = calls
    assert cmd[0] == "sh" and cmd[1].endswith("install.sh") and cmd[2:] == ["--enable"]
    assert env["OARLINK_VERSION"] == __version__


def test_it_finds_the_service_files():
    d = setup_pi.deploy_dir()
    names = ("install.sh", "oarlink.service", "oarlink-update", "oarlink-update.path", "70-oarlink.rules")
    for name in names:
        assert (d / name).is_file(), name


def test_unknown_options_and_no_root(monkeypatch, capsys):
    calls = as_root_on_linux(monkeypatch)
    assert setup_pi.main(["--yes"]) == 2
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    assert setup_pi.main([]) == 1 and "sudo" in capsys.readouterr().err
    assert calls == []

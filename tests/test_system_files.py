# SPDX-License-Identifier: GPL-3.0-only
"""The files install.sh puts in the Pi's system, and the package versions it installs."""

import re
import tomllib
from pathlib import Path

from oarlink import system_files
from oarlink.system_files import FILES, outdated

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"


def install(root, but=()):
    for name, place in FILES.items():
        if name not in but:
            (root / place).parent.mkdir(parents=True, exist_ok=True)
            (root / place).write_bytes((DEPLOY / name).read_bytes())


def test_no_service_here_no_trouble(tmp_path):
    assert outdated(tmp_path, DEPLOY) == []


def test_an_older_file_and_a_missing_one_are_named(tmp_path, caplog):
    install(tmp_path)
    assert outdated(tmp_path, DEPLOY) == [] and not caplog.text
    unit = tmp_path / FILES["oarlink.service"]
    unit.write_text("# another remark\n\n" + unit.read_text(encoding="utf-8"), encoding="utf-8")
    assert outdated(tmp_path, DEPLOY) == []  # what it does is the same
    unit.write_text(unit.read_text(encoding="utf-8").replace("NotifyAccess=main\n", ""), encoding="utf-8")
    (tmp_path / FILES["oarlink-update"]).unlink()
    assert outdated(tmp_path, DEPLOY) == [
        "/etc/systemd/system/oarlink.service",
        "/usr/local/sbin/oarlink-update",
    ]
    assert "oarlink.service" in caplog.text


def test_the_list_is_what_install_sh_installs():
    script = (DEPLOY / "install.sh").read_text(encoding="utf-8")
    named = set(re.findall(r"\b[\w-]+\.(?:service|path|timer|rules|sh|conf)\b", script)) | {
        "oarlink-update",
        "os_updates.py",
    }
    assert named - {"install.sh", "allow_user.sh"} - {"50-oarlink.rules"} == set(FILES)


def test_the_command_is_for_the_version_that_runs():
    assert f"oarlink=={system_files.__version__} " in system_files.COMMAND


def test_the_tested_versions_cover_what_oarlink_asks_for():
    pins = dict(
        re.findall(r"^([\w.-]+)==([\w.]+)$", (DEPLOY / "constraints.txt").read_text(encoding="utf-8"), re.M)
    )
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    for extra, wants in project["optional-dependencies"].items():
        if extra in ("dev", "browser"):
            continue
        for want in wants:
            name, rule = re.fullmatch(r"([\w-]+)(.*)", want).groups()
            assert name in pins, f"{name} is not in deploy/constraints.txt"
            if rule.startswith("=="):
                assert rule == f"=={pins[name]}"

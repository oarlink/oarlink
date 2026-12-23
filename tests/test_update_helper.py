# SPDX-License-Identifier: GPL-3.0-only
"""deploy/oarlink-update on a stand-in for the Pi's folders, with stand-ins for systemctl, runuser and
pip: a good update, one that pip can't install, one that doesn't run, and a power cut halfway."""

import json
import platform
import shutil
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parent.parent / "deploy" / "oarlink-update"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="stand-in commands as shell scripts on PATH")

# The service: "active" with a new InvocationID per start; a version in $ROOT/broken starts over all the time
SYSTEMCTL = """
echo "$*" >> "$ROOT/calls"
SITE=$ROOT/opt/oarlink/venv/lib/python3.13/site-packages
version() { ls "$SITE" | sed -n 's/^oarlink-\\(.*\\)\\.dist-info$/\\1/p'; }
case "$1" in
    is-active) cat "$ROOT/state"; [ "$(cat "$ROOT/state")" = active ] ;;
    show)
        if [ "$(version)" = "$(cat "$ROOT/broken" 2>/dev/null)" ]; then
            echo $(($(cat "$ROOT/id") + 1)) > "$ROOT/id"
        fi
        cat "$ROOT/id" ;;
    start | restart)
        echo active > "$ROOT/state"
        echo $(($(cat "$ROOT/id") + 1)) > "$ROOT/id"
        touch "$ROOT/run/oarlink/status.json" ;;
    stop) echo inactive > "$ROOT/state"; rm -f "$ROOT/run/oarlink/status.json" ;;
esac
"""
# pip: takes the old version out and puts the wheel's in; new files, as the real one
PIP = """
echo "pip $*" >> "$ROOT/calls"
[ "$4" != -c ] || cp "$5" "$ROOT/pins"
[ ! -e "$ROOT/pip-fails" ] || { echo 'ERROR: No matching "distribution"' >&2; exit 1; }
for wheel; do :; done
v=$(basename "$wheel" | sed 's/^oarlink-\\([0-9.]*\\)-py3.*/\\1/')
cd "$ROOT/opt/oarlink/venv/lib/python3.13/site-packages"
rm -rf oarlink-*.dist-info oarlink
mkdir "oarlink-$v.dist-info" oarlink
echo "$v" > oarlink/version
"""


class Pi:
    def __init__(self, root: Path):
        self.root = root
        self.site = root / "opt/oarlink/venv/lib/python3.13/site-packages"
        for d in (
            "run/lock", "run/oarlink", "etc/oarlink", "var/lib/oarlink/update",
            "var/tmp/oarlink-update", "bin", "opt/oarlink/venv/bin",
        ):  # fmt: skip
            (root / d).mkdir(parents=True)
        (self.site / "oarlink-0.1.3.dist-info").mkdir(parents=True)
        (self.site / "oarlink").mkdir()
        (self.site / "oarlink/version").write_text("0.1.3\n")
        (root / "etc/oarlink/settings.toml").write_text("[web]\nenabled = false\n")
        (root / "state").write_text("active\n")
        (root / "id").write_text("1\n")
        (root / "run/oarlink/status.json").touch()
        stand_ins = {
            "bin/systemctl": SYSTEMCTL,
            "bin/runuser": 'shift 3; exec "$@"',
            "bin/journalctl": "echo Traceback",
            "opt/oarlink/venv/bin/pip": PIP,
            "opt/oarlink/venv/bin/python": f'exec "{sys.executable}" "$@"',
        }
        for name, body in stand_ins.items():
            (root / name).write_text(f"#!/bin/sh\nROOT='{root}'\n{body}\n")
            (root / name).chmod(0o755)

    def ask(self, version="0.2.0"):
        d = self.root / "var/lib/oarlink/update"
        (d / f"oarlink-{version}-py3-none-any.whl").write_bytes(b"PK")
        (d / "request").write_text(version + "\n")

    def update(self, mode="web", steady=2, within=6):
        env = {
            "PATH": f"{self.root}/bin:/usr/bin:/bin",
            "OARLINK_UPDATE_ROOT": str(self.root),
            "OARLINK_UPDATE_STEADY_S": str(steady),
            "OARLINK_UPDATE_WITHIN_S": str(within),
        }
        args = ["sh", str(HELPER), *([mode] if mode else [])]
        return subprocess.run(args, env=env, capture_output=True, text=True, timeout=60)

    @property
    def version(self):
        assert (self.site / "oarlink/version").read_text().strip() in str(list(self.site.glob("oarlink-*")))
        return (self.site / "oarlink/version").read_text().strip()

    @property
    def result(self):
        return json.loads((self.root / "var/lib/oarlink/update/result.json").read_text())

    def tidy(self):
        left = sorted(p.name for p in (self.root / "opt/oarlink").iterdir())
        return left == ["venv"] and not (self.root / "var/lib/oarlink/update/request").exists()


@pytest.fixture
def pi(tmp_path):
    if shutil.which("flock") is None or shutil.which("id") is None:
        pytest.skip("needs flock")
    if subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip() == "0":
        pytest.skip("as root the helper works on the real folders")
    return Pi(tmp_path)


def test_a_good_update(pi):
    pi.ask()
    done = pi.update()
    assert done.returncode == 0, done.stderr
    assert pi.version == "0.2.0" and pi.tidy()
    assert pi.result["ok"] and pi.result["version"] == "0.2.0" and pi.result["put_back"] == ""


def test_the_tested_package_versions_only_on_their_python(pi):
    pi.ask()
    with zipfile.ZipFile(pi.root / "var/lib/oarlink/update/oarlink-0.2.0-py3-none-any.whl", "w") as wheel:
        wheel.writestr("oarlink/deploy/constraints.txt", "aiohttp==3.14.5\n")
    assert pi.update().returncode == 0
    tested = sys.version_info[:2] == (3, 13) and platform.machine() in ("x86_64", "aarch64")
    assert (pi.root / "pins").read_text() == ("aiohttp==3.14.5\n" if tested else "")


def test_what_pip_cannot_install_changes_nothing(pi):
    pi.ask()
    (pi.root / "pip-fails").touch()
    done = pi.update()
    assert done.returncode == 1
    assert pi.version == "0.1.3" and pi.tidy()
    assert not pi.result["ok"] and "No matching distribution" in pi.result["message"]
    assert "restart oarlink" not in (pi.root / "calls").read_text()


def test_a_version_that_does_not_run_gives_way_to_the_one_before(pi):
    pi.ask()
    (pi.root / "broken").write_text("0.2.0\n")
    done = pi.update()
    assert done.returncode == 1 and "Traceback" in done.stderr
    assert pi.version == "0.1.3" and pi.tidy()
    assert (pi.root / "state").read_text().strip() == "active"
    assert pi.result == {**pi.result, "ok": False, "version": "0.2.0", "put_back": "0.1.3"}


def test_after_a_power_cut_the_old_version_comes_back_first_and_the_update_runs_again(pi):
    pi.ask()
    opt = pi.root / "opt/oarlink"
    shutil.copytree(opt / "venv", opt / "venv.previous")
    shutil.rmtree(pi.site / "oarlink")  # pip was halfway
    done = pi.update()
    assert done.returncode == 0, done.stderr
    assert "cut off" in done.stderr and pi.version == "0.2.0" and pi.tidy()


def test_a_switched_off_oarlink_stays_off(pi):
    (pi.root / "state").write_text("inactive\n")
    (pi.root / "var/tmp/oarlink-update/oarlink-0.2.0-py3-none-any.whl").write_bytes(b"PK")
    done = pi.update(mode=None)
    assert done.returncode == 0, done.stderr
    assert pi.version == "0.2.0" and (pi.root / "state").read_text().strip() == "inactive"


def test_nothing_asked_and_one_at_a_time(pi):
    assert pi.update().returncode == 0 and pi.version == "0.1.3"
    pi.ask()
    with ThreadPoolExecutor() as pool:
        both = list(pool.map(lambda _: pi.update(), range(2)))
    assert pi.version == "0.2.0" and pi.tidy()
    assert any(b.returncode == 0 for b in both)

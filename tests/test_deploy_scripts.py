"""deploy/backup.sh on a stand-in for the Pi's folders, the Wi-Fi watchdog with stand-ins for ip, ping
and nmcli, and the scripts' shell syntax."""

import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def test_scripts_parse():
    for name in ("backup.sh", "health_check.sh", "install.sh", "oarlink-update", "wifi_watchdog.sh"):
        subprocess.run([BASH, "-n", str(DEPLOY / name)], check=True)


@pytest.mark.skipif(sys.platform == "win32", reason="GNU tar reads C:/... as a remote host")
def test_backup_keeps_the_rows_and_leaves_the_secrets(tmp_path):
    root = tmp_path / "root"
    sessions = root / "var/lib/oarlink/sessions"
    sessions.mkdir(parents=True)
    (root / "var/lib/oarlink/workouts").mkdir()
    (sessions / "2026-12-11T101500.json").write_text("{}")
    (sessions / "2026-12-11T101500.uploads.json").write_text('{"strava": {"activity_id": 1}}')
    conf = root / "etc/oarlink"
    conf.mkdir(parents=True)
    (conf / "settings.toml").write_text('[web]\nport = 80\npin_hash = "scrypt$1$2$3$c2FsdA==$ZGln"\n')
    (conf / "intervals.json").write_text('{"api_key": "secret"}')
    out = tmp_path / "out"
    env = {"PATH": "/usr/bin:/bin", "OARLINK_BACKUP_ROOT": str(root), "OARLINK_BACKUP_DIR": str(out)}
    done = subprocess.run([BASH, str(DEPLOY / "backup.sh")], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    (archive,) = out.glob("oarlink-backup-*.tar.gz")
    with tarfile.open(archive) as tar:
        names = {n.split("/", 1)[1] for n in tar.getnames() if "/" in n}
        settings = tar.extractfile(next(m for m in tar.getmembers() if m.name.endswith("settings.toml")))
        text = settings.read().decode() if settings else ""
        manifest = tar.extractfile(next(m for m in tar.getmembers() if m.name.endswith("MANIFEST.txt")))
        manifest_text = manifest.read().decode() if manifest else ""
    assert "data/oarlink/sessions/2026-12-11T101500.json" in names
    assert "data/oarlink/sessions/2026-12-11T101500.uploads.json" in names
    assert not any("intervals.json" in n for n in names)
    assert 'pin_hash = ""' in text and "scrypt" not in text
    assert "Sessions: 1" in manifest_text


@pytest.mark.skipif(sys.platform == "win32", reason="stand-in commands as shell scripts on PATH")
def test_the_wifi_watchdog_reconnects_after_two_silent_minutes(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "nmcli.calls"
    stand_ins = {
        "ip": "echo 'default via 192.0.2.1 dev wlan0'",
        "ping": "exit 1",  # the router does not answer
        "nmcli": f'echo "$*" >> {calls}',
        "sleep": "exit 0",
    }
    for name, body in stand_ins.items():
        path = bin_dir / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "OARLINK_WIFI_STATE": str(tmp_path / "state" / "fails")}

    def minute():
        return subprocess.run(
            [BASH, str(DEPLOY / "wifi_watchdog.sh")], env=env, capture_output=True, text=True, check=True
        ).stdout

    assert "1 minute(s) in a row" in minute() and not calls.exists()
    assert "reconnecting wlan0" in minute()
    done = calls.read_text(encoding="utf-8").split("\n")[:2]
    assert done == ["device disconnect wlan0", "device connect wlan0"]


def test_the_installer_leaves_the_pin_to_the_first_visit():
    """A PIN chosen in the terminal made the web page skip its step-by-step setup (25 Dec 2026)."""
    script = (Path(__file__).parents[1] / "deploy/install.sh").read_text(encoding="utf-8")
    assert "--set-pin" not in script
    assert "sets Oarlink up step by step" in script

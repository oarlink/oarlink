#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-only
"""Security updates of the Pi's own system, at night and never while someone rows.

Installed as /usr/local/sbin/oarlink-os-updates by install.sh, and off until someone turns it on:

    oarlink-os-updates on       once a night from now on (installs Debian's unattended-upgrades)
    oarlink-os-updates off      no longer
    oarlink-os-updates try      say what a night would install; changes nothing
    oarlink-os-updates run      what the timer does
    oarlink-os-updates status
    oarlink-os-updates web      on, off or run, as asked in /var/lib/oarlink/os-updates/request
                                (started by oarlink-os-updates-request.path)

What it installs, with Debian's unattended-upgrades:

- everything from Debian's security archive;
- from Raspberry Pi's archive only FROM_RASPBERRY_PI. That archive has no security part of its own:
  fixes and other changes come together. It has its own libc and OpenSSL, newer in number than
  Debian's, so those get their fixes from there.

Never BY_HAND: what could keep the Pi from starting, or take away its Bluetooth or Wi-Fi. Those wait
for a `sudo apt full-upgrade` with someone near. The Pi is never restarted from here; Oarlink is, when
it still uses a library that was replaced, and nobody rows.

The computer's own unattended-upgrades settings are left alone, and don't count here: this uses a copy
of apt's settings with its own rules. A Pi that updates itself already is not touched.

How it went is in /var/lib/oarlink-os-updates/status.json, for all to read.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path("/")
FROM_RASPBERRY_PI = (
    "libc6", "libc6-dev", "libc6-dbg", "libc-bin", "libc-dev-bin", "libc-l10n", "locales",
    "libssl3t64", "libssl-dev", "openssl", "openssl-provider-legacy",
)  # fmt: skip
BY_HAND = (  # the start of a package's name
    "linux-", "raspi-", "rpi-", "firmware-", "bluez", "libbluetooth", "pi-bluetooth", "network-manager",
    "libnm0", "wpasupplicant", "netplan", "libnetplan", "initramfs-tools",
)  # fmt: skip
DEBIAN = ("origin=Debian,label=Debian-Security",)
RASPBERRY_PI = ("origin=Raspberry Pi Foundation",)
TIMER = "oarlink-os-updates.timer"
ROOM_MB = 500
STATUS_OLD_S = 30  # Oarlink writes its status every second; an older one is of an Oarlink that stopped
LOOK_S = 2
OARLINK_STARTS_S = 20


def say(text: str) -> None:
    print(f"oarlink-os-updates: {text}", flush=True)


def at(path: str) -> Path:
    return ROOT / path


@contextmanager
def locked() -> Iterator[None]:
    """One at a time: switching on or off waits for a night's work, and the other way round."""
    import fcntl

    with at("run/lock/oarlink-os-updates.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def command(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, env={**os.environ, "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive", **(env or {})},
        capture_output=True, text=True, check=False,
    )  # fmt: skip


# ---------------------------------------------------------------- how it stands


def read_status() -> dict[str, Any]:
    try:
        found = json.loads(at("var/lib/oarlink-os-updates/status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def write_status(**changes: Any) -> None:
    folder = at("var/lib/oarlink-os-updates")  # root's own: nobody else can put a link in the way
    folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    new = folder / "status.json.tmp"
    new.write_text(json.dumps({**read_status(), **changes}), encoding="utf-8")
    new.chmod(0o644)
    os.replace(new, folder / "status.json")


def someone_rows() -> bool:
    """As Oarlink's status file says; without a recent one Oarlink doesn't run, so nobody rows with it."""
    path = at("run/oarlink/status.json")
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
        now = json.loads(path.read_text(encoding="utf-8"))
        recent = abs(time.time() - float(now["time"])) < STATUS_OLD_S
        return recent and (now["metrics"] or {}).get("state", "waiting") != "waiting"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def versions() -> dict[str, str]:
    out = command("dpkg-query", "-W", "-f=${binary:Package} ${Version}\n").stdout
    return dict(line.split(" ", 1) for line in out.splitlines() if " " in line)


def still_waiting() -> list[str]:
    """What a full upgrade would still bring: left for someone to do by hand."""
    out = command("apt-get", "-s", "-o", "Debug::NoLocking=1", "full-upgrade").stdout
    return re.findall(r"^Inst (\S+)", out, re.M)


def uses_old_libraries(pid: str) -> bool:
    """Whether a process still runs on a library that was replaced since it started."""
    try:
        maps = at(f"proc/{pid}/maps").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return re.search(r" (/usr)?/lib/\S+\.so[\w.]* \(deleted\)$", maps, re.M) is not None


def restart_needed() -> bool:
    if at("run/reboot-required").exists():
        return True
    return any(uses_old_libraries(p.name) for p in at("proc").iterdir() if p.name.isdigit())


# ---------------------------------------------------------------- installing


def rules(origins: tuple[str, ...], only: tuple[str, ...]) -> str:
    """unattended-upgrades' settings for one round. #clear: the computer's own don't count here."""

    def several(name: str, values: list[str]) -> str:
        return f"Unattended-Upgrade::{name} {{\n" + "".join(f'    "{v}";\n' for v in values) + "};\n"

    text = "#clear Unattended-Upgrade;\n" + several("Origins-Pattern", list(origins))
    text += several("Package-Blacklist", [f"^{re.escape(name)}" for name in BY_HAND])
    if only:
        text += several("Package-Whitelist", [f"^{re.escape(name)}$" for name in only])
        text += 'Unattended-Upgrade::Package-Whitelist-Strict "true";\n'
    for name, value in {
        "AutoFixInterruptedDpkg": "true",  # the power went during an earlier night
        "MinimalSteps": "true",  # so that it can stop between packages
        "InstallOnShutdown": "false",
        "Automatic-Reboot": "false",
        "Remove-Unused-Kernel-Packages": "false",
        "Remove-New-Unused-Dependencies": "false",
        "Remove-Unused-Dependencies": "false",
    }.items():
        text += f'Unattended-Upgrade::{name} "{value}";\n'
    return text


class Stop:
    """Set when the Pi shuts down or someone turns this off: finish the package, then stop."""

    asked = False

    def __call__(self, *_: Any) -> None:
        self.asked = True


def install_round(origins: tuple[str, ...], only: tuple[str, ...], stop: Stop, dry: bool) -> str:
    """One round of unattended-upgrades; "done", "stopped" (someone rows, or asked) or "failed"."""
    work = Path(tempfile.mkdtemp(prefix="oarlink-os-updates-"))
    try:
        parts = work / "apt.conf.d"
        own = at("etc/apt/apt.conf.d")
        if own.is_dir():  # a proxy, for example, stays in use
            shutil.copytree(own, parts)
        else:
            parts.mkdir()
        (parts / "zz-oarlink").write_text(rules(origins, only), encoding="utf-8")
        (work / "apt.conf").write_text(f'Dir::Etc::Parts "{parts}";\n', encoding="utf-8")
        env = {**os.environ, "APT_CONFIG": str(work / "apt.conf"), "LC_ALL": "C"}
        # What it does is in /var/log/unattended-upgrades
        args = ["unattended-upgrade", *(["-v", "--dry-run"] if dry else [])]
        with subprocess.Popen(args, env={**env, "DEBIAN_FRONTEND": "noninteractive"}) as process:
            stopping = False
            while True:
                try:
                    code = process.wait(LOOK_S)
                    break
                except subprocess.TimeoutExpired:
                    if not stopping and (stop.asked or (not dry and someone_rows())):
                        say("stopping after this package")
                        process.send_signal(signal.SIGTERM)  # it finishes the package it is at
                        stopping = True
        return "stopped" if stopping else "done" if code == 0 else "failed"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def renew_oarlink() -> str:
    """Restart Oarlink when it runs on replaced libraries. Returns what went wrong, or ""."""
    pid = command("systemctl", "show", "oarlink", "-p", "MainPID", "--value").stdout.strip()
    if not pid.isdigit() or pid == "0" or not uses_old_libraries(pid):
        return ""
    import fcntl

    # An update of Oarlink itself, that watches whether the new version keeps running, comes first
    with at("run/lock/oarlink-update.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return ""
        if someone_rows():  # tomorrow night then
            return ""
        say("restarting Oarlink, for the new libraries")
        command("systemctl", "restart", "oarlink")
        time.sleep(OARLINK_STARTS_S)
        if command("systemctl", "is-active", "oarlink").stdout.strip() != "active":
            return "Oarlink does not run since the system updates"
    return ""


def failed(message: str) -> int:
    say(message)
    count = int(read_status().get("failed_in_a_row") or 0) + 1
    write_status(time=int(time.time()), ok=False, message=message, failed_in_a_row=count)
    return 1


def run(dry: bool = False) -> int:
    stop = Stop()
    signal.signal(signal.SIGTERM, stop)
    if not dry and someone_rows():
        say("someone is rowing; the next night then")
        write_status(skipped=int(time.time()))
        return 0
    if shutil.disk_usage(ROOT).free < ROOM_MB * 1_000_000:
        return failed("no room for updates on the SD card")
    if shutil.which("unattended-upgrade") is None:
        return failed("unattended-upgrades is not installed; turn the updates off and on again")
    fetched = command(
        "apt-get", "update", "-qq", "-o", "APT::Update::Error-Mode=any", "-o", "DPkg::Lock::Timeout=300"
    )
    if fetched.returncode:
        print(fetched.stderr, file=sys.stderr, flush=True)
        return failed("the list of updates could not be fetched")
    before = versions()
    went = "done"
    for origins, only in ((DEBIAN, ()), (RASPBERRY_PI, FROM_RASPBERRY_PI)):
        if went == "done" and not stop.asked:
            went = install_round(origins, only, stop, dry)
    if dry:
        return int(went == "failed")
    after = versions()
    installed = [f"{name} {version}" for name, version in after.items() if before.get(name) != version]
    say(f"installed: {', '.join(installed) or 'nothing new'}")
    if installed:
        write_status(installed=installed, installed_at=int(time.time()))
    waiting = still_waiting()
    trouble = "" if stop.asked else renew_oarlink()
    write_status(waiting=waiting, restart_needed=restart_needed())
    if went == "failed":
        return failed("an update could not be installed")
    if trouble:
        return failed(trouble)
    if went == "stopped":  # the rest comes the next night
        write_status(skipped=int(time.time()))
    write_status(time=int(time.time()), ok=True, message="", failed_in_a_row=0)
    return 0


# ---------------------------------------------------------------- on and off


def updates_itself() -> bool:
    """The owner has Debian's own nightly updates on already."""
    out = command("apt-config", "dump", "APT::Periodic::Unattended-Upgrade").stdout
    found = re.search(r'"(.*)"', out)
    return found is not None and found[1] not in ("", "0")


def turn_on() -> int:
    if updates_itself():
        say("this Pi installs updates by itself already; left as it is")
        write_status(on=False, reason="own")
        return 1
    if "l=Debian-Security" not in command("apt-cache", "policy").stdout:
        # 32-bit Raspberry Pi OS: its packages come from Raspbian, without a security archive
        say("this system has no security updates of Debian's own")
        write_status(on=False, reason="no-security-archive")
        return 1
    if shutil.which("unattended-upgrade") is None:
        say("installing Debian's unattended-upgrades")
        subprocess.run(
            ["debconf-set-selections"], text=True, check=True,  # its own nightly run stays off
            input="unattended-upgrades unattended-upgrades/enable_auto_updates boolean false\n",
        )  # fmt: skip
        command("apt-get", "update", "-qq", "-o", "DPkg::Lock::Timeout=300")
        got = command(
            "apt-get", "install", "-y", "-qq", "--no-install-recommends", "-o", "DPkg::Lock::Timeout=300",
            "unattended-upgrades",
        )  # fmt: skip
        if got.returncode:
            print(got.stderr, file=sys.stderr, flush=True)
            write_status(on=False, reason="not-installed")
            say("unattended-upgrades could not be installed")
            return 1
        # It waits in memory for a shutdown, to install then: not wanted here
        command("systemctl", "disable", "--now", "unattended-upgrades.service")
    done = command("systemctl", "enable", "--now", TIMER)
    if done.returncode:
        print(done.stderr, file=sys.stderr, flush=True)
        write_status(on=False, reason="no-timer")
        return 1
    write_status(
        on=True, reason="", failed_in_a_row=0, waiting=still_waiting(), restart_needed=restart_needed()
    )
    say("on: security updates every night, when nobody rows")
    return 0


def turn_off() -> int:
    command("systemctl", "disable", "--now", TIMER)
    command("systemctl", "stop", "oarlink-os-updates.service")  # at work: it finishes a package first
    with locked():
        write_status(on=False, reason="")
    say("off")
    return 0


def asked_on_the_web() -> int:
    """The web service may ask for these three words only; it can't change what they do."""
    request = at("var/lib/oarlink/os-updates/request")
    try:
        # The folder is the web service's: no link to follow, and no pipe to wait for
        with open(os.open(request, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            word = f.read(10).strip()
        if word == b"on":
            with locked():
                return turn_on()
        if word == b"off":
            return turn_off()
        if word == b"run" and read_status().get("on"):
            command("systemctl", "start", "--no-block", "oarlink-os-updates.service")
        return 0
    except FileNotFoundError:
        return 0
    finally:
        request.unlink(missing_ok=True)


def main(args: list[str]) -> int:
    what = args[0] if len(args) == 1 else ""
    if what == "status":
        print(json.dumps(read_status() or {"on": False}, indent=2))
        return 0
    if what not in ("on", "off", "try", "run", "web"):
        print("oarlink-os-updates: on, off, try, run or status", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("oarlink-os-updates: run with sudo", file=sys.stderr)
        return 1
    if what == "web":
        return asked_on_the_web()
    if what == "off":
        return turn_off()
    with locked():
        return turn_on() if what == "on" else run(dry=what == "try")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

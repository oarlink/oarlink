# SPDX-License-Identifier: GPL-3.0-only
"""Are the files Oarlink has outside its own folder those of this version?

An update from Settings renews the Python package only: it runs as the service user, on purpose.
The systemd units, the update helpers, the Wi-Fi watchdog and the udev rule are the system's, put
there by install.sh with sudo. When a release changes one of them, the old one stays until someone
runs the setup again; the code review of 23 Dec 2026 found that nothing said so.
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import __version__
from .setup_pi import deploy_dir

log = logging.getLogger(__name__)

UNITS = "etc/systemd/system"
# in deploy/ -> where install.sh puts it. Not the polkit rule: only root can read its folder.
FILES = {
    "oarlink.service": f"{UNITS}/oarlink.service",
    "oarlink-update": "usr/local/sbin/oarlink-update",
    "oarlink-update.path": f"{UNITS}/oarlink-update.path",
    "oarlink-update.service": f"{UNITS}/oarlink-update.service",
    "wifi_watchdog.sh": "usr/local/sbin/oarlink-wifi-watchdog",
    "oarlink-wifi-watchdog.service": f"{UNITS}/oarlink-wifi-watchdog.service",
    "oarlink-wifi-watchdog.timer": f"{UNITS}/oarlink-wifi-watchdog.timer",
    "os_updates.py": "usr/local/sbin/oarlink-os-updates",
    "oarlink-os-updates.service": f"{UNITS}/oarlink-os-updates.service",
    "oarlink-os-updates.timer": f"{UNITS}/oarlink-os-updates.timer",
    "oarlink-os-updates-request.path": f"{UNITS}/oarlink-os-updates-request.path",
    "oarlink-os-updates-request.service": f"{UNITS}/oarlink-os-updates-request.service",
    "health_check.sh": "usr/local/sbin/oarlink-health",
    "oarlink-wifi.conf": "etc/NetworkManager/conf.d/oarlink-wifi.conf",
    "70-oarlink.rules": "etc/udev/rules.d/70-oarlink.rules",
}
# One line to paste on the Pi; the version that runs now, so nothing else changes. From a venv of the
# user's own: root must not run code from /opt/oarlink/venv, which the service user can change.
COMMAND = (
    f"python3 -m venv ~/oarlink-setup && ~/oarlink-setup/bin/pip install oarlink=={__version__} "
    "&& sudo ~/oarlink-setup/bin/oarlink-setup --enable"
)
PROBLEM = (
    "Some of Oarlink's system files on the Pi are from an older version. "
    "Settings, Oarlink and the Pi, shows the command that renews them."
)


def _works(data: bytes) -> list[bytes]:
    """The lines that do something: another remark in a file is no reason to run a command with sudo."""
    return [x.rstrip() for x in data.splitlines() if x.strip() and not x.lstrip().startswith(b"#")]


def outdated(root: Path = Path("/"), shipped: Path | None = None) -> list[str]:
    """The installed files that differ from this version's, or are missing. Empty where Oarlink is
    not installed as a service (a developer's computer)."""
    if not (root / FILES["oarlink.service"]).exists():
        return []
    shipped = deploy_dir() if shipped is None else shipped
    out = []
    for name, place in FILES.items():
        try:
            mine = (shipped / name).read_bytes()
        except OSError as exc:  # a package without its deploy files: nothing to compare with
            log.warning("Could not compare %s: %s", name, exc)
            continue
        try:
            installed = (root / place).read_bytes()
        except FileNotFoundError:
            installed = b""
        except OSError:
            continue
        if _works(installed) != _works(mine):
            out.append("/" + place)
    if out:
        log.warning("System files from another version of Oarlink: %s", ", ".join(out))
    return out

# SPDX-License-Identifier: GPL-3.0-only
"""One text file to send along with a question (28 Dec 2026): what Oarlink runs on, what it is connected to,
its settings and its log. Until then every report of a problem took SSH and journalctl.

The service may not read the system's journal, so it keeps its own last lines in memory, and those of the
run before in a file written when that run ended. What says who you are is left out or cut short: the PIN,
keys, your goal and body numbers, addresses, serial numbers. It is one plain file, so that everybody can
read what they share.
"""

from __future__ import annotations

import json
import logging
import platform
import re
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from importlib import metadata
from pathlib import Path
from typing import Any

from . import __version__
from .settings import Settings

LINES = 4000
BEFORE_LINES = 1500
BEFORE_FILE = "log-before.txt"
FORMAT = "%(asctime)s %(name)s %(levelname)s %(message)s"
PACKAGES = ("bleak", "bumble", "openant", "aiohttp", "pyserial", "gpiod", "anthropic")
# Said only as set or not: they are about you, or open something
PERSONAL = {
    "web": ("pin_hash",),
    "coach": ("ftp_w", "w_prime_j", "max_hr", "weight_kg", "hr_zones"),
    "claude": ("goal",),
    "mqtt": ("broker", "username"),
}
LOG = logging.getLogger(__name__)

_MASKS: list[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    (
        re.compile(r"(?<![0-9A-Fa-f])((?:[0-9A-Fa-f]{2}[:_-]){3})(?:[0-9A-Fa-f]{2}[:_-]){2}[0-9A-Fa-f]{2}\b"),
        r"\1xx:xx:xx",
    ),
    (re.compile(r"\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b(?!\.\d)"), r"\1.x.x"),
    (re.compile(r"\b(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}\b|\b(?:[0-9a-f]{1,4}:)+:[0-9a-f:]*", re.I), "x:x"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "someone@x"),
    (re.compile(r"\b(oarlink_|sk-|Bearer )[\w.-]+"), r"\1x"),
    (re.compile(r"((?:api_?key|token|secret|password|code)\W{1,4})[\w.-]{6,}", re.I), r"\1x"),
    (re.compile(r"\b([0-9A-F]{4})(?=[0-9A-F]*\d)[0-9A-F]{4}\b"), r"\1xxxx"),  # a strap's number in its name
]


def masked(text: str) -> str:
    for pattern, by in _MASKS:
        text = pattern.sub(by, text)
    return text


class Kept(logging.Handler):
    """The last lines of the log, for the report."""

    def __init__(self, lines: int = LINES) -> None:
        super().__init__()
        self.lines: deque[str] = deque(maxlen=lines)
        self.setFormatter(logging.Formatter(FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(self.format(record))
        except Exception:
            self.handleError(record)

    def save(self, state: Path) -> None:
        """At the end of a run: its last lines, for the next one's report."""
        path = state / BEFORE_FILE
        try:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text("\n".join([*self.lines][-BEFORE_LINES:]) + "\n", encoding="utf-8")
            tmp.chmod(0o600)
            tmp.replace(path)
        except OSError as exc:
            LOG.warning("Could not keep the log in %s: %s", path, exc)


KEPT = Kept()


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip("\0\n ")
    except OSError:
        return ""


def _version(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "not installed"


def system() -> dict[str, str]:
    release = dict(line.split("=", 1) for line in _read("/etc/os-release").splitlines() if "=" in line)
    up = _read("/proc/uptime").split(" ")[0]
    return {
        "Oarlink": __version__,
        "Pi": _read("/proc/device-tree/model") or platform.machine(),
        "System": release.get("PRETTY_NAME", platform.system()).strip('"') + ", " + platform.release(),
        "Python": sys.version.split()[0],
        "On for": f"{float(up) / 3600:.1f} hours" if up else "unknown",
        **{name: _version(name) for name in PACKAGES},
    }


def without_personal(s: Settings) -> dict[str, Any]:
    out = asdict(s)
    for section, keys in PERSONAL.items():
        for key in keys:
            out[section][key] = "(set)" if out[section][key] else "(not set)"
    return out


def report(
    settings: Settings, status: dict[str, Any], problems: list[str], radios: list[Any], state: Path
) -> str:
    def part(title: str, text: str) -> str:
        return f"== {title}\n{text or '(nothing)'}\n"

    def data(value: Any) -> str:
        return json.dumps(value, indent=1, ensure_ascii=False, default=str)

    if "people" in status:  # who rows here: their names say who you are
        people = status["people"]
        rows = [{**p, "name": "(set)" if p.get("name") else ""} for p in people.get("list", [])]
        status = {**status, "people": {**people, "list": rows}}
    before = _read(str(state / BEFORE_FILE))
    parts = [
        f"Oarlink's report of {time.strftime('%Y-%m-%d %H:%M')}. Your PIN, keys, names, goal and body "
        "numbers are not in it, and addresses are cut short. Read it through before you share it.\n",
        part("Runs on", "\n".join(f"{k}: {v}" for k, v in system().items())),
        part("Alerts", "\n".join(problems)),
        part("Bluetooth radios", "\n".join(str(r) for r in radios)),
        part("Status", data(status)),
        part("Settings", data(without_personal(settings))),
        part("Log of the run before", before),
        part("Log of this run", "\n".join(KEPT.lines)),
    ]
    return masked("\n".join(parts))

# SPDX-License-Identifier: GPL-3.0-only
"""How the Pi's own security updates went, for Settings and the alerts.

deploy/os_updates.py installs them as root and writes its status file; this only reads that. Nothing
is shown on a Pi where they are off: its owner updates it by hand, and Oarlink doesn't know when.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

STATUS = "var/lib/oarlink-os-updates/status.json"
FAILED_NIGHTS = 2  # one failed night is often the network, and the next one makes it right
SILENT_S = 4 * 86400.0  # nights are skipped when someone rows or the Pi is off, but not four in a row


class SystemUpdates:
    def __init__(self, root: Path = Path("/"), clock: Any = time.time) -> None:
        self.root = root
        self.clock = clock

    def _read(self) -> tuple[dict[str, Any], float]:
        """The status, and when it was written; empty while the updates are off."""
        path = self.root / STATUS
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
            at = path.stat().st_mtime
        except (OSError, ValueError):
            return {}, 0.0
        return (found, at) if isinstance(found, dict) and found.get("on") else ({}, 0.0)

    def _started_at(self) -> float:
        """When the Pi was last started; 0 when the system doesn't say."""
        try:
            for line in (self.root / "proc/stat").read_text().splitlines():
                if line.startswith("btime "):
                    return float(line.split()[1])
        except (OSError, ValueError, IndexError):
            pass
        return 0.0

    def status(self) -> dict[str, Any] | None:
        """For Settings; None while they are off."""
        found, at = self._read()
        if not found:
            return None
        waiting = found.get("waiting")
        return {
            "time": found.get("time"),
            "ok": found.get("ok"),
            "message": str(found.get("message") or ""),
            "installed": [str(i) for i in found.get("installed") or []],
            "installed_at": found.get("installed_at"),
            "waiting": len(waiting) if isinstance(waiting, list) else 0,
            # as it was that night: a Pi started since has the new libraries
            "restart_needed": bool(found.get("restart_needed")) and self._started_at() < at,
        }

    def problems(self) -> list[str]:
        found, at = self._read()
        if not found:
            return []
        failed = found.get("failed_in_a_row")
        if isinstance(failed, int) and failed >= FAILED_NIGHTS:
            why = str(found.get("message") or "no reason given")
            return [
                f"The Pi's security updates failed {failed} nights in a row: {why}. Check the Pi's internet "
                "connection and the room on its SD card, or run on it: "
                "sudo apt update && sudo apt full-upgrade"
            ]
        if self.clock() - max(at, self._started_at()) > SILENT_S:
            return [
                "The Pi's security updates have not run for days. Run on the Pi: "
                "sudo oarlink-os-updates on && sudo oarlink-os-updates run"
            ]
        return []

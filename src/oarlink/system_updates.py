# SPDX-License-Identifier: GPL-3.0-only
"""How the Pi's own security updates went, for Settings and the alerts.

deploy/os_updates.py installs them as root and writes its status file. This reads that, and leaves the
page's on or off as a request beside Oarlink's own files, which systemd hands to that script. Without
its unit (Oarlink from a checkout, or system files from before 0.2.0) Settings shows no switch.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

STATUS = "var/lib/oarlink-os-updates/status.json"
HELPER = "etc/systemd/system/oarlink-os-updates-request.path"  # waits for the request
REQUEST = "os-updates/request"  # in Oarlink's state folder
STUCK_S = 20 * 60.0  # turning on installs a package first: minutes on a slow card, not this long
FAILED_NIGHTS = 2  # one failed night is often the network, and the next one makes it right
SILENT_S = 4 * 86400.0  # nights are skipped when someone rows or the Pi is off, but not four in a row


class SystemUpdates:
    def __init__(self, root: Path = Path("/"), clock: Any = time.time, state: Path | None = None) -> None:
        self.root = root
        self.clock = clock
        self.request = (state or root / "var/lib/oarlink") / REQUEST

    def _asked(self) -> tuple[str, float]:
        """What the page asked for and is not done yet ("on", "off" or ""), and for how long already."""
        try:
            word = self.request.read_text(encoding="ascii").strip()
            return (word, self.clock() - self.request.stat().st_mtime) if word in ("on", "off") else ("", 0.0)
        except (OSError, ValueError):
            return "", 0.0

    def switch(self, on: bool) -> str | None:
        """Ask for them on or off; what stands in the way, or None. The helper removes the request."""
        if not (self.root / HELPER).exists():
            return "this Pi doesn't have the part that installs them"
        word, since = self._asked()
        if word and since < STUCK_S:
            return "the last change is still being made"
        try:
            self.request.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            new = self.request.with_name("request.new")
            new.write_text("on\n" if on else "off\n", encoding="ascii")
            new.replace(self.request)  # whole at once: this starts the helper
        except OSError as exc:
            return f"could not ask for it ({exc.strerror or exc})"
        return None

    def _read(self) -> tuple[dict[str, Any], float]:
        """The status, and when it was written; empty while the updates are off."""
        path = self.root / STATUS
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
            at = path.stat().st_mtime
        except (OSError, ValueError):
            return {}, 0.0
        return (found, at) if isinstance(found, dict) and found.get("on") else ({}, 0.0)

    def _why_off(self) -> str:
        """Why the helper could not turn them on (its word for it); "" when nobody asked."""
        try:
            found = json.loads((self.root / STATUS).read_text(encoding="utf-8"))
            return str(found.get("reason") or "")
        except (OSError, ValueError, AttributeError):
            return ""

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
        """For Settings; None where there is nothing to switch."""
        word, since = self._asked()
        asked = {"asked": word, "stuck": bool(word) and since >= STUCK_S}
        found, at = self._read()
        if not found:
            if not (self.root / HELPER).exists():
                return None
            return {"on": False, "reason": self._why_off(), **asked}
        waiting = found.get("waiting")
        return {
            "on": True,
            **asked,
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

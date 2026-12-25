# SPDX-License-Identifier: GPL-3.0-only
"""Your saved sessions for an AI assistant: a Model Context Protocol server on the Pi.

Open point 13 (21 Dec 2026), after openrowingmonitor 0.9.8 (Jaap van Ekris, discussion #272):
Claude or another assistant can search your sessions, read one with the coach's analysis, follow
the force at one place in the drive, compare the four quarters of a session and see the weeks.

- Read only: no tool changes anything.
- Off by default ([mcp] enabled in Settings, AI assistants).
- Only from the home network (a private, link-local or loopback address), and only with the key
  made in Settings; Oarlink keeps only its SHA-256, the key itself is shown once.
- Streamable HTTP at /mcp on Oarlink's own web server (POST, JSON answers, no event stream), the
  protocol's JSON-RPC written out here: no extra library on the Pi.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any

from . import __version__
from .session_index import SessionIndex
from .session_views import SessionViews

log = logging.getLogger(__name__)

KEY_FILE = (
    "mcp.json"  # beside the settings, readable by the service only: the key's hash, when made, last used
)
USED_EVERY_S = 600.0  # "last used" is written at most this often (not a file write per request)
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")  # newest first; the newest is offered
INSTRUCTIONS = (
    "Oarlink's saved rowing sessions from an indoor rower, read only. Start with search_sessions; "
    "get_session gives one with the coach's analysis (intervals, rhythm, force curve shape, findings) "
    "and Claude's report when there is one. Force is in newton (unless a result's "
    "unit says otherwise), power in watts, times in seconds from the first stroke. "
    "force_at_position follows the force at one place of the drive (0 = catch, "
    "100 = finish) over a session; curves_by_quarter gives four mean curves, one per quarter, to see "
    "how the stroke changes with fatigue. weekly_trends gives distance, time and time per zone per week."
)


def key_path(secrets_dir: Path) -> Path:
    return secrets_dir / KEY_FILE


def _sha(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_key(secrets_dir: Path) -> str:
    """A new key; the old one stops working. Only its hash is kept."""
    from .uploads import save_secret

    key = "oarlink_" + secrets.token_urlsafe(32)
    save_secret(key_path(secrets_dir), {"key_sha256": _sha(key), "created_at": time.time()})
    return key


def has_key(secrets_dir: Path) -> bool:
    return bool(key_info(secrets_dir)["key_set"])


def key_info(secrets_dir: Path) -> dict[str, Any]:
    """For the Settings page: is there a key, when it was made and last used (epoch seconds). No secret."""
    from .uploads import read_secret

    data = read_secret(key_path(secrets_dir)) or {}
    return {
        "key_set": bool(data.get("key_sha256")),
        "created_at": data.get("created_at"),
        "last_used_at": data.get("last_used_at"),
    }


def note_use(secrets_dir: Path, now: float | None = None) -> None:
    """A request with the key came in: keep when, at most every USED_EVERY_S."""
    from .uploads import read_secret, save_secret

    now = time.time() if now is None else now
    data = read_secret(key_path(secrets_dir)) or {}
    if not data.get("key_sha256") or now - float(data.get("last_used_at") or 0) < USED_EVERY_S:
        return
    save_secret(key_path(secrets_dir), {**data, "last_used_at": now})


def remove_key(secrets_dir: Path) -> None:
    """No key: every assistant is refused until a new one is made."""
    key_path(secrets_dir).unlink(missing_ok=True)


def key_ok(secrets_dir: Path, header: str) -> bool:
    from .uploads import read_secret

    data = read_secret(key_path(secrets_dir)) or {}
    want = str(data.get("key_sha256", ""))
    scheme, _, key = header.partition(" ")
    if not want or scheme.lower() != "bearer" or not key.strip():
        return False
    return hmac.compare_digest(_sha(key.strip()), want)


def from_home(address: str | None) -> bool:
    """A client in the home network: a private, link-local or loopback address."""
    try:
        ip = ipaddress.ip_address((address or "").split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


# ---------------------------------------------------------------------------- the tools

_DATE = {
    "type": "string",
    "description": "a day as YYYY-MM-DD, local time",
    "pattern": r"^\d{4}-\d{2}-\d{2}$",
}
_ID = {"type": "string", "description": "a session id, as search_sessions gives it (YYYY-MM-DDTHHMMSS)"}
_READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_sessions",
        "title": "Search rowing sessions",
        "description": "Saved rowing sessions, newest first, with their totals: date, minutes, distance, "
        "strokes, average and steady power, stroke rate, heart rate, number of intervals, and whether the "
        "rower sent force curves. All filters are optional.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {**_DATE, "description": "from this day on (YYYY-MM-DD)"},
                "until": {**_DATE, "description": "up to and including this day (YYYY-MM-DD)"},
                "min_distance_m": {"type": "number", "minimum": 0},
                "min_minutes": {"type": "number", "minimum": 0},
                "with_intervals": {
                    "type": "boolean",
                    "description": "true: only sessions with hard efforts; false: none",
                },
                "include_drills": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
            },
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "get_session",
        "title": "One rowing session with its analysis",
        "description": "One session as the coach page shows it: totals, the coach's analysis (intervals with "
        "their force curves, Easy rowing, rhythm, findings, Kleshnev's figures), power and heart-rate zones, "
        "and Claude's report when there is one. Not the strokes themselves: use force_at_position or "
        "curves_by_quarter for those.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": _ID},
            "required": ["session_id"],
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "force_at_position",
        "title": "Force at one place in the drive",
        "description": "The force at one fixed place of the drive (0 = the catch, 100 = the finish, as a "
        "share of each stroke's drive), stroke by stroke over the session, with power and stroke rate, and "
        "the mean per quarter of the session. Shows where in the stroke force fades as you tire. Needs a "
        "rower that sends force curves (SmartRow, Concept2, SkillRow, a flywheel sensor).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": _ID,
                "position_pct": {"type": "number", "minimum": 0, "maximum": 100},
            },
            "required": ["session_id", "position_pct"],
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "curves_by_quarter",
        "title": "Four force curves per session",
        "description": "The mean force curve of each quarter of the session's strokes, catch to finish, in "
        "the result's unit, newton for most rowers (not scaled, so a weaker quarter shows), with its peak "
        "and where the peak falls.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": _ID,
                "rowing": {
                    "type": "string",
                    "enum": ["all", "easy"],
                    "default": "all",
                    "description": "easy: the Easy rowing only, to compare like with like",
                },
            },
            "required": ["session_id"],
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "weekly_trends",
        "title": "Rowing per week",
        "description": "Per week: sessions, distance, rowing time, and time per power and heart-rate zone; "
        "the best efforts; and the coach's sentences on the trends (steady power, stroke length, curve "
        "shape).",
        "inputSchema": {
            "type": "object",
            "properties": {"weeks": {"type": "integer", "minimum": 1, "maximum": 104, "default": 12}},
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
]

DROP_FROM_SESSION = (
    "strokes_detail",
    "rows",
    "force_curves",
    "force_curve_cm",
)  # large and in the other tools


class ToolError(Exception):
    """A tool's own error, told to the assistant as the tool's result (isError), not a protocol error."""


class McpServer:
    def __init__(self, sessions_dir: Path, views: SessionViews | None = None) -> None:
        self.views = views or SessionViews(sessions_dir)
        self.index = SessionIndex(sessions_dir, self.views)

    async def handle(self, message: Any) -> dict[str, Any] | None:
        """One JSON-RPC message; None for a notification (answered with 202 and no body)."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "a JSON-RPC 2.0 request, please (one at a time)")
        method, mid = message.get("method"), message.get("id")
        if "id" not in message:
            return None  # notifications/initialized, cancelled: nothing to answer
        params = message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _result(
                mid,
                {
                    "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "oarlink", "title": "Oarlink", "version": __version__},
                    "instructions": INSTRUCTIONS,
                },
            )
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": TOOLS})
        if method == "tools/call":
            name, args = str(params.get("name")), params.get("arguments") or {}
            if name not in {t["name"] for t in TOOLS}:
                return _error(mid, -32602, f"no tool called {name!r}")
            if not isinstance(args, dict):
                return _error(mid, -32602, "arguments must be an object")
            try:
                data = await asyncio.to_thread(self._call, name, args)
            except (ToolError, ValueError, LookupError, TypeError) as exc:
                return _result(mid, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
            except Exception:
                log.exception("MCP tool %s failed", name)
                failed = [{"type": "text", "text": "Oarlink failed on this; see its log."}]
                return _result(mid, {"content": failed, "isError": True})
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            return _result(mid, {"content": [{"type": "text", "text": text}], "structuredContent": data})
        return _error(mid, -32601, f"no method {method!r}")

    def _call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "search_sessions":
            known = {
                "since",
                "until",
                "min_distance_m",
                "min_minutes",
                "with_intervals",
                "include_drills",
                "limit",
            }
            extra = set(args) - known
            if extra:
                raise ToolError(f"unknown arguments: {', '.join(sorted(extra))}")
            return {"sessions": self.index.search(**args)}
        if name == "get_session":
            session_id = str(args.get("session_id", ""))
            view = self.views.session(session_id)
            if view is None:
                raise ToolError(f"no saved session {session_id!r}; search_sessions lists them")
            return {k: v for k, v in view.items() if k not in DROP_FROM_SESSION}
        if name == "force_at_position":
            return self.index.force_at(str(args.get("session_id", "")), float(args.get("position_pct", -1)))
        if name == "curves_by_quarter":
            return self.index.curves_by_quarter(
                str(args.get("session_id", "")), rowing=str(args.get("rowing", "all"))
            )
        weeks = int(args.get("weeks", 12))
        if not 1 <= weeks <= 104:
            raise ToolError("weeks must be 1-104")
        progress = self.views.progress(weeks=weeks)
        return {"weeks": weeks, "by_week": progress["by_week"], "bests": progress["bests"],
                "findings": progress["findings"]}  # fmt: skip


def _result(mid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}

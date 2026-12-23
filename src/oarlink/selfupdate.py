# SPDX-License-Identifier: GPL-3.0-only
"""Updates from the Settings page: is there a newer Oarlink on PyPI, and install it when asked.

Oarlink looks on PyPI once a day (and when Settings asks) and only says so: it never installs by
itself. When someone logged in on Settings chooses a version, Oarlink downloads that version's
wheel from PyPI's file host, checks it against the SHA-256 PyPI lists for it, and leaves it with
a request in <state dir>/update. The service may not change its own installation (systemd's
ProtectSystem), so a separate systemd unit (deploy/oarlink-update.path, installed by install.sh)
sees the request and runs /usr/local/sbin/oarlink-update web: pip installs the wheel into the venv
as the service user, the service restarts, and the helper watches that it keeps running; if it
doesn't, it puts the version from before back. It writes how it went to result.json, which the page
shows, and removes the request at the very end. The version that was running is remembered, for one
button back.

Only final releases (numbers and dots) count, and only versions not yanked on PyPI. Nothing older
than FIRST_WITH_UPDATES is offered: a version without this page has no way back (20 Dec 2026:
going back to 0.1.0 left Settings without its Updates).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from . import __version__
from .system_files import COMMAND as SYSTEM_COMMAND

log = logging.getLogger(__name__)

PROJECT = "oarlink"
PYPI_JSON = f"https://pypi.org/pypi/{PROJECT}/json"
RELEASE_NOTES = "https://api.github.com/repos/oarlink/oarlink/releases/tags/v{version}"
RELEASE_PAGE = "https://github.com/oarlink/oarlink/releases/tag/v{version}"
FILE_HOST = "https://files.pythonhosted.org/"
FIRST_WITH_UPDATES = (0, 1, 1)
CHECK_EVERY_S = 24 * 3600
FIRST_CHECK_S = 120  # after the start, once the radios are up
RECHECK_BEFORE_INSTALL_S = 600
MAX_WHEEL_BYTES = 20 * 1024 * 1024
NOTES_CHARS = 3000
WHEEL_NAME = re.compile(rf"^{PROJECT}-(\d+(?:\.\d+)*)-py3-none-any\.whl$")
REQUEST = "request"
RESULT = "result.json"
INSTALLED = "installed.json"  # {"previous": version that ran before, "to": version asked for}

FetchJson = Callable[[str], Awaitable[Any]]
FetchBytes = Callable[[str, int], Awaitable[bytes]]


def parse_version(text: str) -> tuple[int, ...] | None:
    """'0.10.2' -> (0, 10, 2); None for anything else (pre-releases, dev builds)."""
    if not re.fullmatch(r"\d+(?:\.\d+)*", text):
        return None
    return tuple(int(part) for part in text.split("."))


def has_updates(version: str) -> bool:
    """Whether that version has Settings' Updates, so one can come back from it."""
    parsed = parse_version(version)
    return parsed is not None and parsed >= FIRST_WITH_UPDATES


def releases(pypi: dict[str, Any]) -> dict[str, dict[str, str]]:
    """PyPI's JSON -> {version: {"url", "sha256", "filename"}} for final releases with a usable wheel."""
    out: dict[str, dict[str, str]] = {}
    for version, files in (pypi.get("releases") or {}).items():
        if parse_version(version) is None or not isinstance(files, list):
            continue
        for f in files:
            if not isinstance(f, dict) or f.get("yanked") or f.get("packagetype") != "bdist_wheel":
                continue
            name, url = str(f.get("filename", "")), str(f.get("url", ""))
            sha = str((f.get("digests") or {}).get("sha256", ""))
            m = WHEEL_NAME.match(name)
            sha_ok = re.fullmatch(r"[0-9a-f]{64}", sha) is not None
            if m and m.group(1) == version and url.startswith(FILE_HOST) and sha_ok:
                out[version] = {"url": url, "sha256": sha, "filename": name}
    return out


def plain_notes(markdown: str) -> str:
    """Release notes as plain text for the page: links as their words, no code marks, no
    attribution line, at most NOTES_CHARS."""
    lines = [ln for ln in markdown.replace("\r\n", "\n").split("\n") if "Generated with" not in ln]
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", "\n".join(lines))
    text = text.replace("`", "").strip()
    return text if len(text) <= NOTES_CHARS else text[:NOTES_CHARS].rstrip() + " …"


async def _fetch_json(url: str) -> Any:
    import aiohttp

    headers = {"Accept": "application/json", "User-Agent": f"oarlink/{__version__}"}
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as http,
        http.get(url, headers=headers) as resp,
    ):
        resp.raise_for_status()
        return await resp.json(content_type=None)


async def _fetch_bytes(url: str, limit: int) -> bytes:
    import aiohttp

    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as http,
        http.get(url, headers={"User-Agent": f"oarlink/{__version__}"}) as resp,
    ):
        resp.raise_for_status()
        data = bytearray()
        async for chunk in resp.content.iter_chunked(65536):
            data += chunk
            if len(data) > limit:
                raise ValueError("the file is larger than an Oarlink wheel can be")
        return bytes(data)


class Updater:
    def __init__(
        self,
        state_dir: Path,
        current: str = __version__,
        fetch_json: FetchJson = _fetch_json,
        fetch_bytes: FetchBytes = _fetch_bytes,
        clock: Callable[[], float] = time.time,
        system_files: list[str] | None = None,  # those of another version (system_files.py)
    ) -> None:
        self.dir = state_dir / "update"
        self.current = current
        self.fetch_json = fetch_json
        self.fetch_bytes = fetch_bytes
        self.clock = clock
        self.system_files = system_files or []
        self._releases: dict[str, dict[str, str]] = {}
        self._latest: str | None = None
        self._notes: str = ""
        self._checked_at: float | None = None
        self._check_error: str | None = None
        self._busy: str | None = None  # what is being done: "checking", "downloading 0.2.0"
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ checking

    async def check(self) -> None:
        """Look on PyPI. Never raises: a failure is kept for the page."""
        async with self._lock:
            self._busy = "checking"
            try:
                found = releases(await self.fetch_json(PYPI_JSON))
            except Exception as exc:  # offline, PyPI down, odd JSON: say so, try again later
                self._check_error = f"could not reach PyPI ({exc.__class__.__name__})"
                log.info("Update check: %s", self._check_error)
                return
            finally:
                self._busy = None
            self._releases, self._check_error, self._checked_at = found, None, self.clock()
            latest = max(found, key=lambda v: parse_version(v) or ()) if found else None
            if latest != self._latest:
                self._latest, self._notes = latest, ""
                if latest is not None and self.newer(latest):
                    self._notes = await self._release_notes(latest)
                    log.info("Oarlink %s is available (running %s); see Settings", latest, self.current)

    async def _release_notes(self, version: str) -> str:
        try:
            body = (await self.fetch_json(RELEASE_NOTES.format(version=version))).get("body") or ""
        except Exception:  # the notes are a courtesy; the link on the page still works
            return ""
        return plain_notes(str(body))

    def newer(self, version: str) -> bool:
        mine, other = parse_version(self.current), parse_version(version)
        return other is not None and (mine is None or other > mine)

    async def run(self) -> None:
        """Look once a day; started with the service."""
        await asyncio.sleep(FIRST_CHECK_S)
        while True:
            await self.check()
            await asyncio.sleep(CHECK_EVERY_S)

    # ------------------------------------------------------------------ installing

    async def install(self, version: str) -> str | None:
        """Download, check and hand over the given version. Returns None, or why not."""
        if self._busy is not None or (self.dir / REQUEST).exists():
            return "an update is already under way"
        if self._checked_at is None or self.clock() - self._checked_at > RECHECK_BEFORE_INSTALL_S:
            await self.check()
        release = self._releases.get(version)
        if release is None:
            return f"version {version} is not on PyPI (or was withdrawn)"
        if version == self.current:
            return f"Oarlink {version} is already running"
        if not has_updates(version):
            return f"Oarlink {version} has no Updates in Settings, so there would be no way back from it"
        async with self._lock:
            self._busy = f"downloading {version}"
            try:
                data = await self.fetch_bytes(release["url"], MAX_WHEEL_BYTES)
            except Exception as exc:
                log.warning("Update to %s: download failed: %s", version, exc)
                return f"the download failed ({exc.__class__.__name__})"
            finally:
                self._busy = None
            if hashlib.sha256(data).hexdigest() != release["sha256"]:
                log.error("Update to %s: the download does not match PyPI's SHA-256; not installed", version)
                return "the download did not match PyPI's checksum; nothing was installed"
            try:
                await asyncio.to_thread(self._hand_over, release["filename"], data, version)
            except OSError as exc:
                log.warning("Update to %s: could not save it: %s", version, exc)
                return f"could not save the update ({exc.strerror or exc})"
        log.info("Update to %s handed to oarlink-update (running %s)", version, self.current)
        return None

    def _hand_over(self, filename: str, data: bytes, version: str) -> None:
        self.dir.mkdir(mode=0o755, exist_ok=True)
        for old in self.dir.glob(f"{PROJECT}-*.whl"):
            old.unlink(missing_ok=True)
        (self.dir / RESULT).unlink(missing_ok=True)
        tmp = self.dir / (filename + ".part")
        tmp.write_bytes(data)
        tmp.replace(self.dir / filename)
        installed = json.dumps({"previous": self.current, "to": version})
        (self.dir / INSTALLED).write_text(installed, encoding="utf-8")
        (self.dir / REQUEST).write_text(version + "\n", encoding="ascii")  # last: this starts the helper

    # ------------------------------------------------------------------ for the page

    def _read(self, name: str) -> dict[str, Any]:
        try:
            data = json.loads((self.dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def status(self) -> dict[str, Any]:
        installed = self._read(INSTALLED)
        result = self._read(RESULT)
        previous = installed.get("previous")
        back = (
            previous
            if isinstance(previous, str)
            and previous != self.current
            and previous in self._releases
            and has_updates(previous)
            else None
        )
        latest = self._latest
        return {
            "current": self.current,
            "latest": latest,
            "newer": latest is not None and self.newer(latest),
            "notes": self._notes if latest is not None and self.newer(latest) else "",
            "notes_url": RELEASE_PAGE.format(version=latest) if latest else None,
            "checked_at": round(self._checked_at) if self._checked_at else None,
            "error": self._check_error,
            "busy": self._busy,
            "pending": (self.dir / REQUEST).exists(),
            "back": back,
            "result": result or None,
            "system_files": self.system_files,
            "system_command": SYSTEM_COMMAND if self.system_files else None,
        }

# SPDX-License-Identifier: GPL-3.0-only
"""Sessions that were discarded or deleted: put back, or gone for good (28 Dec 2026).

recording.move_aside puts a session's files in the discarded folder. Until now they stayed there for
ever, and only a command on the Pi could bring one back or really remove it. Now the page lists them,
and KEEP_DAYS after they were put there they go by themselves.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from pathlib import Path
from typing import Any

from . import recording

log = logging.getLogger(__name__)

KEEP_DAYS = 30
DAY_S = 86400.0
LOOK_EVERY_S = 6 * 3600.0
SUFFIXES = (".json", ".uploads.json", ".claude.json", *recording.RAW_SUFFIXES)


def _files(directory: Path) -> dict[str, list[Path]]:
    """The files in the discarded folder, per session id."""
    out: dict[str, list[Path]] = {}
    folder = directory / recording.DISCARDED
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        session_id, dot, rest = path.name.partition(".")
        if recording.ID_PATTERN.fullmatch(session_id) and dot + rest in SUFFIXES:
            out.setdefault(session_id, []).append(path)
    return out


def _since(paths: list[Path]) -> float:
    """When they were put there: move_aside gives them that time."""
    times = []
    for p in paths:
        try:
            times.append(p.stat().st_mtime)
        except FileNotFoundError:
            continue
    return max(times, default=0.0)


def listed(directory: Path, now: float | None = None) -> list[dict[str, Any]]:
    """Newest first: those that can be put back, and in how many days each goes."""
    now = time.time() if now is None else now
    out = []
    for session_id, paths in _files(directory).items():
        try:
            record = json.loads((directory / recording.DISCARDED / f"{session_id}.json").read_text("utf-8"))
            totals = record["totals"]
            item = {
                "id": session_id,
                "started_at": record["started_at"],
                "rowing_s": round(totals["elapsed_s"]),
                "distance_m": round(totals["distance_m"]),
            }
        except (OSError, ValueError, KeyError, TypeError):
            continue  # its readings alone, of a few pulls at the handle: they go in time
        left = math.ceil(KEEP_DAYS - (now - _since(paths)) / DAY_S)
        out.append({**item, "days_left": max(0, min(KEEP_DAYS, left))})
    return sorted(out, key=lambda x: x["id"], reverse=True)


def put_back(directory: Path, session_id: str) -> bool:
    """The session among the others again; False when it isn't there, or its place is taken."""
    paths = _files(directory).get(session_id, [])
    source = directory / recording.DISCARDED / f"{session_id}.json"
    if source not in paths or recording.session_path(directory, session_id).exists():
        return False
    record = json.loads(source.read_text("utf-8"))
    record.pop("discarded", None)  # Discard marks what it moves
    record["complete"] = True
    for path in paths:
        if path != source:
            path.replace(directory / path.name)
    # The session itself last: until it is there, the others belong to nothing
    recording.write_json(recording.session_path(directory, session_id), record)
    source.unlink(missing_ok=True)
    return True


def erase(directory: Path, session_id: str) -> bool:
    """For good. Whether there was anything."""
    paths = _files(directory).get(session_id, [])
    for path in paths:
        path.unlink(missing_ok=True)
    return bool(paths)


def tidy(directory: Path, now: float | None = None) -> int:
    """Erase what has been there for KEEP_DAYS. How many sessions that were."""
    now = time.time() if now is None else now
    gone = 0
    for session_id, paths in _files(directory).items():
        if now - _since(paths) > KEEP_DAYS * DAY_S:
            gone += erase(directory, session_id)
    if gone:
        log.info("%d session(s) deleted more than %d days ago are gone for good", gone, KEEP_DAYS)
    return gone


async def tidy_loop(directory: Path) -> None:
    while True:
        await asyncio.sleep(LOOK_EVERY_S)  # not at the start: the clock may not be set yet
        await asyncio.to_thread(tidy, directory)

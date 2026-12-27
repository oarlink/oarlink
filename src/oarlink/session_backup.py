# SPDX-License-Identifier: GPL-3.0-only
"""All saved sessions in one zip, and back again (25 Dec 2026).

The sessions are on the Pi's SD card only. The web page downloads them as one file and puts them back
on a new card. What goes in: each session, what was uploaded where (so it isn't sent twice) and Claude's
report; the sensors' raw data only when asked for. No settings, keys or PIN.

Putting back never overwrites: a session the Pi has already stays as it is."""

from __future__ import annotations

import json
import os
import shutil
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import IO, Any

from .recording import ID_PATTERN, RAW_SUFFIXES, list_ids, session_path
from .settings import sync_dir

SIDE_SUFFIXES = (".uploads.json", ".claude.json")
MAX_JSON = 64 * 1024 * 1024  # a session of hours is a few MB
MAX_RAW = 1024 * 1024 * 1024
KEEP_FREE = 200 * 1024 * 1024  # room left on the card for the Pi itself
CHUNK = 256 * 1024
NOT_A_ZIP = "This is not a zip file, or it is damaged."


class BackupError(Exception):
    """In words for the page."""


def _files(directory: Path, raw: bool) -> list[Path]:
    suffixes = (".json", *SIDE_SUFFIXES, *(RAW_SUFFIXES if raw else ()))
    return [p for i in list_ids(directory) for s in suffixes if (p := directory / f"{i}{s}").is_file()]


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:  # deleted or discarded meanwhile
        return 0


def contents(directory: Path) -> dict[str, int]:
    """How many sessions there are, and how much they take without and with the raw data."""
    plain, all_of_it = (sum(_size(p) for p in _files(directory, raw)) for raw in (False, True))
    return {"sessions": len(list_ids(directory)), "bytes": plain, "raw_bytes": all_of_it - plain}


def write_zip(directory: Path, out: IO[bytes], raw: bool = False) -> None:
    """The zip, written to `out` from front to back (it needs no seek, so it can go straight out)."""
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for path in _files(directory, raw):
            try:
                z.write(path, path.name)
            except FileNotFoundError:  # deleted or discarded meanwhile
                continue


def _split(name: str) -> tuple[str, str] | None:
    """(session id, suffix) of a file in the zip, in any folder of it; None for anything else. Only
    these two parts ever make a path, so nothing in a zip can point outside the sessions folder."""
    base = PurePosixPath(name.replace("\\", "/")).name
    session_id, dot, rest = base.partition(".")
    suffix = dot + rest
    if ID_PATTERN.fullmatch(session_id) and suffix in (".json", *SIDE_SUFFIXES, *RAW_SUFFIXES):
        return session_id, suffix
    return None


def _is_session(data: Any, session_id: str) -> bool:
    return (
        isinstance(data, dict)
        and data.get("id") == session_id
        and isinstance(data.get("columns"), list)
        and isinstance(data.get("rows"), list)
        and all(isinstance(r, list) and len(r) == len(data["columns"]) for r in data["rows"])
    )


def _put(z: zipfile.ZipFile, info: zipfile.ZipInfo, path: Path, most: int) -> None:
    """One file of the zip to the card: whole, or not at all."""
    if info.file_size + KEEP_FREE > shutil.disk_usage(path.parent).free:
        raise BackupError("There is not enough room on the Pi's SD card for the rest.")
    tmp = path.with_name(path.name + ".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as dst, z.open(info) as src:
            left = most
            while chunk := src.read(CHUNK):
                left -= len(chunk)
                if left < 0:
                    raise BackupError(f"{path.name} in this file is far larger than Oarlink makes them.")
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _checked(z: zipfile.ZipFile, session_id: str, files: dict[str, zipfile.ZipInfo]) -> bool:
    """Whether the session is one; its upload marks and report are left out when they are not in order."""
    for suffix in [s for s in files if s.endswith(".json")]:
        info = files[suffix]
        try:
            data = json.loads(z.read(info)) if info.file_size <= MAX_JSON else None
        except (ValueError, zipfile.BadZipFile, zlib.error, RecursionError):
            data = None
        if suffix == ".json":
            if not _is_session(data, session_id):
                return False
        elif not isinstance(data, dict):
            del files[suffix]
    return True


def restore(directory: Path, file: IO[bytes]) -> dict[str, int]:
    """Put the sessions of a zip back; {"added", "already", "unreadable"}, counted in sessions."""
    counts = {"added": 0, "already": 0, "unreadable": 0}
    try:
        with zipfile.ZipFile(file) as z:
            found: dict[str, dict[str, zipfile.ZipInfo]] = {}
            for info in z.infolist():
                if (parts := _split(info.filename)) is not None:
                    found.setdefault(parts[0], {})[parts[1]] = info
            sessions = {i: files for i, files in found.items() if ".json" in files}
            if not sessions:
                raise BackupError("There are no Oarlink sessions in this file.")
            directory.mkdir(parents=True, exist_ok=True)
            for session_id, files in sorted(sessions.items()):
                if session_path(directory, session_id).exists():
                    counts["already"] += 1
                elif not _checked(z, session_id, files):
                    counts["unreadable"] += 1
                else:
                    # The session itself last: until it is there, the others belong to nothing
                    for suffix in sorted(files, key=lambda s: s == ".json"):
                        most = MAX_JSON if suffix.endswith(".json") else MAX_RAW
                        _put(z, files[suffix], directory / f"{session_id}{suffix}", most)
                    counts["added"] += 1
            sync_dir(directory)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as exc:
        raise BackupError(NOT_A_ZIP) from exc
    return counts

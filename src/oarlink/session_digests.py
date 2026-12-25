# SPDX-License-Identifier: GPL-3.0-only
"""What the list of sessions and Progress show of each saved session, kept beside the sessions.

Working that out means reading the whole session file, about 0.04 s each on a Pi 3B. Until 25 Dec 2026
that was done again for every session after each restart, one reason why only the newest 1000 were
kept. Now it is done once per session; deleting digests.sqlite loses nothing."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Collection
from contextlib import closing
from pathlib import Path
from typing import Any

from . import __version__

log = logging.getLogger(__name__)

FILE = "digests.sqlite"
LAYOUT = f"{__version__}/1"  # another version may work them out differently; bump the number in between
WRITE_EVERY = 25  # new ones go to the card in batches, so a restart half-way loses little
TABLE = "CREATE TABLE IF NOT EXISTS digests (id TEXT PRIMARY KEY, layout TEXT, stamp TEXT, body TEXT)"

Stamp = tuple[float, int, float]


class Digests:
    """A store that may fail: without it the digests are worked out again, never wrong."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / FILE
        self._lock = threading.Lock()
        self._known: dict[str, tuple[str, dict[str, Any]]] | None = None
        self._new: set[str] = set()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute(TABLE)
        except sqlite3.Error:
            db.close()
            raise
        return db

    def _load(self) -> dict[str, tuple[str, dict[str, Any]]]:
        if self._known is None:
            self._known = {}
            if self.path.exists():
                try:
                    with closing(self._connect()) as db:
                        rows = db.execute("SELECT id, stamp, body FROM digests WHERE layout = ?", (LAYOUT,))
                        self._known = {i: (stamp, json.loads(body)) for i, stamp, body in rows}
                except sqlite3.OperationalError as exc:  # busy, or a read-only card: nothing wrong with it
                    log.warning("The sessions' digests can't be read now: %s", exc)
                except (sqlite3.Error, ValueError) as exc:
                    log.warning("The sessions' digests are damaged (%s); making them again", exc)
                    try:
                        self.path.unlink(missing_ok=True)
                    except OSError as why:
                        log.warning("Could not remove them: %s", why)
        return self._known

    def get(self, session_id: str, stamp: Stamp) -> dict[str, Any] | None:
        with self._lock:
            found = self._load().get(session_id)
        return found[1] if found is not None and found[0] == json.dumps(stamp) else None

    def put(self, session_id: str, stamp: Stamp, digest: dict[str, Any]) -> None:
        with self._lock:
            self._load()[session_id] = (json.dumps(stamp), digest)
            self._new.add(session_id)
            if len(self._new) >= WRITE_EVERY:
                self._write()

    def keep_only(self, ids: Collection[str]) -> None:
        """Forget the sessions that are gone, and write what is new."""
        with self._lock:
            known = self._load()
            for gone in set(known) - set(ids):
                del known[gone]
                self._new.add(gone)
            self._write()

    def _write(self) -> None:
        if not self._new or self._known is None:
            return
        try:
            with closing(self._connect()) as db, db:
                for session_id in self._new:
                    if session_id in self._known:
                        stamp, digest = self._known[session_id]
                        db.execute(
                            "INSERT OR REPLACE INTO digests VALUES (?, ?, ?, ?)",
                            (session_id, LAYOUT, stamp, json.dumps(digest)),
                        )
                    else:
                        db.execute("DELETE FROM digests WHERE id = ?", (session_id,))
        except sqlite3.Error as exc:  # a full or read-only card: they stay in memory
            log.warning("The sessions' digests can't be written: %s", exc)
        self._new.clear()

# SPDX-License-Identifier: GPL-3.0-only
"""An SQLite index beside the saved sessions, for searching them and for stroke-level questions.

Open point 13 (21 Dec 2026): the session files (<id>.json) stay the record; this index only makes
them quick to search, a session's strokes quick to read, and is rebuilt from them whenever it is
missing, out of date or of an older layout. Deleting index.sqlite loses nothing.

Two questions from Jaap van Ekris (openrowingmonitor discussion #272, 21 Dec 2026) are answered here:
the force at one fixed place in the drive, followed over a session, and four curves per session, one
per quarter, instead of one average that hides how the stroke changes as you tire.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from . import recording
from .coach import drive_end
from .session_views import SessionViews, strokes

log = logging.getLogger(__name__)

FILE = "index.sqlite"
LAYOUT = 1  # bump when the tables change: the index is then built again from the session files
MAX_POINTS = 400  # a series longer than this is averaged into this many points

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, mtime REAL, size INTEGER, started_at REAL, complete INTEGER, drill INTEGER,
    source TEXT, rowing_s REAL, distance_m REAL, strokes INTEGER, avg_power_w REAL,
    steady_power_w REAL, avg_spm REAL, avg_heart_rate REAL, max_heart_rate REAL, intervals INTEGER,
    has_curves INTEGER
);
CREATE INDEX sessions_started ON sessions (started_at);
CREATE TABLE strokes (
    session_id TEXT, n INTEGER, t REAL, distance_m REAL, spm REAL, power_w REAL, pace_s REAL,
    heart_rate REAL, length_cm REAL, drive_s REAL, recovery_s REAL, force TEXT,
    PRIMARY KEY (session_id, n)
);
"""


class SessionIndex:
    """The index of the sessions in `directory`; every query first brings it up to date."""

    def __init__(self, directory: Path, views: SessionViews | None = None) -> None:
        self.directory = directory
        self.path = directory / FILE
        self.views = views or SessionViews(directory)
        self._lock = threading.Lock()  # one sync at a time; reads share the file

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def _layout_ok(self, db: sqlite3.Connection) -> bool:
        try:
            row = db.execute("SELECT value FROM meta WHERE key = 'layout'").fetchone()
        except sqlite3.DatabaseError:
            return False
        return row is not None and row[0] == str(LAYOUT)

    def _reset(self) -> None:
        for p in (self.path, self.path.with_name(FILE + "-journal")):
            p.unlink(missing_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO meta VALUES ('layout', ?)", (str(LAYOUT),))

    def sync(self) -> int:
        """Bring the index up to date with the session files; returns how many were (re)indexed."""
        with self._lock:
            try:
                with self._db() as db:
                    ok = self._layout_ok(db)
            except sqlite3.DatabaseError:
                ok = False
            if not ok:
                log.info("Building the session index in %s", self.path)
                self._reset()
            ids = recording.list_ids(self.directory)
            changed = 0
            with self._db() as db:
                known = {
                    r["id"]: (r["mtime"], r["size"])
                    for r in db.execute("SELECT id, mtime, size FROM sessions")
                }
                for gone in set(known) - set(ids):
                    db.execute("DELETE FROM sessions WHERE id = ?", (gone,))
                    db.execute("DELETE FROM strokes WHERE session_id = ?", (gone,))
                for session_id in ids:
                    try:
                        st = recording.session_path(self.directory, session_id).stat()
                    except (OSError, ValueError):
                        continue
                    if known.get(session_id) == (st.st_mtime, st.st_size):
                        continue
                    if self._index_one(db, session_id, st.st_mtime, st.st_size):
                        changed += 1
            return changed

    def _index_one(self, db: sqlite3.Connection, session_id: str, mtime: float, size: int) -> bool:
        record = self.views.record(session_id)
        view = self.views.session(session_id)
        if record is None or view is None:
            return False
        totals = record.get("totals") or {}
        rows = strokes(record)
        db.execute("DELETE FROM strokes WHERE session_id = ?", (session_id,))
        db.execute(
            "INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                session_id, mtime, size, record.get("started_at"), int(bool(record.get("complete"))),
                int(bool(record.get("drill"))), record.get("source"), view.get("rowing_s"),
                view.get("distance_m", totals.get("distance_m")), totals.get("strokes"),
                view.get("avg_power_w", totals.get("avg_power_w")), view.get("steady_power_w"),
                totals.get("avg_spm"), totals.get("avg_heart_rate"), totals.get("max_heart_rate"),
                len(view.get("intervals") or []), int(any(r.get("force_n") for r in rows)),
            ),
        )  # fmt: skip
        db.executemany(
            "INSERT INTO strokes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    session_id,
                    n,
                    r.get("t"),
                    r.get("distance_m"),
                    r.get("spm") or None,
                    r.get("power_w") or None,
                    r.get("pace_s"),
                    r.get("heart_rate"),
                    r.get("length_cm"),
                    r.get("drive_s"),
                    r.get("recovery_s"),
                    json.dumps(r["force_n"]) if r.get("force_n") else None,
                )
                for n, r in enumerate(rows)
            ],
        )
        return True

    # ------------------------------------------------------------------ questions

    def search(
        self,
        since: str | None = None,
        until: str | None = None,
        min_distance_m: float | None = None,
        min_minutes: float | None = None,
        with_intervals: bool | None = None,
        include_drills: bool = True,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Saved sessions, newest first. Dates as YYYY-MM-DD, local time; `until` is included."""
        self.sync()
        where: list[str] = ["1"]
        args: list[float] = []
        if since:
            where.append("started_at >= ?")
            args.append(_day_start(since))
        if until:
            where.append("started_at < ?")
            args.append(_day_start(until) + 86400)
        if min_distance_m is not None:
            where.append("distance_m >= ?")
            args.append(float(min_distance_m))
        if min_minutes is not None:
            where.append("rowing_s >= ?")
            args.append(float(min_minutes) * 60)
        if with_intervals is not None:
            where.append("intervals > 0" if with_intervals else "intervals = 0")
        if not include_drills:
            where.append("drill = 0")
        limit = max(1, min(int(limit), 200))
        with self._db() as db:
            rows = db.execute(
                f"SELECT * FROM sessions WHERE {' AND '.join(where)} ORDER BY started_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [_session_row(r) for r in rows]

    def _stroke_rows(self, session_id: str) -> list[sqlite3.Row]:
        if not recording.ID_PATTERN.fullmatch(session_id):
            raise ValueError(f"not a session id: {session_id!r}")
        self.sync()
        with self._db() as db:
            if db.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
                raise LookupError(f"no saved session {session_id}")
            return db.execute(
                "SELECT * FROM strokes WHERE session_id = ? ORDER BY n", (session_id,)
            ).fetchall()

    def force_at(self, session_id: str, position_pct: float) -> dict[str, Any]:
        """The force at one place in the drive (0 = the catch, 100 = the finish), stroke by stroke,
        with its mean per quarter of the session."""
        if not 0 <= position_pct <= 100:
            raise ValueError("position_pct must be 0-100")
        series = []
        for r in self._stroke_rows(session_id):
            if not r["force"]:
                continue
            force = json.loads(r["force"])
            curve = force[: drive_end(force) + 1]
            if len(curve) < 2:
                continue
            series.append({"t": r["t"], "power_w": r["power_w"], "spm": r["spm"],
                           "force_n": round(_at(curve, position_pct / 100), 1)})  # fmt: skip
        if not series:
            return {"session_id": session_id, "position_pct": position_pct, "strokes": 0,
                    "note": "this session has no force curves (the rower sends none)"}  # fmt: skip
        quarters = [_mean([s["force_n"] for s in q]) for q in _quarters(series)]
        return {
            "session_id": session_id,
            "position_pct": position_pct,
            "strokes": len(series),
            "unit": "newton",
            "quarters_mean_n": [round(q, 1) if q is not None else None for q in quarters],
            "series": _thin(series),
        }

    def curves_by_quarter(self, session_id: str, points: int = 24) -> dict[str, Any]:
        """Four mean force curves, one per quarter of the session's strokes, each `points` long from
        the catch to the finish, in newton (not scaled to a peak, so a stronger quarter shows)."""
        curves = []
        for r in self._stroke_rows(session_id):
            if r["force"]:
                force = json.loads(r["force"])
                curve = force[: drive_end(force) + 1]
                if len(curve) >= 2:
                    curves.append(
                        {"t": r["t"], "curve": [_at(curve, k / (points - 1)) for k in range(points)]}
                    )
        if not curves:
            return {"session_id": session_id, "quarters": [],
                    "note": "this session has no force curves (the rower sends none)"}  # fmt: skip
        out = []
        for q in _quarters(curves):
            if not q:
                continue
            mean = [round(sum(c["curve"][k] for c in q) / len(q), 1) for k in range(points)]
            top = max(mean)
            out.append(
                {
                    "from_s": q[0]["t"],
                    "to_s": q[-1]["t"],
                    "strokes": len(q),
                    "curve_n": mean,
                    "peak_n": top,
                    "peak_at_pct": round(100 * mean.index(top) / (points - 1)),
                }
            )
        return {"session_id": session_id, "points": points, "unit": "newton", "quarters": out}


def _session_row(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"],
        "started": datetime.fromtimestamp(r["started_at"]).isoformat(timespec="minutes")
        if r["started_at"]
        else None,
        "complete": bool(r["complete"]),
        "drill": bool(r["drill"]),
        "rower": r["source"],
        "minutes": round((r["rowing_s"] or 0) / 60, 1),
        "distance_m": round(r["distance_m"] or 0),
        "strokes": r["strokes"],
        "avg_power_w": r["avg_power_w"],
        "steady_power_w": r["steady_power_w"],
        "avg_spm": r["avg_spm"],
        "avg_heart_rate": r["avg_heart_rate"],
        "max_heart_rate": r["max_heart_rate"],
        "intervals": r["intervals"],
        "force_curves": bool(r["has_curves"]),
    }


def _day_start(day: str) -> float:
    try:
        return datetime.strptime(day, "%Y-%m-%d").timestamp()
    except ValueError:
        raise ValueError(f"a date as YYYY-MM-DD, not {day!r}") from None


def _at(curve: list[float], x: float) -> float:
    """The curve at x (0-1 of its length), between its samples."""
    pos = x * (len(curve) - 1)
    i = min(int(pos), len(curve) - 2)
    f = pos - i
    return float(curve[i] * (1 - f) + curve[i + 1] * f)


def _quarters(items: list[Any]) -> list[list[Any]]:
    n = len(items)
    return [items[k * n // 4 : (k + 1) * n // 4] for k in range(4)]


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _thin(series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """At most MAX_POINTS points: neighbouring strokes averaged together."""
    if len(series) <= MAX_POINTS:
        return series
    out = []
    for k in range(MAX_POINTS):
        part = series[k * len(series) // MAX_POINTS : (k + 1) * len(series) // MAX_POINTS]
        point = {}
        for key in ("t", "power_w", "spm", "force_n"):
            values = [p[key] for p in part if p[key] is not None]
            point[key] = round(sum(values) / len(values), 1) if values else None
        out.append(point)
    return out

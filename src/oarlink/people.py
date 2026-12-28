# SPDX-License-Identifier: GPL-3.0-only
"""More than one person on the same rower (28 Dec 2026).

One person: nothing of this shows. With two or more, the live page asks who rows, with a tile for each
and one for a guest. Everyone has their own sessions, progress, coach's numbers, Claude goal and links to
intervals.icu and Strava, so the coach compares a stroke with your own strokes only, and a session goes
to your own account. The idea of athletes and a guest is PiRowFlo's (src/adapters/athletes.py, GPL-3.0),
which picks them by their heart rate strap; here you tap your tile, as many homes have one strap.

How it is kept, so that the rest of Oarlink needs to know little of it:
- the settings hold the numbers of who rows now (PERSONAL) and who that is ([people] current), saved in
  one step. The numbers of the others wait in people.json beside the sessions folder;
- the first person's sessions stay where they always were; another's are in people/<id>/sessions, and
  their links in people/<id> beside the settings.

Who was chosen counts for the next session. A session begun without choosing is of who rowed last, and
can still be given to someone else while it is rowed: its files move when it is saved.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import deleted, recording
from .settings import Settings, from_dict

log = logging.getLogger(__name__)

FILE = "people.json"
FIRST, GUEST = "1", "guest"
MOST = 11  # tiles that still fit a phone, the guest's not counted
NAME_MAX = 20
CHOICE_S = 30 * 60.0  # chosen but not rowed: asked again after this
KEEP_S = deleted.KEEP_DAYS * deleted.DAY_S
LATE_S = 5.0  # raw readings are written up to a second or two after a session ended
PERSONAL = (
    ("coach", "ftp_w"),
    ("coach", "w_prime_j"),
    ("coach", "max_hr"),
    ("coach", "weight_kg"),
    ("coach", "hr_zones"),
    ("coach", "sensitivity"),
    ("coach", "technique_level"),
    ("claude", "enabled"),
    ("claude", "goal"),
    ("claude", "sessions_per_week"),
    ("uploads", "intervals"),
    ("uploads", "intervals_mode"),
    ("uploads", "strava"),
)


class PeopleError(Exception):
    """In words for the page."""


def _fresh() -> dict[str, Any]:
    """Nothing known, nothing sent: for someone new, and always for a guest."""
    s = asdict(Settings())
    out = {f"{a}.{b}": s[a][b] for a, b in PERSONAL}
    return {**out, "uploads.intervals": False, "uploads.strava": False, "claude.enabled": False}


class People:
    def __init__(
        self,
        base: Path,  # the first person's sessions folder
        secrets: Path,  # the folder of the settings and keys
        current: str = FIRST,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.base = base
        self.secrets_base = secrets
        self.clock = clock
        self.wall = wall
        self._path = base.parent / FILE
        self._lock = threading.Lock()
        self._people = self._read()
        self.current = current if self.known(current) else FIRST
        self._chosen_at: float | None = None

    # ------------------------------------------------------------------ the list

    def _read(self) -> list[dict[str, Any]]:
        try:
            found = json.loads(self._path.read_text(encoding="utf-8"))["people"]
            people = [p for p in found if str(p["id"]).isdecimal() and isinstance(p["name"], str)]
            people = [{**p, "id": str(p["id"])} for p in people]
        except (OSError, ValueError, KeyError, TypeError):
            people = []
        if not any(p["id"] == FIRST for p in people):
            people.insert(0, {"id": FIRST, "name": ""})
        return people

    def _write(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        recording.write_json(self._path, {"people": self._people})

    def _get(self, person: str) -> dict[str, Any] | None:
        return next((p for p in self._people if p["id"] == person and "removed" not in p), None)

    def known(self, person: str) -> bool:
        return self._get(person) is not None or (person == GUEST and self.several())

    def several(self) -> bool:
        return sum("removed" not in p for p in self._people) > 1

    def name(self, person: str) -> str:
        found = self._get(person)
        return found["name"] if found else ""

    def ids(self) -> list[str]:
        here = [p["id"] for p in self._people if "removed" not in p]
        return [*here, GUEST] if len(here) > 1 else here

    def listed(self) -> list[dict[str, Any]]:
        """For the pages; the guest without a name, which they give in their own language."""
        return [
            {"id": i, "name": self.name(i), **({"guest": True} if i == GUEST else {})} for i in self.ids()
        ]

    def _good(self, name: str, person: str = "") -> str:
        name = " ".join(name.split())
        if not name or len(name) > NAME_MAX or not name.isprintable():
            raise PeopleError(f"A name of 1 to {NAME_MAX} characters, please.")
        if any(
            p["name"].casefold() == name.casefold() and p["id"] != person and "removed" not in p
            for p in self._people
        ):
            raise PeopleError("Somebody has that name already.")
        return name

    def rename(self, person: str, name: str) -> None:
        with self._lock:
            found = self._get(person)
            if found is None:
                raise PeopleError("That person isn't there any more.")
            found["name"] = self._good(name, person)
            self._write()

    def add(self, name: str, own: str = "") -> str:
        """A new person; `own` names the first one, who had no name while alone. Someone removed less
        than KEEP_S ago comes back under the same name, sessions and all."""
        with self._lock:
            first = self._get(FIRST)
            assert first is not None
            if sum("removed" not in p for p in self._people) >= MOST:
                raise PeopleError(f"There is room for {MOST} people.")
            mine = first["name"] or self._good(own, FIRST)
            if mine.casefold() == " ".join(name.split()).casefold():
                raise PeopleError("Somebody has that name already.")
            name = self._good(name)
            first["name"] = mine
            back = next(
                (p for p in self._people if "removed" in p and p["name"].casefold() == name.casefold()), None
            )
            if back is not None:
                del back["removed"]
                person: str = back["id"]
            else:
                person = str(max(int(p["id"]) for p in self._people) + 1)
                self._people.append({"id": person, "name": name, "kept": _fresh()})
            self._write()
        log.info("Person %s added", person)
        return person

    def remove(self, person: str) -> None:
        """Out of the list; the sessions and links go for good after KEEP_S."""
        with self._lock:
            found = self._get(person)
            if found is None or person == FIRST:
                raise PeopleError("The first person can't be removed, only renamed.")
            # Also with a guest rowing and nobody else left: without tiles there is no way back from the guest
            alone = sum("removed" not in p for p in self._people) == 2
            if person == self.current or (alone and self.current != FIRST):
                raise PeopleError("Choose someone else as who rows first.")
            found["removed"] = self.wall()
            self._write()
        log.info("Person %s removed", person)

    def tidy(self) -> None:
        """Erase who was removed long ago, and everyone's sessions deleted long ago."""
        with self._lock:
            gone = [p for p in self._people if self.wall() - p.get("removed", self.wall()) > KEEP_S]
            for p in gone:
                for folder in (self.folder(p["id"]).parent, self.secrets(p["id"])):
                    shutil.rmtree(folder, ignore_errors=True)
                self._people.remove(p)
            if gone:
                self._write()
                log.info("%d person(s) removed long ago are gone for good", len(gone))
        for person in self.ids():
            deleted.tidy(self.folder(person), self.wall())

    # ------------------------------------------------------------------ where things are

    def folder(self, person: str | None = None) -> Path:
        person = person or self.current
        return self.base if person == FIRST else self.base.parent / "people" / person / "sessions"

    def secrets(self, person: str | None = None) -> Path:
        """The folder of that person's links to intervals.icu and Strava."""
        person = person or self.current
        return self.secrets_base if person == FIRST else self.secrets_base / "people" / person

    # ------------------------------------------------------------------ whose numbers

    def settings_of(self, person: str, now: Settings) -> Settings:
        """The settings with that person's numbers in them, and that person as who rows."""
        data = asdict(now)
        if person != now.people.current:
            found = self._get(person)
            kept = {**_fresh(), **((found or {}).get("kept") or {})}
            for section, key in PERSONAL:
                data[section][key] = kept[f"{section}.{key}"]
        data["people"]["current"] = person
        try:
            return from_dict(data)
        except ValueError:  # people.json changed by hand: better without the numbers than not at all
            log.exception("The numbers of person %s don't fit; left out", person)
            for section, key in PERSONAL:
                data[section][key] = _fresh()[f"{section}.{key}"]
            return from_dict(data)

    def at_start(self, now: Settings) -> Settings:
        """The settings name someone who isn't there (the list was lost, or put back from a copy): the
        first person rows, with their own numbers where those were put away, else with the settings'."""
        if self.known(now.people.current):
            return now
        log.warning(
            "The settings name person %s, who is not there: the first person rows", now.people.current
        )
        if (self._get(FIRST) or {}).get("kept"):
            return self.settings_of(FIRST, now)
        data = asdict(now)
        data["people"]["current"] = FIRST
        return from_dict(data)

    def switch(self, person: str, now: Settings) -> Settings:
        """The settings for when this person rows; those of now are put away first."""
        with self._lock:
            if not self.known(person):
                raise PeopleError("That person isn't there any more.")
            before = self._get(now.people.current)
            if before is not None and person != now.people.current:
                values = asdict(now)
                before["kept"] = {f"{a}.{b}": values[a][b] for a, b in PERSONAL}
                self._write()
        for folder, mode in ((self.folder(person), 0o755), (self.secrets(person), 0o700)):
            folder.mkdir(parents=True, exist_ok=True, mode=mode)
        return self.settings_of(person, now)

    # ------------------------------------------------------------------ who rows next

    def chosen(self) -> None:
        self._chosen_at = self.clock()

    def session_over(self) -> None:
        self._chosen_at = None

    def ask(self, session_running: bool) -> bool:
        """Whether the live page asks who rows."""
        if session_running or not self.several():
            return False
        return self._chosen_at is None or self.clock() - self._chosen_at > CHOICE_S


def move_session(source: Path, target: Path, session_id: str) -> None:
    """A session's files to another person's folder; what is there already gets the rest added."""
    target.mkdir(parents=True, exist_ok=True)
    for suffix in (*recording.RAW_SUFFIXES, ".uploads.json", ".claude.json", ".json"):
        path, to = source / f"{session_id}{suffix}", target / f"{session_id}{suffix}"
        if not path.exists():
            continue
        if to.exists() and suffix.endswith(".csv"):
            lines = path.read_text(encoding="ascii", errors="replace").splitlines(keepends=True)
            with to.open("a", encoding="ascii") as f:
                f.writelines(lines[1:])  # without its heading
            path.unlink()
        else:
            path.replace(to)


class Shelf:
    """What works on one person's saved sessions: the uploads and Claude's reports. Everyone's keep
    running, also when someone else rows: an upload may have to wait for the internet."""

    def __init__(
        self, folder: Path, uploader: Any, reporter: Any, destinations: Callable[[Settings], list[Any]]
    ):
        self.folder = folder
        self.uploader = uploader
        self.reporter = reporter  # live_settings.ReporterSlot
        self.destinations = destinations

    def use(self, s: Settings) -> None:
        self.reporter.use(s)
        self.uploader.use(self.destinations(s))


class Shelves:
    """A Shelf for each person, made when first needed."""

    def __init__(self, people: People, make: Callable[[str], Shelf]) -> None:
        self.people = people
        self._make = make
        self._made: dict[str, Shelf] = {}
        self._running: dict[str, list[asyncio.Task[Any]]] = {}
        self._late: set[asyncio.Task[None]] = set()

    def of(self, person: str) -> Shelf:
        if person not in self._made:
            self._made[person] = self._make(person)
        return self._made[person]

    @property
    def now(self) -> Shelf:
        return self.of(self.people.current)

    async def run(self) -> None:
        try:
            while True:
                for person in self.people.ids():
                    if person not in self._running:
                        shelf = self.of(person)
                        self._running[person] = [
                            asyncio.create_task(shelf.uploader.run()),
                            asyncio.create_task(shelf.reporter.run()),
                        ]
                await asyncio.sleep(2.0)
        finally:
            tasks = [t for ts in self._running.values() for t in ts]
            self._running.clear()
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    def saved(self, session_id: str, folder: Path) -> Shelf:
        """The recorder's session is on the card, in `folder`: to who rowed it, and the shelf it is on."""
        shelf = self.now
        self.people.session_over()
        if folder == shelf.folder:
            return shelf
        try:
            move_session(folder, shelf.folder, session_id)
        except OSError:
            log.exception("Session %s could not be moved to who rowed it", session_id)
            return next((s for s in self._made.values() if s.folder == folder), shelf)
        log.info("Session %s moved to person %s", session_id, self.people.current)

        async def the_rest() -> None:
            await asyncio.sleep(LATE_S)
            with contextlib.suppress(OSError):
                await asyncio.to_thread(move_session, folder, shelf.folder, session_id)

        with contextlib.suppress(RuntimeError):  # no loop: tools and tests
            task = asyncio.get_running_loop().create_task(the_rest())
            self._late.add(task)
            task.add_done_callback(self._late.discard)
        return shelf

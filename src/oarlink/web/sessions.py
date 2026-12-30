# SPDX-License-Identifier: GPL-3.0-only
"""The saved sessions: reading them, what is done with the one being rowed, deleting and putting back, and
all of them as a zip."""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import IO, Any, cast

from aiohttp import web

from .. import fitness
from ..people import GUEST
from .base import Base
from .files import Outgoing
from .security import (
    RESTORE,
    SECURITY_HEADERS,
)

log = logging.getLogger(__name__)

READ_AHEAD_EVERY_S = 30.0  # how often is looked for new sessions; a look costs next to nothing


class Sessions(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        get("/sessions.json", self._sessions_list)
        get("/session/{id}.json", self._session)
        get("/strokes/{id}.json", self._strokes)
        get("/curves/{id}.json", self._curves)
        get("/progress.json", self._progress)
        get("/peloton/classes.json", self._peloton_file("classes.json"))
        get("/peloton/sync.json", self._peloton_file("sync.json"))
        post("/api/session", self._session_action)
        post("/api/session/delete", self._delete_session)
        get("/api/sessions/deleted", self._deleted_sessions)
        post("/api/session/put-back", self._put_back)
        post("/api/session/erase", self._erase)
        post("/api/session/report", self._report_again)
        get("/api/sessions/contents", self._backup_contents)
        get("/api/sessions/backup", self._backup)
        post(RESTORE, self._restore)
        post("/api/uploads/again", self._upload_again)
        post("/api/workout/ready", self._workout_ready)

    async def read_ahead(self, resting: Callable[[], bool], every_s: float = READ_AHEAD_EVERY_S) -> None:
        """Work out what the list and Progress show of each session before somebody asks, while nobody rows
        (`resting`): half a second each on a Pi 3, and after every update for all of them (28 Dec 2026: with
        a hundred sessions the page then took a minute)."""
        seen: dict[Path, float] = {}
        while True:
            await asyncio.sleep(every_s)
            if self.sessions is None or not resting():
                continue
            people = self.people
            for folder in [people.folder(i) for i in people.ids()] if people else [self.sessions.directory]:
                try:
                    changed = folder.stat().st_mtime
                except OSError:  # nothing rowed yet
                    continue
                if seen.get(folder) == changed:
                    continue
                views, whole = self._views_of(folder), True
                for session_id in await asyncio.to_thread(views.unread):
                    if not resting():
                        whole = False
                        break
                    await asyncio.to_thread(views.read, session_id)
                    await asyncio.sleep(0)
                await asyncio.to_thread(views.keep)
                if whole:
                    seen[folder] = changed

    async def _sessions_list(self, _request: web.Request) -> web.Response:
        if self.sessions is None:
            return self._json([])
        return await self._packed(_request, await asyncio.to_thread(self.sessions.list_sessions))

    async def _session(self, request: web.Request) -> web.Response:
        found = None
        session_id = request.match_info["id"]
        if self.sessions is not None:
            found = await asyncio.to_thread(self.sessions.session, session_id)
        if found is None:
            return self._json({"error": "not found"}, 404)
        if (
            self.claude is not None
            and not found.get("claude")
            and await asyncio.to_thread(self.claude.due, session_id)
        ):
            # No report yet: say so, and why the last try failed; try again now
            found = {**found, "claude_pending": True, "claude_problem": self.claude.failures.get(session_id)}
            self._write_report(session_id, asked=True, language=self._language_of(request))
        elif self.claude is not None and found.get("claude"):
            right = self.claude.right_language(found["claude"], self._language_of(request))
            found = {**found, "claude_other_language": not right}
        return await self._packed(request, found)

    def _write_report(self, session_id: str, **how: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(self.claude.ensure(session_id, **how))
        self._claude_tasks.add(task)
        task.add_done_callback(self._claude_tasks.discard)
        return task

    async def _report_again(self, request: web.Request) -> web.Response:
        """Claude's report of a session once more, in the language of the page that asks."""
        from .. import recording

        session_id = str((await self._body(request)).get("session", ""))
        if self.claude is None or not recording.ID_PATTERN.fullmatch(session_id):
            return self._json({"error": "Claude's report is off (Settings, Coach)."}, 409)
        if not await asyncio.to_thread(self.claude.due, session_id):
            return self._json({"error": "This session isn't there any more."}, 404)
        # Shielded: a page that is closed meanwhile finds the report when it comes back
        task = self._write_report(session_id, language=self._language_of(request), again=True)
        if await asyncio.shield(task):
            return self._json({"ok": True})
        why = self.claude.failures.get(session_id, "Claude did not answer")
        return self._json({"error": why}, 502)

    async def _strokes(self, request: web.Request) -> web.Response:
        found = None
        if self.sessions is not None:
            found = await asyncio.to_thread(self.sessions.strokes, request.match_info["id"])
        if found is None:
            return self._json({"error": "not found"}, 404)
        return await self._packed(request, found)

    async def _curves(self, request: web.Request) -> web.Response:
        """How the force curve changed over a session (curves.py); null when there is too little of it."""
        if self.sessions is None:
            return self._json({"error": "not found"}, 404)
        from .. import curves

        views, session_id = self.sessions, request.match_info["id"]

        def work() -> tuple[bool, dict[str, Any] | None]:
            view = views.session(session_id)
            if view is None:
                return False, None
            if view.get("drill"):
                return True, None  # drills change the stroke on purpose
            data = curves.for_page(views.strokes(session_id) or [], view.get("intervals") or [])
            if data is not None and view.get("force_relative"):
                data["force_relative"] = True
            return True, data

        found, data = await asyncio.to_thread(work)
        return self._json(data) if found else self._json({"error": "not found"}, 404)

    async def _progress(self, request: web.Request) -> web.Response:
        weeks_text = request.query.get("weeks", "")
        weeks = int(weeks_text) if weeks_text.isdigit() and 0 < int(weeks_text) <= 520 else None
        if self.sessions is None:
            return self._json({"weeks": weeks, "sessions": [], "by_week": [], "findings": []})
        views, numbers = self.sessions, self._coach_numbers()

        def work() -> dict[str, Any]:
            # The proposals go by the last weeks, whatever period is chosen
            data = views.progress(weeks)
            recent = data if weeks is None or weeks >= 13 else views.progress(13)
            return {**data, "proposals": fitness.proposals_now(recent["sessions"], numbers)}

        return await self._packed(request, await asyncio.to_thread(work))

    def _coach_numbers(self) -> dict[str, Any] | None:
        """FTP and maximum heart rate in use; None for a guest, whose numbers nobody keeps."""
        if self.settings.people.current == GUEST:
            return None
        found = (self.status().get("outputs") or {}).get("coach")
        return found if isinstance(found, dict) else None

    def _peloton_file(self, name: str) -> Callable[[web.Request], Awaitable[web.Response]]:
        """The Classes view's index and its update state (peloton.plans writes them); 404 while off."""

        async def handler(_request: web.Request) -> web.Response:
            if self.peloton_index is None:
                raise web.HTTPNotFound()
            try:
                body = await asyncio.to_thread(self.peloton_index.with_name(name).read_bytes)
            except OSError:
                raise web.HTTPNotFound() from None
            return web.Response(
                body=body, content_type="application/json", headers={"Cache-Control": "no-store"}
            )

        return handler

    async def _session_action(self, request: web.Request) -> web.Response:
        """The coach page's Drills, Discard and Done (session_control.py)."""
        if self.session_control is None:
            return self._json({"error": "sessions are not saved (Settings)"}, 400)
        body = await self._body(request)
        action = body.get("action")
        from ..session_control import ACTIONS

        if action not in ACTIONS:
            return self._json({"error": f"action must be one of {', '.join(ACTIONS)}"}, 400)
        # On the event loop, as the recorder's own updates (a few small file operations).
        result = self.session_control.act(action, bool(body.get("on", True)))
        if self.people is not None and action != "drill":
            self.people.session_over()
        return self._json({"ok": True, **result})

    async def _delete_session(self, request: web.Request) -> web.Response:
        """Delete on a saved session's page: its files go to the discarded folder (23 Dec 2026)."""
        from .. import recording

        asked = (await self._body(request)).get("session")
        directory = self.sessions.directory if self.sessions is not None else None
        # The name from the folder itself, so nothing from the request ends up in a path
        saved = recording.list_ids(directory) if directory is not None else []
        session_id = next((i for i in saved if i == asked), None)
        if directory is None or session_id is None:
            return self._json({"error": "This session isn't there any more."}, 404)
        if self.session_control is not None and self.session_control.status()["session"] == session_id:
            return self._json({"error": "This session is still being rowed: use Discard on Live."}, 409)
        # On the event loop, as Discard: a few renames
        failed = recording.move_aside(directory, session_id)
        for name, exc in failed:
            log.warning("Could not move %s to the discarded folder: %s", name, exc)
        if recording.session_path(directory, session_id).exists():
            why = failed[0][1].strerror if failed else "it is still there"
            return self._json({"error": f"The Pi could not move it ({why})."}, 500)
        log.info("Session %s deleted (web page): moved to %s", session_id, directory / recording.DISCARDED)
        return self._json({"ok": True})

    async def _deleted_sessions(self, _request: web.Request) -> web.Response:
        """What was discarded or deleted and can still be put back (deleted.py)."""
        from .. import deleted

        if self.sessions is None:
            return self._json([])
        return self._json(await asyncio.to_thread(deleted.listed, self.sessions.directory))

    async def _with_deleted(self, request: web.Request, work: Callable[[Path, str], bool]) -> web.Response:
        session_id = str((await self._body(request)).get("session", ""))
        if self.sessions is None:
            return self._json({"error": "This session isn't there any more."}, 404)
        try:
            done = await asyncio.to_thread(work, self.sessions.directory, session_id)
        except (OSError, ValueError) as exc:
            return self._json({"error": f"The Pi could not do it ({exc})."}, 500)
        if not done:
            return self._json({"error": "This session isn't there any more."}, 404)
        return self._json({"ok": True})

    async def _put_back(self, request: web.Request) -> web.Response:
        from .. import deleted

        return await self._with_deleted(request, deleted.put_back)

    async def _erase(self, request: web.Request) -> web.Response:
        from .. import deleted

        return await self._with_deleted(request, deleted.erase)

    async def _backup_contents(self, _request: web.Request) -> web.Response:
        """What a download of all sessions holds (session_backup.py)."""
        from .. import session_backup

        if self.sessions is None:
            return self._json({"sessions": 0, "bytes": 0, "raw_bytes": 0})
        return self._json(await asyncio.to_thread(session_backup.contents, self.sessions.directory))

    async def _backup(self, request: web.Request) -> web.StreamResponse:
        """All sessions as one zip, made while it is sent: nothing is written to the card."""
        from .. import session_backup

        if self.sessions is None:
            return self._json({"error": "not found"}, 404)
        name = f"oarlink-sessions-{datetime.now():%Y-%m-%d}.zip"
        response = web.StreamResponse(
            headers={
                **SECURITY_HEADERS,
                "Content-Type": "application/zip",
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
            }
        )
        await response.prepare(request)
        out = Outgoing(response, asyncio.get_running_loop())
        file = cast(IO[bytes], out)
        raw = request.query.get("raw") == "1"
        try:
            await asyncio.to_thread(session_backup.write_zip, self.sessions.directory, file, raw)
            await asyncio.to_thread(out.finish)
            await response.write_eof()
        except ConnectionError as exc:
            log.info("The download of the sessions was stopped (%s)", exc)
            if request.transport is not None:
                request.transport.abort()  # or half a zip would end as if it were whole
        return response

    async def _restore(self, request: web.Request) -> web.Response:
        """Put the sessions of such a zip back. The zip waits on the card, not in memory (/tmp is memory)."""
        from .. import session_backup

        if self.sessions is None:
            return self._json({"error": "Sessions are not saved on this Pi: turn that on first."}, 409)
        if self._session_running():
            return self._json(
                {"error": "A session is being rowed. Put the others back when it is done."}, 409
            )
        directory = self.sessions.directory
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=directory) as f:
                async for chunk in request.content.iter_chunked(1 << 20):
                    if shutil.disk_usage(directory).free < session_backup.KEEP_FREE:
                        return self._json({"error": "There is not enough room on the Pi's SD card."}, 507)
                    await asyncio.to_thread(f.write, chunk)
                counts = await asyncio.to_thread(session_backup.restore, directory, f)
        except session_backup.BackupError as exc:
            return self._json({"error": str(exc)}, 400)
        except OSError as exc:
            from ..recording import why_not_saved

            return self._json({"error": f"The Pi could not save them ({why_not_saved(exc)})."}, 500)
        log.info("Sessions put back (web page): %s", counts)
        return self._json({"ok": True, **counts})

    async def _upload_again(self, request: web.Request) -> web.Response:
        """Send again on a session's page: to where it was turned down (uploads.Uploader.again)."""
        from .. import recording

        session_id = str((await self._body(request)).get("session", ""))
        if not recording.ID_PATTERN.fullmatch(session_id):
            return self._json({"error": "no such session"}, 404)
        try:
            names = self.send_again(session_id) if self.send_again is not None else []
        except OSError as exc:
            return self._json({"error": f"could not note it on the Pi ({exc.strerror or exc})"}, 500)
        if not names:
            return self._json(
                {"error": "It is switched off or not linked: see Settings, Sessions and services."}, 409
            )
        return self._json({"ok": True, "to": names})

    async def _workout_ready(self, request: web.Request) -> web.Response:
        """Put the next workout from a session's Claude report in the workouts folder (open point 12):
        it starts with the next stroke, as any workout file put there (workout.py)."""
        body = await self._body(request)
        session_id = str(body.get("session", ""))
        folder = self.settings.coach.workouts
        directory = self.sessions.directory if self.sessions is not None else None
        if not folder or directory is None:
            return self._json({"error": "no workouts folder (Settings, Coach)"}, 400)
        from .. import recording
        from ..claude_report import read_report
        from ..workout_file import workout_file

        if not recording.ID_PATTERN.fullmatch(session_id):
            return self._json({"error": "no such session"}, 404)
        report = read_report(directory, session_id) or {}
        plan = report.get("next_workout")
        if not plan or not plan.get("steps"):
            return self._json({"error": "this report has no workout to put ready"}, 404)
        try:
            record = recording.read(directory, session_id)
            bands = (record.get("coach") or record).get("power_bands") or []
            data = workout_file(str(plan.get("name") or "Next session"), plan["steps"], bands)
            path = Path(folder) / f"next-{session_id}.fit"
            await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(path.write_bytes, data)
        except (OSError, ValueError) as exc:
            return self._json({"error": f"could not put it ready ({exc})"}, 500)
        return self._json({"ok": True, "name": plan.get("name"), "file": path.name})

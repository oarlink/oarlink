# SPDX-License-Identifier: GPL-3.0-only
"""The pages themselves: their files, in the language of the device that asks."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from importlib import resources

from aiohttp import web

from .base import Base
from .files import Kept

log = logging.getLogger(__name__)


# The coach page's script, in the order coach.html loads it
COACH_JS = (
    "coach.js",
    "coach-sessions.js",
    "coach-list.js",
    "coach-people.js",
    "coach-progress.js",
    "coach-pictures.js",
    "coach-screen.js",
    "coach-controls.js",
    "coach-classes.js",
    "coach-start.js",
)


# The coach page as an installable app (it needs https or Chrome's flag for that; see coach.js).
# Full screen from its icon, without the status bar; where there is no such thing (an iPad, a
# computer) the browser takes "standalone" by itself.
MANIFEST = {
    "name": "Oarlink",
    "short_name": "Oarlink",
    "display": "fullscreen",
    "background_color": "#000000",
    "theme_color": "#000000",
    "start_url": "/",
    "scope": "/",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    ],
}


class Pages(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get = app.router.add_get
        get("/", self._file("coach.html", "text/html"))
        get("/login", self._file("login.html", "text/html"))
        get("/login.js", self._file("login.js", "text/javascript"))
        get("/to-login.js", self._file("to-login.js", "text/javascript"))
        for part in COACH_JS:
            get(f"/{part}", self._file(part, "text/javascript"))
        get("/coach.css", self._file("coach.css", "text/css"))
        get("/nav.css", self._file("nav.css", "text/css"))
        get("/draw.js", self._file("draw.js", "text/javascript"))
        get("/nav.js", self._file("nav.js", "text/javascript"))
        get("/theme.js", self._file("theme.js", "text/javascript"))
        get("/lang.js", self._language_file())
        get("/sw.js", self._file("sw.js", "text/javascript"))
        get("/icon-192.png", self._file("icon-192.png", "image/png"))
        # the tab's icon: a plainer logo that still reads at 16 to 32 px
        get("/favicon.svg", self._file("favicon.svg", "image/svg+xml"))
        get("/logo.svg", self._file("logo.svg", "image/svg+xml"))
        get("/logo-mark.svg", self._file("logo-mark.svg", "image/svg+xml"))
        get("/favicon-32.png", self._file("favicon-32.png", "image/png"))
        get("/favicon.ico", self._file("favicon-32.png", "image/png"))
        get("/icon-512.png", self._file("icon-512.png", "image/png"))
        get("/manifest.webmanifest", self._manifest)
        get("/settings", self._file("settings.html", "text/html"))
        get("/devices", self._file("devices.html", "text/html"))
        get("/devices.js", self._file("devices.js", "text/javascript"))
        get("/settings.js", self._file("settings.js", "text/javascript"))
        get("/settings-nav.js", self._file("settings-nav.js", "text/javascript"))
        get("/pinpad.js", self._file("pinpad.js", "text/javascript"))
        get("/settings-rules.js", self._file("settings-rules.js", "text/javascript"))
        get("/settings-save.js", self._file("settings-save.js", "text/javascript"))
        get("/settings-fields.js", self._file("settings-fields.js", "text/javascript"))
        get("/settings-people.js", self._file("settings-people.js", "text/javascript"))
        get("/settings-access.js", self._file("settings-access.js", "text/javascript"))
        get("/settings.css", self._file("settings.css", "text/css"))
        get("/setup", self._file("setup.html", "text/html"))
        get("/setup.js", self._file("setup.js", "text/javascript"))
        get("/handle", self._file("handle.html", "text/html"))
        get("/handle.js", self._file("handle.js", "text/javascript"))

    def _file(self, name: str, content_type: str) -> Callable[[web.Request], Awaitable[web.Response]]:
        page = Kept(resources.files(__package__).joinpath(name).read_bytes(), content_type)

        async def handler(request: web.Request) -> web.Response:
            return page.answer(request)

        return handler

    def _language_file(self) -> Callable[[web.Request], Awaitable[web.Response]]:
        """lang.js with the catalog of the device's language in front (web/lang/nl.json; none: English)."""
        web_files = resources.files(__package__)
        engine = web_files.joinpath("lang.js").read_text(encoding="utf-8")
        catalogs = {
            p.name.removesuffix(".json"): json.loads(p.read_text(encoding="utf-8"))
            for p in web_files.joinpath("lang").iterdir()
            if p.name.endswith(".json")
        }
        names = json.dumps({code: c["name"] for code, c in sorted(catalogs.items())}, ensure_ascii=False)
        bodies = {}
        for code, catalog in [("en", None), *catalogs.items()]:
            words = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
            script = f"window.oarlinkLanguages={names};window.oarlinkCatalog={words};\n{engine}"
            bodies[code] = Kept(script.encode(), "text/javascript")

        self._languages = frozenset(bodies)

        async def handler(request: web.Request) -> web.Response:
            code = self._language_of(request)
            if self._authorised(request):  # what is written without a page follows it (translate.py)
                self.language_seen(code)
            return bodies[code].answer(request)

        return handler

    async def _manifest(self, _request: web.Request) -> web.Response:
        return web.Response(text=json.dumps(MANIFEST), content_type="application/manifest+json")

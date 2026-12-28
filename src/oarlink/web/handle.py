# SPDX-License-Identifier: GPL-3.0-only
"""The phone on the handle (oarlink/handle.py): its page over https, and what it sends."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from pathlib import Path

from aiohttp import web

from .base import Base

log = logging.getLogger(__name__)


class Handle(Base):
    def _routes(self, app: web.Application) -> None:
        super()._routes(app)
        get, post = app.router.add_get, app.router.add_post
        get("/api/handle", self._handle_status)
        post("/api/handle/samples", self._handle_samples)

    async def _start_https(self, host: str, port: int, tls_dir: Path) -> None:
        """The same pages over https, for the handle page: browsers give the motion sensors only
        to https pages. The certificate is Oarlink's own (the phone asks to accept it once)."""
        import ssl

        from ..handle import certificate, own_ip

        assert self._runner is not None
        ip = await asyncio.to_thread(own_ip)
        made = await asyncio.to_thread(certificate, tls_dir, ip)
        if made is None:
            return
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(str(made[0]), str(made[1]))
        try:
            await web.TCPSite(self._runner, host, port, ssl_context=context).start()
        except OSError as exc:
            log.warning("No https for the handle page on port %d: %s", port, exc)
            return
        self._https = context, port, tls_dir
        self.https_url = f"https://{ip}:{port}/handle" if ip else None
        log.info("Handle page: %s", self.https_url)

    async def _follow_address(self) -> None:
        """The Wi-Fi may come up after Oarlink, and the router may give the Pi another address."""
        from ..handle import certificate, own_ip

        if self._https is None:
            return
        context, port, tls_dir = self._https
        ip = own_ip()  # asks the Pi itself: nothing is sent
        url = f"https://{ip}:{port}/handle"
        if ip is None or url == self.https_url:
            return
        self.https_url = url
        log.info("Handle page: %s", url)
        made = await asyncio.to_thread(certificate, tls_dir, ip)
        if made is not None:
            context.load_cert_chain(str(made[0]), str(made[1]))

    async def _handle_status(self, _request: web.Request) -> web.Response:
        """The phone on the handle: whether it sends, and the page's address with its QR code."""
        if self.handle is None:
            return self._json({"enabled": False})
        await self._follow_address()
        out = {"enabled": True, "url": self.https_url, "qr": None, **self.handle.status()}
        if self.https_url:
            with contextlib.suppress(ImportError):
                import segno

                out["qr"] = segno.make(self.https_url, error="m").svg_data_uri(scale=6, border=2)
        return self._json(out)

    async def _handle_samples(self, request: web.Request) -> web.Response:
        """A batch of the handle's samples from the phone's page."""
        if self.handle is None:
            return self._json({"error": "the handle sensor is off"}, 404)
        data = await self._body(request)
        now, samples = data.get("now"), data.get("s")
        if not isinstance(now, (int, float)) or not math.isfinite(now) or not isinstance(samples, list):
            return self._json({"error": "now and s, please"}, 400)
        taken = self.handle.add_browser(float(now), samples)
        strokes = self.handle.timed
        answer = {"taken": taken, "strokes": strokes}
        if data.get("drawn") != strokes:  # a stroke the phone's screen doesn't show yet
            answer["drawing"] = self.handle.drawing()
        return self._json(answer)

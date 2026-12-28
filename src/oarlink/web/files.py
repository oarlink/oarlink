# SPDX-License-Identifier: GPL-3.0-only
"""Sending files: the pages' own, and one that is made while it is sent."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
from typing import Any

from aiohttp import web

from ..waiting import within


class Kept:
    """One of the pages' own files: sent packed, and kept by the browser, which asks each time whether it is
    still the same (28 Dec 2026: every page fetched 458 kB anew over the Pi's Wi-Fi)."""

    def __init__(self, body: bytes, content_type: str) -> None:
        self.body = body
        self.packed = b"" if content_type == "image/png" else gzip.compress(body, mtime=0)
        self.content_type = content_type
        self.charset = None if content_type.startswith("image/") else "utf-8"
        self.tag = hashlib.sha256(body).hexdigest()[:20]

    def answer(self, request: web.Request) -> web.Response:
        # The same words for each device, so nothing in it is anybody's; "no-cache" asks before each use
        headers = {"Cache-Control": "no-cache", "ETag": f'"{self.tag}"', "Vary": "Accept-Encoding, Cookie"}
        if any(t.value in (self.tag, "*") for t in request.if_none_match or ()):
            return web.Response(status=304, headers=headers)
        body = self.body
        if self.packed and "gzip" in request.headers.get("Accept-Encoding", ""):
            body = self.packed
            headers["Content-Encoding"] = "gzip"
        return web.Response(body=body, content_type=self.content_type, charset=self.charset, headers=headers)


class Outgoing(io.RawIOBase):
    """A file that a thread writes and the browser gets: each piece waits until the last one is gone. A
    browser that takes nothing for PATIENCE_S is gone too (a tablet out of reach): don't wait on."""

    PIECE = 1 << 16
    PATIENCE_S = 120.0

    def __init__(self, response: web.StreamResponse, loop: asyncio.AbstractEventLoop) -> None:
        self._response, self._loop = response, loop
        self._waiting = bytearray()
        self._stopped = False

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        self._waiting += data
        if len(self._waiting) >= self.PIECE:
            self.finish()
        return len(data)

    def finish(self) -> None:
        piece, self._waiting = bytes(self._waiting), bytearray()
        if self._stopped:  # the zip still wants to write its end
            raise ConnectionError("the download was stopped")
        try:
            asyncio.run_coroutine_threadsafe(self._send(piece), self._loop).result()
        except ConnectionError:
            self._stopped = True
            raise

    async def _send(self, piece: bytes) -> None:
        try:
            await within(self._response.write(piece), self.PATIENCE_S)
        except TimeoutError:
            raise ConnectionError(f"nothing was taken for {self.PATIENCE_S:.0f} s") from None

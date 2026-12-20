# SPDX-License-Identifier: GPL-3.0-only
"""Output adapters: each offers the session state to apps, watches or platforms.

`update()` never blocks: an output keeps the latest Metrics and sends at its own pace,
so a slow or hanging app cannot hold up the source or the other outputs.
"""

from __future__ import annotations

from typing import Protocol

from ..metrics import Metrics


class Output(Protocol):
    name: str

    async def start(self) -> None: ...

    def update(self, metrics: Metrics) -> None: ...

    async def stop(self) -> None: ...

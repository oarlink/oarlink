# SPDX-License-Identifier: GPL-3.0-only
"""How often a PIN can be tried, per device and by all of them together (code review, 28 Dec 2026).

Five wrong PINs from one address lock that address for a minute. That alone doesn't stop someone who
takes another address for every five tries: a Pi 3 checks some five PINs a second, so all PINs of six
digits would be through in little over two days. So after ALL_MAX wrong ones within an hour, from
whatever addresses, one try is taken every SLOW_S. Devices that are logged in don't notice.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable

MAX_FAILURES = 5
LOCKOUT_S = 60.0
ALL_MAX = 20
ALL_WITHIN_S = 3600.0
SLOW_S = 30.0
SAID_FOR_S = 24 * 3600.0  # the alert stays this long: it is seen the next time someone rows
MOST_ADDRESSES = 1000  # kept at a time


class PinGuard:
    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self._failures: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}
        self._wrong: deque[float] = deque()
        self._last_try = -math.inf
        self._alert: tuple[float, int, str] | None = None  # when, how many, the last address

    def _recent(self) -> int:
        while self._wrong and self.clock() - self._wrong[0] > ALL_WITHIN_S:
            self._wrong.popleft()
        return len(self._wrong)

    def wait_s(self, who: str) -> int:
        """Whole seconds before this address may try again; 0: now."""
        now = self.clock()
        wait = self._locked_until.get(who, 0.0) - now
        if self._recent() >= ALL_MAX:
            wait = max(wait, self._last_try + SLOW_S - now)
        return math.ceil(max(0.0, wait))

    def begin(self, who: str) -> int:
        """A try, counted as wrong before it is checked: checking takes a while, and of 80 PINs sent at
        once 20 were judged before the count reached five (code review, 23 Dec 2026). Returns how many
        tries are left after it."""
        now = self.clock()
        if len(self._failures) + len(self._locked_until) > MOST_ADDRESSES:
            self._failures.clear()
            self._locked_until = {k: v for k, v in self._locked_until.items() if v > now}
        tries = self._failures.get(who, 0) + 1
        self._failures[who] = tries
        self._last_try = now
        self._wrong.append(now)
        if tries >= MAX_FAILURES:
            self._failures.pop(who)
            self._locked_until[who] = now + LOCKOUT_S
        return MAX_FAILURES - tries

    def wrong(self, who: str) -> None:
        """It was wrong indeed: worth an alert once there are many."""
        if (count := self._recent()) >= ALL_MAX:
            self._alert = self.clock(), count, who

    def right(self, who: str) -> None:
        self._failures.pop(who, None)
        self._locked_until.pop(who, None)
        if self._wrong:
            self._wrong.pop()

    def problems(self) -> list[str]:
        if self._alert is None or self.clock() - self._alert[0] > SAID_FOR_S:
            return []
        _, count, who = self._alert
        return [
            f"{count} wrong PINs were tried within an hour, the last from {who}. Oarlink then takes one try "
            "every half minute. If this wasn't you, someone on your network is guessing."
        ]

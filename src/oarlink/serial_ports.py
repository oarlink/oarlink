# SPDX-License-Identifier: GPL-3.0-only
"""Who has which USB-to-serial adapter, within Oarlink.

A lidar on the seat (seat.py) and a First Degree Fitness monitor (sources/fdf_usb.py) can sit behind the
same kind of adapter, which says nothing about what is wired to it. Each looks for its own by listening,
in its own thread; a port one of them has open is not for the other.
"""

from __future__ import annotations

import os
import threading

_lock = threading.Lock()
_claimed: dict[str, str] = {}  # the device (links followed) -> who has it


def claim(port: str, owner: str) -> bool:
    """Take the port, unless somebody else has it. The owner may claim it again."""
    with _lock:
        return _claimed.setdefault(os.path.realpath(port), owner) == owner


def release(port: str, owner: str) -> None:
    with _lock:
        if _claimed.get(os.path.realpath(port)) == owner:
            del _claimed[os.path.realpath(port)]

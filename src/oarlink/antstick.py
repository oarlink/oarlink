# SPDX-License-Identifier: GPL-3.0-only
"""The ANT+ USB stick: opened once, shared by the FE-C rower, the heart rate monitor and
the heart rate strap receiver. openant (Tigge/openant, MIT) runs its node loop in a thread.

From the phase-0 spike (10 Dec 2026): the first open after the stick had been idle timed
out once, so opening is retried.

Stopping closes and unassigns each channel here rather than through openant's
Node.remove_channel, which unassigns right after the answer to Close (too soon: the stick
refuses until EVENT_CHANNEL_CLOSED) and, for a channel closed already, gets
CHANNEL_IN_WRONG_STATE to the Close, logs an ERROR and skips the unassign and the removal from
its list (seen at every restart on 13 Dec 2026; AntStick._remove says what the stick does).

A stick that is pulled out or reset on the USB bus: openant's loop catches the USBError, logs a
warning and tries again at once, for ever (15 Dec 2026: thousands of lines a second, three
minutes of CPU, and the journal dropping Oarlink's own lines). A filter on openant's logger
sees the first "No such device", stops the node, keeps the rest out of the log and calls
on_lost; Oarlink restarts once the stick is back.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

ENODEV = 19  # usb.core.USBError: No such device (it may have been disconnected)
OPENANT_LOGGER = "openant.base.ant"
ANT_VENDOR = 0x0FCF  # Dynastream: the ANTUSB-m and ANTUSB2 sticks
FLOOD_N = 100  # USB errors in a row from openant within FLOOD_S: the stick is gone, whatever the error
FLOOD_S = 2.0


def stick_present() -> bool:
    """Is an ANT+ stick on the USB bus?"""
    try:
        import usb.core  # type: ignore[import-untyped]

        return usb.core.find(idVendor=ANT_VENDOR) is not None
    except Exception:  # no pyusb or no backend: say yes, the restart will tell
        return True


class _LostFilter(logging.Filter):
    """On openant's logger: sees the stick go, and keeps openant's endless retries out of the log."""

    def __init__(self, stick: AntStick, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__()
        self.stick = stick
        self.clock = clock
        self._errors: list[float] = []

    def filter(self, record: logging.LogRecord) -> bool:
        if self.stick.lost:
            return False
        args = record.args if isinstance(record.args, tuple) else ()
        if not (len(args) == 2 and isinstance(args[1], tuple) and args[1]):
            return True  # not openant's USB error warning
        now = self.clock()
        self._errors = [t for t in self._errors if now - t < FLOOD_S] + [now]
        if args[1][0] == ENODEV or len(self._errors) >= FLOOD_N:
            self.stick.gone()
            return False
        return len(self._errors) <= 3  # the first few say what happened; the rest is the same again


OPEN_ATTEMPTS = 3
OPEN_RETRY_S = 1.0
CLOSE_WAIT_S = 1.0  # EVENT_CHANNEL_CLOSED came 0.24 s after Close on the stick


class AntStick:
    def __init__(
        self, node_factory: Callable[[], Any] | None = None, on_lost: Callable[[], None] | None = None
    ) -> None:
        self._node_factory = node_factory
        self.on_lost = on_lost  # from a thread of its own, once, when the stick is gone
        self.lost = False
        self._filter = _LostFilter(self)
        self.node: Any = None
        self.devices: list[Any] = []
        self._thread: threading.Thread | None = None
        self._stopping = False
        self.error: BaseException | None = None

    def open(self) -> None:
        """Open the stick and set the ANT+ network key; raises when there is no stick."""
        from openant.devices import ANTPLUS_NETWORK_KEY

        factory = self._node_factory
        if factory is None:
            from openant.easy.node import Node

            factory = Node
        last: BaseException | None = None
        for attempt in range(1, OPEN_ATTEMPTS + 1):
            node = None
            try:
                node = factory()
                node.set_network_key(0x00, ANTPLUS_NETWORK_KEY)
                self.node = node
                log.info("ANT+ stick open")
                return
            except Exception as exc:  # timeouts on a stick that was idle; no stick at all
                last = exc
                log.warning("Opening the ANT+ stick failed (attempt %d/%d): %s", attempt, OPEN_ATTEMPTS, exc)
                if node is not None:
                    try:
                        node.stop()
                    except Exception:  # the node may be half open
                        log.debug("Stopping a half-open ANT+ node failed", exc_info=True)
                time.sleep(OPEN_RETRY_S)
        raise RuntimeError(f"no usable ANT+ stick: {last}")

    def add(self, device: Any) -> Any:
        """Register an openant device (its channel is already open on this node)."""
        self.devices.append(device)
        return device

    def start(self) -> None:
        """Run the node loop in a thread; callbacks of the devices run there."""
        logging.getLogger(OPENANT_LOGGER).addFilter(self._filter)
        self._thread = threading.Thread(target=self._run, name="ant", daemon=True)
        self._thread.start()

    def gone(self) -> None:
        """The stick left the USB bus (openant's thread): stop its loop, from another thread, since
        stopping waits for that loop to end."""
        if self.lost or self._stopping:
            return
        self.lost = True
        self.error = RuntimeError("the stick was removed or reset")
        log.error("The ANT+ stick is gone (removed or reset); ANT+ is off until it is back")

        def stop_node() -> None:
            try:
                if self.node is not None:
                    self.node.stop()
            except Exception:
                log.debug("Stopping the ANT+ node after losing the stick failed", exc_info=True)
            if self.on_lost is not None:
                self.on_lost()

        threading.Thread(target=stop_node, name="ant-lost", daemon=True).start()

    def _run(self) -> None:
        try:
            self.node.start()  # blocks until node.stop()
        except BaseException as exc:
            if self._stopping:  # openant can trip over a channel closed under it (IndexError)
                log.debug("The ANT+ thread ended while stopping (%s)", type(exc).__name__)
                return
            self.error = exc
            log.exception("The ANT+ thread stopped with an error")

    def _remove(self, channel: Any) -> None:
        """Close (if open) and unassign one channel, and drop it from openant's list.

        Tried on the stick on 13 Dec 2026 (spikes/ant_close_check.py): the answer to Close comes at
        once, but the channel is closed only at EVENT_CHANNEL_CLOSED, about 0.24 s later; an
        unassign before that gets CHANNEL_IN_WRONG_STATE. A channel that is closed already (never
        opened, closed earlier, or a receiver whose search timed out) refuses the Close with that
        same answer and can be unassigned at once."""
        if channel is None or self.node is None:
            return
        cid = getattr(channel, "id", "?")
        try:
            channel.close()
        except Exception:  # closed already
            log.debug("ANT+ channel %s was closed already", cid, exc_info=True)
        else:
            if not self._closed_event(channel):
                log.debug("ANT+ channel %s: no EVENT_CHANNEL_CLOSED within %.1f s", cid, CLOSE_WAIT_S)
        try:
            channel._unassign()
        except Exception:
            log.warning("Could not unassign ANT+ channel %s", cid, exc_info=True)
        channels = getattr(self.node, "channels", None)
        if isinstance(channels, list) and channel in channels:
            channels.remove(channel)

    def _closed_event(self, channel: Any) -> bool:
        """Wait for the stick's EVENT_CHANNEL_CLOSED for this channel (openant queues channel
        events on the node; its own wait_for_event doesn't look at the channel number)."""
        from openant.base.message import Message

        events, cond = getattr(self.node, "_events", None), getattr(self.node, "_event_cond", None)
        if events is None or cond is None:
            return False
        end = time.monotonic() + CLOSE_WAIT_S
        with cond:
            while True:
                for item in list(events):
                    cid, _event, data = item
                    if cid == channel.id and data and data[0] == Message.Code.EVENT_CHANNEL_CLOSED:
                        events.remove(item)
                        return True
                left = end - time.monotonic()
                if left <= 0:
                    return False
                cond.wait(min(left, 0.05))

    def stop(self) -> None:
        self._stopping = True
        logging.getLogger(OPENANT_LOGGER).removeFilter(self._filter)
        if self.lost:  # nothing to close on a stick that is gone
            self.devices.clear()
        for device in self.devices:
            self._remove(getattr(device, "channel", None))
        if self.node is not None:
            try:
                self.node.stop()
            except Exception:
                log.debug("Stopping the ANT+ node failed", exc_info=True)
        if self._thread is not None:
            self._thread.join(timeout=5)

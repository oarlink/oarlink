import logging
import threading

import pytest

from oarlink.antstick import AntStick


def test_stopping_waits_for_the_close_event_before_unassigning():
    """As the stick does (spikes/ant_close_check.py, 13 Dec 2026): Close is answered at once, the
    channel is closed only at EVENT_CHANNEL_CLOSED a moment later, and an unassign before that is
    refused with CHANNEL_IN_WRONG_STATE; a channel closed already refuses the Close instead."""
    import collections

    pytest.importorskip("openant")
    from openant.base.message import Message

    from oarlink.antstick import AntStick

    wrong_state = RuntimeError("Responded with error 21: CHANNEL_IN_WRONG_STATE")

    class Node:
        def __init__(self):
            self.channels, self.stopped = [], False
            self._events, self._event_cond = collections.deque(), threading.Condition()

        def stop(self):
            self.stopped = True

    class Channel:
        def __init__(self, node, cid, state):
            self.node, self.id, self.state, self.calls = node, cid, state, []
            node.channels.append(self)

        def close(self):
            self.calls.append("close")
            if self.state != "open":
                raise wrong_state
            self.state = "closing"

            def closed():
                self.state = "closed"
                with self.node._event_cond:
                    self.node._events.append((self.id, 1, [Message.Code.EVENT_CHANNEL_CLOSED]))
                    self.node._event_cond.notify_all()

            threading.Timer(0.05, closed).start()

        def _unassign(self):
            if self.state != "closed":
                raise wrong_state
            self.calls.append("unassign")
            self.state = "unassigned"

    node = Node()
    open_one, closed_one = Channel(node, 0, "open"), Channel(node, 2, "closed")
    stick = AntStick()
    stick.node = node
    stick.devices = [type("D", (), {"channel": c})() for c in (open_one, closed_one)]
    stick.stop()
    assert open_one.calls == ["close", "unassign"] and closed_one.calls == ["close", "unassign"]
    assert open_one.state == closed_one.state == "unassigned"
    assert node.channels == [] and node.stopped


class _Node:
    def __init__(self):
        self.stopped = threading.Event()

    def stop(self):
        self.stopped.set()


def _openant_usb_warning(errno, text):
    """What openant's loop logs for a USBError: '%s, %r' with (type(e), e.args)."""
    logging.getLogger("openant.base.ant").warning("%s, %r", "<class 'usb.core.USBError'>", (errno, text))


def test_a_removed_stick_stops_openant_and_is_reported_once(caplog):
    lost = threading.Event()
    stick = AntStick(on_lost=lost.set)
    stick.node = _Node()
    logging.getLogger("openant.base.ant").addFilter(stick._filter)
    try:
        for _ in range(50):  # openant retries at once, for ever
            _openant_usb_warning(19, "No such device (it may have been disconnected)")
        assert lost.wait(2) and stick.node.stopped.is_set()
        assert stick.lost and stick.error is not None
        assert caplog.text.count("No such device") == 0  # kept out of the log
        assert caplog.text.count("The ANT+ stick is gone") == 1
    finally:
        stick.stop()
    assert stick._filter not in logging.getLogger("openant.base.ant").filters


def test_a_flood_of_other_usb_errors_also_means_the_stick_is_gone(caplog):
    lost = threading.Event()
    stick = AntStick(on_lost=lost.set)
    stick.node = _Node()
    logging.getLogger("openant.base.ant").addFilter(stick._filter)
    try:
        for _ in range(150):
            _openant_usb_warning(32, "Pipe error")
        assert lost.wait(2)
        assert caplog.text.count("Pipe error") == 3  # the first few only
    finally:
        stick.stop()


def test_a_single_usb_error_is_only_logged(caplog):
    stick = AntStick(on_lost=lambda: None)
    stick.node = _Node()
    logging.getLogger("openant.base.ant").addFilter(stick._filter)
    try:
        _openant_usb_warning(32, "Pipe error")
        logging.getLogger("openant.base.ant").warning("Got unknown message, %r", "x")
        assert not stick.lost
        assert "Pipe error" in caplog.text and "unknown message" in caplog.text
    finally:
        stick.stop()


def test_the_runtime_restarts_once_the_stick_is_back(monkeypatch):
    import asyncio

    from oarlink import antstick
    from oarlink.__main__ import Runtime

    seen = [False, True]
    monkeypatch.setattr(antstick, "stick_present", lambda: seen.pop(0) if len(seen) > 1 else seen[0])
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep(asyncio.sleep))

    async def go():
        runtime = Runtime.__new__(Runtime)
        runtime.restart_requested = False
        runtime.task = None
        runtime._lost_tasks = set()
        restarts = []
        runtime.restart = lambda: (restarts.append(1), setattr(runtime, "restart_requested", True))
        loop = asyncio.get_running_loop()
        # from the stick's own thread, as AntStick.on_lost calls it; the second report is ignored
        await asyncio.to_thread(runtime.ant_lost, loop)
        await asyncio.to_thread(runtime.ant_lost, loop)
        await _until(lambda: restarts and not runtime._lost_tasks)
        return restarts

    assert asyncio.run(go()) == [1]


def test_a_stick_that_bounces_is_not_back_until_it_stays(monkeypatch):
    """16 Dec 2026: pulling the stick out, the bus saw it go and come back three times in a second;
    the restart then found it gone. Only a stick seen on several checks in a row counts."""
    import asyncio

    from oarlink import __main__ as main
    from oarlink import antstick
    from oarlink.__main__ import Runtime

    seen = [False, True, False, True, True, False] + [True] * main.ANT_BACK_CHECKS
    checks = []

    def present():
        checks.append(1)
        return seen.pop(0) if len(seen) > 1 else seen[0]

    monkeypatch.setattr(antstick, "stick_present", present)
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep(asyncio.sleep))

    async def go():
        runtime = Runtime.__new__(Runtime)
        runtime.restart_requested = False
        runtime._lost_tasks = set()
        restarts = []
        runtime.restart = lambda: (restarts.append(len(checks)), setattr(runtime, "restart_requested", True))
        runtime.ant_lost(asyncio.get_running_loop())
        await _until(lambda: restarts and not runtime._lost_tasks)
        return restarts

    assert asyncio.run(go()) == [6 + main.ANT_BACK_CHECKS]


async def _until(done, timeout_s=10.0):
    """Let the loop and the stick's threads run until done() or the timeout, by the clock: a fixed
    number of turns was sometimes too few on a busy CI runner (19 Dec 2026)."""
    import asyncio
    import time

    end = time.monotonic() + timeout_s
    while not done() and time.monotonic() < end:
        await asyncio.sleep(0)


def _fast_sleep(real):
    async def sleep(_s, *a, **k):
        await real(0)

    return sleep

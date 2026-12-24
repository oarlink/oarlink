"""A First Degree Fitness monitor on USB: its lines, the source against an imitated monitor, a recorded row.

data/fdf_neon_plus_2022-12-11.txt is a row of 30 minutes from fdf-console-recorder (MIT, see NOTICE.md).
"""

import asyncio
import contextlib
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from oarlink import seat, serial_ports
from oarlink.metrics import Counter, Live, SessionState
from oarlink.protocols import fdf
from oarlink.session import SessionManager
from oarlink.settings import from_dict
from oarlink.sources.fdf_usb import FdfSource, find_ports
from oarlink.sources.replay import ReplaySource, read_fdf

RECORDING = Path(__file__).parent / "data" / "fdf_neon_plus_2022-12-11.txt"
STROKE = b"A8001340038410210033165086504"


class FakeMonitor:
    """Silent until C, as splits' probe found it; `on` is its power switch, not the cable."""

    def __init__(self, answer=b"C1154\r\n", on=True):
        self.answer, self.on = answer, on
        self.out = bytearray()
        self.written = []
        self.closed = False
        self.lock = threading.Lock()

    def write(self, data):
        self.written.append(data)
        if data == b"C\n" and self.on:
            with self.lock:
                self.out += self.answer

    def read(self, size=1):
        with self.lock:
            data = bytes(self.out[:7])  # in pieces, as the real one
            del self.out[:7]
        if not data:
            time.sleep(0.002)
        return data

    def close(self):
        self.closed = True


def test_a_strokes_line():
    first, sample = fdf.FdfDecoder().feed(STROKE, 5.0)
    assert first.counters == {Counter.STROKES: 0}
    assert sample.counters == {Counter.DISTANCE_M: 384, Counter.STROKES: 1}
    assert sample.live == {Live.STROKE_RATE_SPM: 33, Live.PACE_S_PER_500M: 130, Live.POWER_W: 165}


def test_a_line_without_a_stroke_rate_is_no_stroke_and_its_averages_are_not_live():
    decoder = fdf.FdfDecoder()
    (sample,) = decoder.feed(b"A8030100601510233000109040004", 1.0)
    assert sample.counters == {Counter.DISTANCE_M: 6015} and sample.live == {} and decoder.strokes == 0


@pytest.mark.parametrize("line", [b"", b"C1154", b"L3", b"W", STROKE[:-1], STROKE + b"0", b"A8" + b"x" * 27])
def test_other_and_damaged_lines_are_left_out(line):
    assert fdf.FdfDecoder().feed(line, 1.0) == []


def test_what_shows_it_is_a_monitor():
    assert all(fdf.is_monitor(line) for line in (b"C1154", b"C2135", b"CFDF IPM", STROKE))
    assert not any(fdf.is_monitor(line) for line in (b"", b"C", b"C\xff\x80\x03\x59", b"hello modem"))


def test_lines_come_in_pieces():
    buffer = fdf.LineBuffer()
    assert buffer.feed(STROKE[:24]) == []
    assert buffer.feed(STROKE[24:] + b"\r\nC11") == [STROKE]
    assert buffer.feed(b"54\r\n\r\n") == [b"C1154"]
    buffer.feed(b"x" * 10_000)
    assert len(buffer._rest) == fdf.MAX_LINE


def test_a_reset_on_the_monitor_goes_on_counting():
    decoder, session = fdf.FdfDecoder(), SessionManager(fdf.CAPABILITIES)
    lines = [b"A8000050000810519011106066304", b"R", b"A8000050001010519011106066304"]
    for t, line in enumerate(lines):
        for sample in decoder.feed(line, float(t)):
            metrics = session.on_sample(sample)
    assert metrics.distance_m == 18 and metrics.strokes == 2


def test_a_recorded_row_through_the_session():
    got = []

    async def main():
        source = ReplaySource("fdf", RECORDING, speed=100_000, capture_time=True)
        assert source.capabilities is fdf.CAPABILITIES
        await source.run(got.append)

    asyncio.run(main())
    session = SessionManager(fdf.CAPABILITIES)
    end = [session.on_sample(sample) for sample in got][-1]
    strokes = sum(line[17:20] != b"000" for _, line in read_fdf(RECORDING))
    assert end.distance_m == 6015 and end.strokes == strokes == 1017
    assert end.elapsed_s == pytest.approx(30 * 60 + 10, abs=15)  # the monitor's own clock: 30:10
    assert end.avg_power_w == pytest.approx(114, abs=2)
    assert end.energy_kcal == pytest.approx(345, abs=6)  # the monitor's kcal per hour, over the row
    assert session.tick(got[-1].time + 11).state is SessionState.PAUSED


def test_only_ftdi_cables_are_asked():
    ports = [
        SimpleNamespace(device="/dev/ttyUSB1", vid=0x0403),
        SimpleNamespace(device="/dev/ttyUSB0", vid=0x1A86),  # a CH340
        SimpleNamespace(device="/dev/ttyACM0", vid=0x04D8),  # a WaterRower S4
    ]
    assert find_ports(ports) == ["/dev/ttyUSB1"]


def run_source(ports, until, **kw):
    """Run the source until `until(source, got)`; returns it and what it sent."""
    got = []
    opts = {"ask_s": 0.02, "answer_s": 0.1, "quiet_s": 5.0} | kw
    source = FdfSource(find=lambda: sorted(ports), opener=lambda p: ports[p], **opts)

    async def main():
        task = asyncio.create_task(source.run(got.append))
        for _ in range(300):
            await asyncio.sleep(0.01)
            if until(source, got):
                break
        else:
            pytest.fail("never happened")
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(main())
    return source, got


def test_the_source_asks_and_reads():
    monitor = FakeMonitor(answer=b"C1154\r\nW\r\n" + STROKE + b"\r\n")
    source, got = run_source({"/dev/ttyUSB7": monitor}, lambda s, got: s.connected and len(got) == 2)
    assert monitor.written == [b"C\n", b"K\n"] and monitor.closed and not source.connected
    assert got[-1].counters[Counter.DISTANCE_M] == 384
    assert serial_ports.claim("/dev/ttyUSB7", "someone")  # let go of
    serial_ports.release("/dev/ttyUSB7", "someone")


def test_a_monitor_that_is_off_is_asked_until_it_is_on():
    monitor, other = FakeMonitor(on=False), FakeMonitor(on=False)

    def until(source, got):
        monitor.on = len(monitor.written) >= 2
        return source.connected

    run_source({"/dev/ttyUSB6": other, "/dev/ttyUSB7": monitor}, until)
    assert len(other.written) >= 2


def test_a_quiet_monitor_is_asked_whether_it_is_still_there():
    monitor = FakeMonitor()
    seen = []

    def until(source, got):
        seen.append(source.connected)
        if monitor.written.count(b"C\n") >= 3:  # it answered twice: still connected
            monitor.on = False
        return not monitor.on and not source.connected

    run_source({"/dev/ttyUSB7": monitor}, until, quiet_s=0.05)
    assert True in seen


def test_the_lidar_and_the_monitor_leave_each_others_port_alone():
    opened = []
    sensor = seat.SeatSensor("auto", opener=lambda p: opened.append(p), ports=lambda: ["/dev/ttyUSB7"])
    sensor._stop.wait = lambda t: sensor._stop.set()  # one round
    assert serial_ports.claim("/dev/ttyUSB7", "rower")
    try:
        sensor._run()
        assert opened == [] and sensor._ignored == set()  # looked at again once the rower lets go
    finally:
        serial_ports.release("/dev/ttyUSB7", "rower")

    lidar, monitor = FakeMonitor(), FakeMonitor()
    assert serial_ports.claim("/dev/ttyUSB6", seat.OWNER)
    try:
        run_source({"/dev/ttyUSB6": lidar, "/dev/ttyUSB7": monitor}, lambda s, got: s.connected)
        assert lidar.written == []
    finally:
        serial_ports.release("/dev/ttyUSB6", seat.OWNER)


def test_an_unplugged_cable_is_looked_for_again():
    class Unplugged(FakeMonitor):
        def read(self, size=1):
            raise OSError("gone")

    ports = {"/dev/ttyUSB7": Unplugged()}

    def until(source, got):
        if ports["/dev/ttyUSB7"].closed:
            ports["/dev/ttyUSB7"] = FakeMonitor()
        return source.connected

    run_source(ports, until)


def test_the_setting():
    assert from_dict({"source": {"kind": "fdf"}}).source.kind == "fdf"

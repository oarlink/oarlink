"""The S4 source against a fake S4 on a fake serial port."""

import asyncio
import contextlib
import threading
from types import SimpleNamespace

from oarlink.metrics import Counter, Sample, StrokeEvent
from oarlink.sources.s4_usb import S4Source, find_port


class FakeS4:
    """Answers like an S4: _WR_ to USB, memory reads from a table, and stroke messages."""

    def __init__(self, memory, unsolicited=()):
        self.memory = memory  # address -> ACH digits
        self.out = [b"PING\r\n", *unsolicited]
        self.written = []
        self.lock = threading.Lock()
        self.closed = False

    def write(self, data):
        with self.lock:
            self.written.append(data)
            cmd = data.decode().strip()
            if cmd == "USB":
                self.out.append(b"_WR_\r\n")
            elif cmd == "IV?":
                self.out.append(b"IV40200\r\n")
            elif cmd[:3] in ("IRS", "IRD", "IRT"):
                addr = int(cmd[3:], 16)
                kind = {"IRS": "IDS", "IRD": "IDD", "IRT": "IDT"}[cmd[:3]]
                if addr in self.memory:
                    self.out.append(f"{kind}{cmd[3:]}{self.memory[addr]}\r\n".encode())

    def readline(self):
        with self.lock:
            return self.out.pop(0) if self.out else b""

    def close(self):
        self.closed = True


def test_find_port_by_usb_identity_only():
    ports = [
        SimpleNamespace(device="/dev/ttyUSB0", vid=0x0FCF, product="ANT USB-m Stick", description=""),
        SimpleNamespace(device="/dev/ttyACM0", vid=0x04D8, product="CDC RS-232: WR-S4.2", description=""),
    ]
    assert find_port(ports) == "/dev/ttyACM0"
    assert find_port(ports[:1]) is None
    assert (
        find_port([SimpleNamespace(device="/dev/ttyACM1", vid=0x2341, product="Arduino", description="")])
        is None
    )


def test_find_port_by_the_s4_usb_id_when_it_shows_no_product_text():
    # Some S4s show no "WR" text (PiRowFlo 13bd994); 04D8:000A is the S4's id
    blank = SimpleNamespace(device="/dev/ttyACM2", vid=0x04D8, pid=0x000A, product=None, description="n/a")
    named = SimpleNamespace(device="/dev/ttyACM3", vid=0x04D8, pid=0x000A, product="WR-S4.2", description="")
    assert find_port([blank]) == "/dev/ttyACM2"
    assert find_port([blank, named]) == "/dev/ttyACM3"  # the product text wins
    assert find_port([blank], skip={"/dev/ttyACM2"}) is None  # it gave no "_WR_" answer before
    other = SimpleNamespace(device="/dev/ttyACM4", vid=0x04D8, pid=0x00DD, product=None, description="")
    assert find_port([other]) is None


def test_source_reads_an_s4():
    fake = FakeS4(
        {0x055: "012C", 0x140: "0019", 0x1A9: "18", 0x1E1: "05", 0x1E2: "02", 0x1E3: "00"},
        unsolicited=[b"SS\r\n", b"SE\r\n"],
    )
    got = []

    async def go():
        src = S4Source(find=lambda: "/dev/ttyACM0", opener=lambda _p: fake, search_interval_s=0.05)
        task = asyncio.create_task(src.run(got.append))
        for _ in range(100):
            await asyncio.sleep(0.02)
            counters = {k for m in got if isinstance(m, Sample) for k in m.counters}
            if {Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S} <= counters:
                break
        connected = src.connected
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return src, connected

    src, connected = asyncio.run(go())
    assert connected and src.decoder.model is not None
    samples = [m for m in got if isinstance(m, Sample)]
    distance = next(m.counters[Counter.DISTANCE_M] for m in samples if Counter.DISTANCE_M in m.counters)
    elapsed = next(m.counters[Counter.ELAPSED_S] for m in samples if Counter.ELAPSED_S in m.counters)
    assert (distance, elapsed) == (300, 125)
    assert sum(isinstance(m, StrokeEvent) for m in got) == 2
    assert fake.written[0] == b"USB\r\n"
    assert fake.closed and fake.written[-1] == b"EXIT\r\n"


def test_an_s5_is_found_and_named():
    """WaterRower's protocol gives the S5 the product text "WR-S5.0" and model 5; the rest as the S4."""
    s5 = SimpleNamespace(device="/dev/ttyACM1", vid=None, product="CDC RS-232: WR-S5.0", description="")
    assert find_port([s5]) == "/dev/ttyACM1"

    class FakeS5(FakeS4):
        def write(self, data):
            before = len(self.out)
            super().write(data)
            self.out[before:] = [line.replace(b"IV4", b"IV5") for line in self.out[before:]]

    async def main():
        got = []
        source = S4Source(
            find=lambda: "/dev/ttyACM1", opener=lambda _p: FakeS5({0x055: "012C"}), search_interval_s=0.05
        )
        assert source.name == "WaterRower S4"
        task = asyncio.create_task(source.run(got.append))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if source.name == "WaterRower S5" and got:
                break
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return source, got

    source, got = asyncio.run(main())
    assert source.name == "WaterRower S5" and source.decoder.model.model == 5
    assert got


def test_no_wr_answer_means_not_an_s4():
    class Silent(FakeS4):
        def write(self, data):
            self.written.append(data)

    silent = Silent({})

    async def go():
        src = S4Source(find=lambda: "/dev/ttyACM0", opener=lambda _p: silent, search_interval_s=0.05)
        task = asyncio.create_task(src.run(lambda _m: None))
        await asyncio.sleep(2.5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return src

    src = asyncio.run(go())
    assert not src.connected and silent.closed
    assert all(w == b"USB\r\n" for w in silent.written)  # nothing else sent to a stranger


def test_capture_can_be_replayed(tmp_path):
    from oarlink.sources.replay import ReplaySource

    fake = FakeS4({0x055: "012C", 0x140: "0019", 0x1E1: "05", 0x1E2: "02", 0x1E3: "00"})
    capture = tmp_path / "s4_capture.log"

    async def record():
        src = S4Source(find=lambda: "/dev/ttyACM0", opener=lambda _p: fake, capture=capture)
        task = asyncio.create_task(src.run(lambda _m: None))
        await asyncio.sleep(1.0)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(record())
    assert "_WR_" in capture.read_text()
    got = []
    asyncio.run(ReplaySource("s4", capture, speed=1e6, capture_time=True).run(got.append))
    assert any(isinstance(m, Sample) and m.counters.get(Counter.DISTANCE_M) == 300 for m in got)

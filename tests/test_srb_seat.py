"""SmartRowBridge's own seat sensor tests (at commit 7053228), run against the port.

Left out: the one with its session recorder."""

import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from oarlink import seat


def frame(cm: int, strength: int = 3600, temp_c: float = 36.0) -> bytes:
    raw = int((temp_c + 256) * 8)
    f = bytes([0x59, 0x59, cm & 0xFF, cm >> 8, strength & 0xFF, strength >> 8, raw & 0xFF, raw >> 8])
    return f + bytes([sum(f) & 0xFF])


class FakePort:
    """A serial port sending the given bytes, then nothing (or failing, like an unplugged adapter)."""

    def __init__(self, data: bytes, then_fail: bool = False) -> None:
        self.data = data
        self.then_fail = then_fail
        self.closed = False

    @property
    def in_waiting(self) -> int:
        return len(self.data)

    def read(self, n: int) -> bytes:
        if not self.data:
            if self.then_fail:
                raise OSError("device disconnected")
            time.sleep(0.005)
            return b""
        out, self.data = self.data[:n], self.data[n:]
        return out

    def close(self) -> None:
        self.closed = True


class ParserTest(unittest.TestCase):
    def test_frames_split_anywhere_with_noise_and_bad_checksums(self):
        bad = bytearray(frame(10))
        bad[8] ^= 1
        stream = b"\x00\x59" + frame(57) + b"\x59\x59\x01" + frame(300, 50) + bytes(bad) + frame(120, 65535)
        p = seat.FrameParser()
        out = []
        for i in range(len(stream)):  # one byte at a time
            out += p.feed(stream[i : i + 1])
        self.assertEqual(out, [(57, 3600), (300, 50), (120, 65535)])
        self.assertGreaterEqual(p.bad_checksum, 1)
        self.assertTrue(seat.good(57, 3600))
        self.assertFalse(seat.good(300, 50))  # weak
        self.assertFalse(seat.good(120, 65535))  # saturated


class SensorTest(unittest.TestCase):
    def wait_for(self, check, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.01)
        return False

    def test_finds_the_lidar_and_leaves_other_ports_alone(self):
        ports = {
            "/dev/serial/by-id/usb-0000_modem": FakePort(b"hello modem\r\n" * 20),
            "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0": FakePort(
                b"".join(frame(cm) for cm in range(34, 120))
            ),
        }
        s = seat.SeatSensor("auto", opener=lambda p: ports[p], ports=lambda: sorted(ports))
        with mock.patch.object(seat, "PROBE_S", 0.2):
            s.start()
            self.assertTrue(self.wait_for(lambda: s.latest() is not None and s.latest()[2] == 119))
            s.stop()
        self.assertIn("1a86", s.port or "")
        self.assertIn("/dev/serial/by-id/usb-0000_modem", s._ignored)
        self.assertTrue(ports["/dev/serial/by-id/usb-0000_modem"].closed)
        readings = s.since(0)
        cms = [r[2] for r in readings]
        self.assertEqual(cms, sorted(cms))  # in order
        self.assertEqual(cms[-1], 119)
        self.assertEqual([r[0] for r in readings], list(range(readings[0][0], s.seq + 1)))

    def test_unplugged_then_looked_for_again(self):
        opened = []

        def opener(port):
            opened.append(port)
            return FakePort(b"".join(frame(50) for _ in range(10)), then_fail=True)

        s = seat.SeatSensor("/dev/ttyUSB0", opener=opener)
        with mock.patch.object(seat, "PROBE_S", 0.2):
            s._stop.wait = lambda t: s._stop.is_set()  # no pauses between attempts
            s.start()
            self.assertTrue(self.wait_for(lambda: len(opened) >= 2))
            s.stop()

    def test_a_connection_that_stalls_is_opened_again(self):
        """26 Dec 2026, a lidar on a 5 m active cable: silent every few seconds, without an error."""
        opened = []

        def opener(port):
            opened.append(FakePort(b"".join(frame(cm) for cm in range(34, 44))))
            return opened[-1]

        s = seat.SeatSensor("auto", opener=opener, ports=lambda: ["/dev/ttyUSB0"])
        s.start()
        self.assertTrue(self.wait_for(lambda: len(opened) >= 4))
        s.stop()
        self.assertTrue(s.stalls >= 3 and s.connected)
        self.assertTrue(all(p.closed for p in opened[:-2]))
        self.assertEqual([r[2] for r in s.since(0)][-20:], [*range(34, 44)] * 2)

    def test_a_lidar_that_falls_silent_is_looked_for_again(self):
        opened = []

        def opener(port):
            opened.append(port)
            return FakePort(b"".join(frame(50) for _ in range(10)) if len(opened) in (1, 30) else b"")

        s = seat.SeatSensor("auto", opener=opener, ports=lambda: ["/dev/ttyUSB0"])
        with (
            mock.patch.object(seat, "PROBE_S", 0.02),
            mock.patch.object(seat, "GONE_S", 0.2),
            mock.patch.object(seat, "RETRY_S", 0.01),
        ):
            s._stop.wait = lambda t: s._stop.is_set()
            s.start()
            self.assertTrue(self.wait_for(lambda: s.seq > 0))
            self.assertTrue(self.wait_for(lambda: not s.connected))
            before = s.seq
            self.assertTrue(self.wait_for(lambda: s.seq > before))
            s.stop()
        self.assertFalse(s._ignored)

    def test_auto_tries_only_usb_serial_adapters(self):
        from types import SimpleNamespace as P

        found = seat.bridge_ports(
            lambda: [
                P(device="/dev/ttyACM0", vid=0x04D8),  # a WaterRower S4 (Microchip)
                P(device="/dev/ttyUSB1", vid=0x1A86),  # a CH340 adapter
                P(device="/dev/ttyAMA0", vid=None),  # the Pi's own UART
                P(device="/dev/ttyUSB0", vid=0x10C4),  # a CP2102 adapter
            ]
        )
        self.assertEqual(found, ["/dev/ttyUSB0", "/dev/ttyUSB1"])

    def test_a_port_opens_without_raising_dtr_and_rts(self):
        events = []

        class Serial:
            def __init__(self, port, baud, timeout):
                events.append(("new", port))

            def __setattr__(self, name, value):
                events.append((name, value))

            def open(self):
                events.append(("open", None))

        with mock.patch("serial.Serial", Serial):
            seat._open_serial("/dev/ttyUSB0")
        self.assertEqual(
            events, [("new", None), ("dtr", False), ("rts", False), ("port", "/dev/ttyUSB0"), ("open", None)]
        )

    def test_nothing_there(self):
        s = seat.SeatSensor("auto", opener=lambda p: None, ports=lambda: [])
        self.assertEqual(s._candidates(), [])
        self.assertFalse(s.connected)
        self.assertIsNone(s.latest())


class WriterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.sensor = seat.SeatSensor("off")
        self.writer = seat.SeatWriter(str(self.dir), self.sensor)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, mono: float, cm: int, strength: int = 3600):
        self.sensor.seq += 1
        self.sensor.readings.append((self.sensor.seq, mono, cm, strength))

    def rows(self, session: str) -> list[list[str]]:
        lines = self.writer.path(session).read_text().splitlines()
        self.assertEqual(lines[0], "t,cm,strength")
        return [line.split(",") for line in lines[1:]]

    def test_only_from_just_before_the_first_stroke_and_appended(self):
        for i in range(100):  # 10 s of readings before the first stroke at t0 = 1010
            self.add(1000 + i * 0.1, 118)
        t0 = 1010.0
        self.assertEqual(self.writer.update(None), 0)  # no session yet
        self.assertEqual(self.writer.update(("2026-11-07T1430", t0)), 50)  # the last LEAD_S only
        self.assertEqual(self.writer.update(("2026-11-07T1430", t0)), 0)  # nothing new
        self.add(1010.5, 40)
        self.assertEqual(self.writer.update(("2026-11-07T1430", t0)), 1)
        rows = self.rows("2026-11-07T1430")
        self.assertEqual(len(rows), 51)
        self.assertAlmostEqual(float(rows[0][0]), -5.0, places=3)
        self.assertEqual(rows[-1], ["0.500", "40", "3600"])
        if os.name == "posix":  # Oarlink: owner only, as the session files
            self.assertEqual(stat.S_IMODE(os.stat(self.writer.path("2026-11-07T1430")).st_mode), 0o600)

    def test_a_session_that_comes_back_is_not_written_twice(self):
        self.add(1000.0, 100)
        self.writer.update(("2026-11-07T1430", 1000.0))
        self.writer.update(None)  # e.g. between sessions
        self.add(1001.0, 90)
        self.writer.update(("2026-11-07T1430", 1000.0))
        self.assertEqual([r[1] for r in self.rows("2026-11-07T1430")], ["100", "90"])

    def test_old_seat_files_are_pruned(self):
        for i in range(seat.SEAT_KEEP + 3):
            (self.dir / f"2026-01-01T{i:04d}.seat.csv").write_text("t,cm,strength\n")
        self.add(1000.0, 100)
        self.writer.update(("2026-11-07T1430", 1000.0))
        files = sorted(self.dir.glob("*.seat.csv"))
        self.assertEqual(len(files), seat.SEAT_KEEP + 1)  # the newest SEAT_KEEP before it, and it
        self.assertEqual(files[-1].name, "2026-11-07T1430.seat.csv")


if __name__ == "__main__":
    unittest.main()

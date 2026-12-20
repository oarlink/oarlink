"""A Concept2 PM3, PM4 or PM5 over USB: CSAFE frames in HID reports, against the examples in
Concept2's PM Communication Interface Definition, and a fake PM for the source."""

import pytest

from oarlink.metrics import Counter, Live, Sample, StrokeEvent
from oarlink.metrics import StrokePhase as P
from oarlink.protocols import pm_csafe as c
from oarlink.protocols.pm5 import LBS_PER_N, _checksum, stuff


def test_request_as_in_the_definition():
    # "Command Frame: 0xF1 0x1A 0x01 0xA0 0xBB 0xF2" (get the work time)
    report = c.request((c.Command(c.PM_GET_WORKTIME, wrapped=True),), response_size=0)
    assert report[0] == 0x01 and len(report) == 21
    assert report[1:7] == bytes([0xF1, 0x1A, 0x01, 0xA0, 0xBB, 0xF2])
    poll = c.request(c.POLL)
    assert poll[0] == 0x02 and len(poll) == 121  # room for the answer with the force curve


def test_answers_as_in_the_definition():
    # "Response Frame: 0xF1 0x81 0x1A 0x07 0xA0 0x05 0x98 0x3A 0x00 0x00 0x55 0x4F 0xF2"
    r = c.parse_report(
        bytes([0x01, 0xF1, 0x81, 0x1A, 0x07, 0xA0, 0x05, 0x98, 0x3A, 0, 0, 0x55, 0x4F, 0xF2, 0, 0])
    )
    assert r.state == 1
    assert r.values[0x1AA0] == bytes([0x98, 0x3A, 0, 0, 0x55])  # 150.00 s
    # extended frame: workout type 3 and drag factor 128
    r = c.parse_report(
        bytes([0x01, 0xF0, 0x00, 0xFD, 0x01, 0x1A, 0x06, 0x89, 0x01, 0x03, 0xC1, 0x01, 0x80, 0xD7, 0xF2])
    )
    assert r.values[0x1A89] == b"\x03" and r.values[0x1AC1] == b"\x80"
    with pytest.raises(c.CsafeReadError):
        c.parse_report(bytes([0x01, 0xF1, 0x81, 0x1A, 0x07, 0xA0, 0x05, 0x98, 0x3A, 0, 0, 0x55, 0x40, 0xF2]))


def answer(state=1, *, stroke=1, plot=(), worktime=0, distance=0, stats=None, power=150, rate=24, hr=120):
    """The PM's answer to a poll."""
    inner = bytearray()
    inner += bytes([c.PM_GET_WORKTIME, 5]) + worktime.to_bytes(4, "little") + b"\x00"
    inner += bytes([c.PM_GET_WORKDISTANCE, 5]) + distance.to_bytes(4, "little") + b"\x00"
    inner += bytes([c.PM_GET_STROKESTATE, 1, stroke])
    data = bytes([2 * len(plot)]) + b"".join(v.to_bytes(2, "little") for v in plot)
    inner += bytes([c.PM_GET_FORCEPLOTDATA, 33]) + data + bytes(33 - len(data))
    if stats is not None:
        inner += bytes([c.PM_GET_STROKESTATS, 16]) + stats
    content = bytearray([0x80 | state])
    content += bytes([c.GETCADENCE, 3]) + rate.to_bytes(2, "little") + b"\x54"
    content += bytes([c.GETPOWER, 3]) + power.to_bytes(2, "little") + b"\x58"
    content += bytes([c.GETCALORIES, 2]) + (12).to_bytes(2, "little")
    content += bytes([c.GETHRCUR, 1, hr])
    content += bytes([c.WRAPPER, len(inner)]) + inner
    frame = bytes([0xF1]) + stuff(bytes(content) + bytes([_checksum(bytes(content))])) + bytes([0xF2])
    return bytes([0x02]) + frame + bytes(120 - len(frame))


def stats(length_cm=140, strokes=7, work_j=550.0):
    return (
        bytes(5)
        + bytes([length_cm])
        + strokes.to_bytes(2, "little")
        + bytes(6)
        + round(work_j * 10).to_bytes(2, "little")
    )


CURVE_LBS = [20, 60, 100, 120, 110, 80, 40, 10]


def test_a_stroke_with_its_force_curve():
    d = c.PmCsafeDecoder()
    out = []
    t = 0.0
    for reply in (
        answer(stroke=4, worktime=1000, distance=500),
        answer(stroke=2, plot=CURVE_LBS[:5], worktime=1010, distance=510),
        answer(stroke=2, plot=CURVE_LBS[5:7], worktime=1020, distance=520),
        answer(stroke=3, plot=CURVE_LBS[7:], worktime=1030, distance=530),
        answer(stroke=4, worktime=1040, distance=540, stats=stats()),  # asked for after the drive
    ):
        t += 0.1
        out += d.feed(c.parse_report(reply), t)
    events = [m for m in out if isinstance(m, StrokeEvent)]
    assert [e.phase for e in events] == [P.DRIVE_START, P.RECOVERY_START, P.STROKE_COMPLETE]
    complete = events[-1]
    assert complete.force_curve_n == tuple(round(v / LBS_PER_N) for v in CURVE_LBS)
    assert complete.work_j == 550.0
    samples = [m for m in out if isinstance(m, Sample)]
    last = samples[-1]
    assert last.counters[Counter.ELAPSED_S] == 10.4
    assert last.counters[Counter.DISTANCE_M] == 54.0
    assert last.counters[Counter.STROKES] == 1
    assert last.counters[Counter.ENERGY_KCAL] == 12
    assert last.live[Live.STROKE_RATE_SPM] == 24
    assert last.live[Live.POWER_W] == 150
    assert last.live[Live.PACE_S_PER_500M] == pytest.approx(500 * (2.8 / 150) ** (1 / 3))
    assert last.heart_rate_bpm == 120
    assert any(s.live.get(Live.STROKE_LENGTH_CM) == 140 for s in samples)


def test_no_heart_rate_and_standing_still():
    d = c.PmCsafeDecoder()
    (sample,) = d.feed(c.parse_report(answer(stroke=0, power=0, rate=0, hr=255)), 0.0)
    assert sample.heart_rate_bpm is None
    assert sample.live[Live.PACE_S_PER_500M] == 0 and sample.live[Live.POWER_W] == 0


def test_finding_the_pm_by_its_usb_vendor(tmp_path):
    from oarlink.sources.pm_usb import find_pm

    for name, hid in (("hidraw0", "0003:0000046D:0000C52B"), ("hidraw1", "0003:000017A4:00000002")):
        (tmp_path / name / "device").mkdir(parents=True)
        (tmp_path / name / "device" / "uevent").write_text(f"DRIVER=hid-generic\nHID_ID={hid}\nHID_NAME=x\n")
    assert find_pm(tmp_path) == "/dev/hidraw1"
    assert find_pm(tmp_path / "none") is None


def test_the_usb_source_polls_and_asks_for_the_stroke_after_a_drive():
    from oarlink.sources.pm_usb import PmUsbSource

    replies = [
        answer(stroke=4),
        answer(stroke=2, plot=CURVE_LBS),
        answer(stroke=4),
        answer(stroke=4, stats=stats()),
        answer(stroke=4),
    ]
    source = PmUsbSource()
    asked = []

    def ask(fd, commands):
        asked.append(commands)
        if not replies:
            source._stop.set()
            return None
        return c.parse_report(replies.pop(0))

    source._ask = ask
    sent = []
    source._serve(0, sent.extend, lambda: 1.0)
    assert c.AFTER_DRIVE[0] not in asked[2]
    assert c.AFTER_DRIVE[0] in asked[3]  # after the drive: the stroke's numbers
    assert c.AFTER_DRIVE[0] not in asked[4]
    complete = [m for m in sent if isinstance(m, StrokeEvent) and m.phase is P.STROKE_COMPLETE]
    assert len(complete) == 1 and complete[0].work_j == 550.0


def test_the_usb_source_gives_up_on_a_silent_pm():
    from oarlink.sources.pm_usb import PmUsbSource

    source = PmUsbSource()
    source._ask = lambda fd, commands: None
    with pytest.raises(OSError):
        source._serve(0, lambda m: None, lambda: 0.0)


def test_a_pm_without_stroke_numbers_still_gives_the_curve():
    d = c.PmCsafeDecoder()
    out = []
    for reply in (
        answer(stroke=4),
        answer(stroke=2, plot=CURVE_LBS),
        answer(stroke=4),
        answer(stroke=4),
        answer(stroke=4),
    ):
        out += d.feed(c.parse_report(reply), 0.0)
    complete = [m for m in out if isinstance(m, StrokeEvent) and m.phase is P.STROKE_COMPLETE]
    assert len(complete) == 1 and complete[0].work_j is None

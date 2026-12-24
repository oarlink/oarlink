"""Rowers with a protocol of their own, ported from qdomyos-zwift. Where qdomyos-zwift has tests with
real captures (Echelon's unlock, an Odin R700 on iConsole, a FitShow rower), the same bytes and
expected values are used here."""

import asyncio
import socket
import threading
from types import SimpleNamespace

import pytest

from oarlink.metrics import Counter, Live, Sample
from oarlink.protocols import kettler
from oarlink.rowers import (
    Found,
    by_id,
    domyos,
    echelon,
    fitplus,
    fitshow,
    iconsole,
    pafers,
    proform,
    registry,
    sportsplus,
    sportstech,
)
from oarlink.session import SessionManager
from oarlink.settings import BRAND_KINDS, from_dict
from oarlink.sources.nordictrack_ifit import IFitLog


def last(messages, kind, key):
    return [getattr(m, kind)[key] for m in messages if isinstance(m, Sample) and key in getattr(m, kind)][-1]


def test_every_protocol_can_be_chosen_and_names_are_told_apart():
    ids = [p.id for p in registry()]
    assert len(ids) == len(set(ids)) and set(ids) | {"ble_rower"} == set(BRAND_KINDS)
    cases = {
        "DOMYOS-ROW-1234": "domyos",
        "ECH-ROW-01": "echelon",
        "ROWSPORT 2": "echelon",
        "EW-ST-0042": "sportstech",
        "CARE968300122": "sportsplus",
        "VMAX ROW": "sportsplus",
        "MRK-R28-ABC": "fitplus",
        "I_RW1234": "proform",
    }
    for name, wanted in cases.items():
        found = [p.id for p in registry() if p.auto and p.matches(name, [])]
        assert found[:1] == [wanted], name
    # names that bikes or treadmills share: only when chosen
    for name in ("FS-12345", "PAFERS_T1", "I-CONSOLE+0132", "MRK-R11S-01"):
        assert not [p for p in registry() if p.auto and p.matches(name, [])], name
    assert not sportsplus.is_sportsplus_rower("CARE1234567890"[:13])  # a Sports Plus bike
    assert not domyos.PROTOCOL.matches("DomyosBridge", [])


def test_settings_accept_each_rower():
    for kind in [*BRAND_KINDS, "nordictrack"]:
        assert from_dict({"source": {"kind": kind}}).source.kind == kind
    with pytest.raises(ValueError):
        from_dict({"source": {"kind": "kettler"}})  # needs its address
    assert (
        from_dict({"source": {"kind": "kettler", "rower_address": "00:11:22:33:44:55"}}).source.kind
        == "kettler"
    )


# --------------------------------------------------------------------------- Echelon


@pytest.mark.parametrize(
    ("challenge", "answer"),
    [
        ("f0e0354412468122", "f0e0000063000033"),
        ("f0e09c01240d11aa", "f0e00000040000d4"),
        ("f0e09800013140da", "f0e00000180000e8"),
        ("f0e088293570678d", "f0e00000100000e0"),
        ("f0e0142910648304", "f0e0000066000036"),
    ],
)
def test_echelon_unlock_as_qdomyos_zwift_tests_it(challenge, answer):
    assert echelon.unlock_response(bytes.fromhex(challenge)) == bytes.fromhex(answer)


def test_echelon_answers_once_then_activates_and_reads_split_records():
    d = echelon.EchelonDecoder()
    assert d.feed("c", bytes.fromhex("f0e0354412468122"), 10.0) == []
    assert d.due(10.0) == [bytes.fromhex("f0e0000063000033")]
    assert d.due(10.2) == []
    assert d.due(10.6) == [echelon.ACTIVATION]
    d.feed("c", bytes.fromhex("f0e0354412468122"), 11.0)
    assert d.due(20.0) == []  # one answer per connection
    assert d.feed("c", bytes([0xF0, 0xD2, 0x01, 10, 0xC5]), 11.0) == []
    assert d.resistance == 10
    record = bytearray(21)
    record[0], record[1] = 0xF0, 0xD1
    record[3:5] = (95).to_bytes(2, "big")
    record[11] = 24
    record[13:15] = (125).to_bytes(2, "big")
    assert d.feed("c", bytes(record[:12]), 12.0) == []
    out = d.feed("c", bytes(record[12:]), 12.0)
    assert last(out, "counters", Counter.ELAPSED_S) == 95
    assert last(out, "live", Live.STROKE_RATE_SPM) == 24
    assert last(out, "live", Live.PACE_S_PER_500M) == 125
    assert last(out, "live", Live.POWER_W) == echelon.watts(10, 24) > 0
    assert d.poll()[0][:4] == bytes([0xF0, 0xA0, 0x01, 1]) and d.poll()[0][3] == 2


# --------------------------------------------------------------------------- iConsole (Odin R700)

ODIN_R700 = [  # hex, elapsed, strokes, rate, metres, watts, pace, kcal: qdomyos-zwift's capture, 25 Oct 2026
    ("f0b201e70101010101010101010101010101010102029e", 0, 0, 0, 0, 0, 0, 0),
    ("f0b201e7010b0106011a011201020101014f071302023e", 10, 5, 25, 17, 78, 378, 1),
    ("f0b201e7011f010f011b012b010301010152083c0202a3", 30, 14, 26, 42, 81, 479, 2),
    ("f0b201e7020c01130124013801040101020d0627020251", 71, 18, 35, 55, 111, 338, 3),
    ("f0b201e70124010f0101012e01040101010101010202ff", 35, 14, 0, 45, 0, 0, 3),
    ("f0b201e7061a013c01180335010e01010147052f0202c9", 325, 59, 23, 250, 70, 286, 13),
]


@pytest.mark.parametrize(
    ("hexdata", "elapsed", "strokes", "rate", "metres", "power", "pace", "kcal"), ODIN_R700
)
def test_iconsole_odin_r700_capture(hexdata, elapsed, strokes, rate, metres, power, pace, kcal):
    d = iconsole.IConsoleDecoder()
    assert d.start(Found("I-CONSOLE+0132", iconsole.ISSC_SERVICE, iconsole.ISSC_WRITE)) == list(iconsole.INIT)
    (s,) = d.feed("c", bytes.fromhex(hexdata), 1.0)
    assert s.counters[Counter.ELAPSED_S] == elapsed
    assert s.counters[Counter.STROKES] == strokes
    assert s.counters[Counter.DISTANCE_M] == metres
    assert s.counters[Counter.ENERGY_KCAL] == kcal
    assert s.live[Live.STROKE_RATE_SPM] == rate
    assert s.live[Live.POWER_W] == power
    assert s.live[Live.PACE_S_PER_500M] == (pace if rate else 0)
    assert s.heart_rate_bpm is None


def test_iconsole_r50_uses_its_own_start_and_poll():
    d = iconsole.IConsoleDecoder()
    assert d.start(Found("MRK-R11S-01", "0000fff0-0000-1000-8000-00805f9b34fb", None)) == list(
        iconsole.INIT_R50
    )
    assert d.poll() == [iconsole.POLL_R50]
    assert d.feed("c", bytes.fromhex("f0b201e70101"), 1.0) == []


# --------------------------------------------------------------------------- FitShow


def test_fitshow_frames_as_qdomyos_zwift_tests_them():
    d = fitshow.FitShowDecoder()
    (live,) = d.feed("c", bytes.fromhex("0242026100000d00006e0000004203"), 1.0)
    assert live.live[Live.STROKE_RATE_SPM] == 13 and live.live[Live.POWER_W] == 11.0
    (totals,) = d.feed("c", bytes.fromhex("02430124000f8000000800e103"), 2.0)
    assert totals.counters[Counter.ELAPSED_S] == 36
    assert totals.counters[Counter.DISTANCE_M] == 150  # 15 in tens of metres
    assert totals.counters[Counter.STROKES] == 8
    (second,) = d.feed("c", bytes.fromhex("0243012e00118000000900f403"), 4.0)
    assert second.counters[Counter.DISTANCE_M] == 170
    assert second.live[Live.PACE_S_PER_500M] == pytest.approx(500 / 10)  # 20 m in 2 s
    assert d.feed("c", bytes.fromhex("0242004203"), 5.0) == []  # idle short status: nothing new
    assert not fitshow.valid(bytes.fromhex("0242026100000d00006e0000004103"))
    assert d.poll() != d.poll()  # status and totals by turns


# --------------------------------------------------------------------------- the others


def test_domyos_record():
    d = domyos.DomyosDecoder()
    record = bytearray(26)
    record[2:4] = (120).to_bytes(2, "big")
    record[6:8] = (130).to_bytes(2, "big")
    record[9] = 22
    record[10:12] = (55).to_bytes(2, "big")
    record[18] = 140
    out = d.feed("c", bytes(record), 1.0) + d.feed("c", bytes(record), 2.0)
    assert last(out, "counters", Counter.STROKES) == 120
    assert last(out, "counters", Counter.ENERGY_KCAL) == 55
    assert last(out, "counters", Counter.DISTANCE_M) == pytest.approx(500 / 130)
    assert last(out, "live", Live.PACE_S_PER_500M) == 130
    assert out[-1].heart_rate_bpm == 140
    assert d.poll() == [domyos.NO_OP] and len(domyos.INIT) == 12


def test_sportstech_pafers_sportsplus_fitplus_records():
    st = bytearray(20)
    st[3], st[4] = 2, 5
    st[7:9] = (30).to_bytes(2, "big")
    st[9:11] = (150).to_bytes(2, "big")
    st[11] = 120
    st[12:14] = (144).to_bytes(2, "big")  # 14.4 km/h = 4 m/s
    st[17] = 26
    (s,) = sportstech.SportstechDecoder().feed("c", bytes(st), 1.0)
    assert s.counters[Counter.ELAPSED_S] == 125 and s.live[Live.POWER_W] == 150
    assert s.live[Live.PACE_S_PER_500M] == pytest.approx(125.0)

    pf = bytes([0, 0, 0, 18, 0, 5, 0, 24, 0, 160])
    (s,) = pafers.PafersDecoder().feed("c", pf, 1.0)
    assert s.live[Live.STROKE_RATE_SPM] == 24 and s.live[Live.POWER_W] == 160

    sp = bytearray(12)
    sp[1], sp[3], sp[8] = 0x10, 0x26, 130  # 26 strokes a minute in BCD
    dec = sportsplus.SportsPlusDecoder()
    (s,) = dec.feed("c", bytes(sp), 1.0)
    assert s.live[Live.STROKE_RATE_SPM] == 26 and s.heart_rate_bpm == 130 and s.live[Live.POWER_W] > 0
    assert dec.start(Found("VMAX", "fff0", "0000ffe2-0000-1000-8000-00805f9b34fb")) == [sportsplus.START_XM]
    assert dec.start(Found("VMAX", "fff0", "0000fff2-0000-1000-8000-00805f9b34fb")) == [sportsplus.START] * 6

    fp = bytearray(15)
    fp[6] = 25
    fp[9:11] = (1500).to_bytes(2, "little")  # 150.0 W
    (s,) = fitplus.FitPlusDecoder().feed("c", bytes(fp), 1.0)
    assert s.live[Live.POWER_W] == 150 and s.live[Live.PACE_S_PER_500M] == pytest.approx(
        500 * (2.8 / 150) ** (1 / 3)
    )


def test_proform_frames_and_the_750r_long_answers():
    for frames in (
        proform.INIT_USUAL,
        proform.INIT_SPORT_RL,
        proform.INIT_750R,
        proform.INIT_PFRW48120,
        proform.POLL_USUAL,
        proform.POLL_750R,
    ):
        assert all(len(f) in (4, 20) for f in frames)
    assert len(proform.INIT_750R) == 40 and len(proform.INIT_PFRW48120) == 38
    assert by_id("proform_750r").decoder is proform.ProForm750RDecoder

    d = proform.ProFormDecoder()
    rate = bytearray(20)
    rate[0], rate[1], rate[12] = 0xFF, 0x11, 23
    rate[13:15] = (128).to_bytes(2, "little")
    power = bytearray(20)
    power[:6] = bytes([0x00, 0x12, 0x01, 0x04, 0x02, 0x2E])
    power[12:14] = (140).to_bytes(2, "little")
    power[14:16] = (321).to_bytes(2, "little")
    out = d.feed("c", bytes(rate), 1.0) + d.feed("c", bytes(power), 1.5)
    assert last(out, "live", Live.STROKE_RATE_SPM) == 23 and last(out, "live", Live.PACE_S_PER_500M) == 128
    assert last(out, "live", Live.POWER_W) == 140 and last(out, "counters", Counter.DISTANCE_M) == 321

    def long_answer(body):
        body = bytearray(body)
        body[-1] = sum(body[4:-1]) & 0xFF
        n = 4 if len(body) == 50 else 3
        frames = [bytes([0xFE, 0x02, len(body), n]) + bytes(16)]
        for i in range(n - 2):
            frames.append(bytes([i, 0x12]) + bytes(body[18 * i : 18 * i + 18]))
        rest = bytes(body[18 * (n - 2) :])
        frames.append(bytes([0xFF, len(rest)]) + rest + bytes(18 - len(rest)))
        return frames

    strokes = bytearray(50)
    strokes[:8] = bytes.fromhex("0104022e142e0202")
    strokes[46:48] = (37).to_bytes(2, "little")
    strokes[48] = 21
    pace = bytearray(33)
    pace[:8] = bytes.fromhex("0104021d141d0202")
    pace[27:29] = (153).to_bytes(2, "little")
    d750 = proform.ProForm750RDecoder()
    out = []
    for frame in long_answer(strokes) + long_answer(pace):
        out += d750.feed("c", frame, 2.0)
    assert last(out, "counters", Counter.STROKES) == 37
    assert last(out, "live", Live.STROKE_RATE_SPM) == 21 and last(out, "live", Live.PACE_S_PER_500M) == 153
    broken = long_answer(pace)
    broken[-1] = broken[-1][:5] + bytes([broken[-1][5] ^ 1]) + broken[-1][6:]
    assert proform.LongAnswer().feed(broken[0]) is None
    la = proform.LongAnswer()
    assert [la.feed(f) for f in broken][-1] is None  # checksum wrong


def rl_power(watts, metres, state):
    """The Sport RL's 50-byte answer in its four fragments."""
    body = bytearray(50)
    body[:8] = bytes.fromhex("0104022e142e0202")
    body[10:12], body[12:14] = watts.to_bytes(2, "little"), metres.to_bytes(2, "little")
    body[25] = state
    body[-1] = sum(body[4:-1]) & 0xFF
    parts = [bytes([i, 0x12]) + bytes(body[18 * i : 18 * i + 18]) for i in range(2)]
    return [bytes([0xFE, 2, 50, 4]) + bytes(16), *parts, bytes([0xFF, 14]) + bytes(body[36:]) + bytes(4)]


def rl_stroke(count, rate, pace):
    return bytes(
        [0xFF, 0x11, *bytes(8), *count.to_bytes(2, "little"), rate, *pace.to_bytes(2, "little")]
    ) + bytes(5)


@pytest.mark.parametrize("model", ["proform", "proform_sport_rl"])
@pytest.mark.parametrize("new_row", [False, True])
def test_proform_distance_survives_a_pause(model, new_row):
    """In a pause the distance reads 0; then it goes on, or a new row starts at 0."""
    protocol = by_id(model)
    d, session, t = protocol.decoder(), SessionManager(protocol.capabilities), 0.0
    after = range(4, 24, 4) if new_row else range(244, 264, 4)
    for metres in (*range(4, 244, 4), *[0] * 5, *after):
        watts, state = (150, 2) if metres else (0, 3)
        for frame in (*rl_power(watts, metres, state), rl_stroke(max(metres, 1) // 10, 24, 125)):
            t += 0.2
            for sample in d.feed("c", frame, t):
                session.on_sample(sample)
    # the total starts at what the rower shows first
    assert session.counters[Counter.DISTANCE_M].total == pytest.approx(260)


def test_proform_sport_rl_counts_its_own_strokes_and_stands_still_in_a_pause():
    d = by_id("proform_sport_rl").decoder()
    out = []
    for frame in (*rl_power(150, 100, 2), rl_stroke(293, 24, 125)):
        out += d.feed("c", frame, 1.0)
    assert last(out, "counters", Counter.STROKES) == 293
    assert last(out, "live", Live.STROKE_RATE_SPM) == 24 and last(out, "live", Live.POWER_W) == 150
    before = last(out, "counters", Counter.ELAPSED_S)
    out = []
    for t in range(2, 6):  # the last stroke's rate keeps coming
        for frame in (*rl_power(0, 0, 3), rl_stroke(293, 24, 125)):
            out += d.feed("c", frame, float(t))
    assert last(out, "live", Live.STROKE_RATE_SPM) == last(out, "live", Live.PACE_S_PER_500M) == 0
    assert last(out, "counters", Counter.STROKES) == 293
    assert last(out, "counters", Counter.ELAPSED_S) <= before + 1


# --------------------------------------------------------------------------- Kettler Coach S


def test_kettler_frames_escape_check_and_handshake():
    payload = bytes([0x02, 0x10, 0x03, 0x41])
    frame = kettler.encode(kettler.RESISTANCE_LEVEL, kettler.WRITE, payload)
    assert frame.count(0x02) == 1 and frame[0] == 0x02  # only the start is a bare STX
    buffer = bytearray(b"\x99" + frame + frame[:5])
    (decoded,) = kettler.consume(buffer)
    assert decoded == kettler.Frame(kettler.RESISTANCE_LEVEL, kettler.WRITE, payload)
    assert bytes(buffer) == frame[:5]  # the partial frame waits
    bad = bytearray(frame[:-1] + bytes([frame[-1] ^ 1]))
    assert kettler.consume(bad) == []
    salt = b"\x12\x34"
    assert kettler.valid_handshake(kettler.handshake_for(salt))
    assert not kettler.valid_handshake(salt + bytes(16))


def telemetry(strokes, metres, watts, level=4):
    p = bytearray(24)
    p[0:2] = b"\x00\x04"
    p[2:4] = strokes.to_bytes(2, "big")
    p[6:8] = watts.to_bytes(2, "big")
    p[16:18] = metres.to_bytes(2, "big")
    p[23] = level
    return kettler.Frame(kettler.ROWING_TELEMETRY, kettler.ANSWER, bytes(p))


def test_kettler_telemetry_per_stroke():
    d = kettler.CoachSDecoder()
    out = []
    for i, t in enumerate((0.0, 2.5, 5.0, 7.5)):
        out += d.feed(telemetry(10 + i, 100 + 10 * i, 180 + i), t)
    assert last(out, "counters", Counter.STROKES) == 13
    assert last(out, "counters", Counter.DISTANCE_M) == 130
    assert last(out, "live", Live.POWER_W) == 183
    assert last(out, "live", Live.STROKE_RATE_SPM) == pytest.approx(24.0)
    assert last(out, "live", Live.PACE_S_PER_500M) == pytest.approx(125.0)
    (idle,) = d.feed(telemetry(13, 130, 183), 20.0)
    assert idle.live[Live.POWER_W] == 0 and idle.live[Live.STROKE_RATE_SPM] == 0
    (hr,) = d.feed(kettler.Frame(kettler.HEART_RATE, kettler.ANSWER, (128).to_bytes(2, "big")), 21.0)
    assert hr.heart_rate_bpm == 128


def test_kettler_source_handshakes_then_polls():
    from oarlink.sources.kettler_rfcomm import KettlerSource

    ours, rower = socket.socketpair()
    source = KettlerSource("00:11:22:33:44:55", 1, connect=lambda a, c: ours)
    got = []

    def fake_rower():
        buffer = bytearray()
        asked = []
        while len(asked) < 9:
            data = rower.recv(4096)
            if not data:
                return
            buffer += data
            for frame in kettler.consume(buffer):
                asked.append(frame.function)
                if frame.function == kettler.HANDSHAKE:
                    reply = kettler.handshake_for(b"\xab\xcd")
                    rower.sendall(kettler.encode(kettler.HANDSHAKE, kettler.ANSWER, reply))
                elif frame.function == kettler.ROWING_TELEMETRY:
                    rower.sendall(
                        kettler.encode(frame.function, kettler.ANSWER, telemetry(5, 40, 150).payload)
                    )
                else:
                    rower.sendall(kettler.encode(frame.function, kettler.ANSWER, b"\x00"))
        source._stop.set()
        fake_rower.asked = asked

    thread = threading.Thread(target=fake_rower)
    thread.start()
    source._serve(ours, got.extend)
    thread.join(5)
    assert fake_rower.asked[0] == kettler.HANDSHAKE
    assert fake_rower.asked[1:5] == list(kettler.SETUP_READS)
    assert fake_rower.asked[5:9] == list(kettler.POLL_READS)
    assert any(isinstance(m, Sample) and m.counters.get(Counter.STROKES) == 5 for m in got)
    ours.close()
    rower.close()


# --------------------------------------------------------------------------- NordicTrack (iFit log)


def test_nordictrack_ifit_log_lines():
    log = IFitLog()
    text = "12-20 18:00:01 I/Console: Changed KPH 14.4\n... Changed RPM 24\n... Changed Watts 150\nnoise\n"
    (s,) = log.feed(text, 1.0)
    assert s.live[Live.STROKE_RATE_SPM] == 24 and s.live[Live.POWER_W] == 150
    assert s.live[Live.PACE_S_PER_500M] == pytest.approx(125.0)
    (s,) = log.feed("Changed KPH 14,4", 3.0)  # a comma as decimal point
    assert s.counters[Counter.DISTANCE_M] == pytest.approx(8.0)
    assert log.feed("nothing of interest", 4.0) == []


# --------------------------------------------------------------------------- the Bluetooth source


class FakeServices:
    def __init__(self, services, chars):
        self.services, self.chars = set(services), set(chars)

    def get_service(self, uuid):
        return uuid if uuid in self.services else None

    def get_characteristic(self, uuid):
        return uuid if uuid in self.chars else None


class FakeClient:
    def __init__(self, services, chars):
        self.services = FakeServices(services, chars)
        self.written, self.notify = [], {}
        self.is_connected = True

    async def start_notify(self, uuid, callback):
        self.notify[uuid] = callback

    async def write_gatt_char(self, uuid, data, response):
        self.written.append((uuid, bytes(data)))


def test_bluetooth_source_starts_a_rower_and_falls_back_to_ftms():
    from oarlink.sources.brand_ble import ROWER_DATA, BrandRowerSource

    async def main():
        source = BrandRowerSource("hci0", protocols=[sportstech.PROTOCOL])
        client = FakeClient(
            [sportstech.PROTOCOL.service], [sportstech.PROTOCOL.write, *sportstech.PROTOCOL.notify]
        )
        got = []
        await source.serve(client, got.append)
        await asyncio.sleep(0.05)
        writes = [d for _, d in client.written]
        assert writes[:4] == list(sportstech.INIT)
        assert sportstech.NO_OP in writes
        client.is_connected = False

        ftms_rower = BrandRowerSource("hci0", protocols=[domyos.PROTOCOL])
        client = FakeClient([], [ROWER_DATA])
        await ftms_rower.serve(client, got.append)
        assert ROWER_DATA in client.notify and ftms_rower.ftms is not None

    asyncio.run(main())


@pytest.mark.parametrize(
    ("offered", "kind", "confirmed"),
    [
        (["read", "write"], "proform_sport_rl", True),
        (["write-without-response"], "proform", False),
        (["write", "write-without-response"], "domyos", True),
        (["write", "write-without-response"], "fitshow", False),
        (["write"], "fitshow", True),
        ([], "echelon", True),
    ],
)
def test_writes_as_the_rower_offers(offered, kind, confirmed):
    from oarlink.sources.brand_ble import BrandRowerSource

    protocol = by_id(kind)
    services = SimpleNamespace(get_characteristic=lambda _: SimpleNamespace(properties=offered))
    source = BrandRowerSource("hci0", protocols=[protocol])
    source.write_char = protocol.write
    assert source._confirmed(services, protocol) is confirmed


def test_automatic_choice_takes_a_brand_rower():
    from oarlink.sources.brand_ble import is_brand_rower

    dev = SimpleNamespace(address="EC:01", name=None)
    assert is_brand_rower(dev, SimpleNamespace(service_uuids=[], local_name="ECH-ROW-7"))
    assert not is_brand_rower(dev, SimpleNamespace(service_uuids=[], local_name="FS-123"))

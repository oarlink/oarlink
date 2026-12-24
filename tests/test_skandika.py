# SPDX-License-Identifier: GPL-3.0-only
"""The Skandika Venn, with the messages skandika-venn-app recorded; and starting a silent FTMS rower."""

import asyncio
from types import SimpleNamespace

import pytest

from oarlink.metrics import Counter, Live
from oarlink.rowers import by_id, skandika
from oarlink.rowers.skandika import ACCEPTED, ASK, GREETING, SkandikaDecoder
from oarlink.sources import ftms_ble
from oarlink.sources.brand_ble import BrandRowerSource, protocol_for

NUMBERS = bytes.fromhex("fcac09003b0013000d0000330018 00116cec")
CODE, ANSWER = bytes.fromhex("fc158544d3ec"), bytes.fromhex("ffbb8131d148ec")


def numbers(strokes, tens, rate, tenths=0):
    body = bytes([0xAC, 9, 0, 0])
    body += b"".join(v.to_bytes(2, "big") for v in (strokes, tens)) + b"\x00"
    body += b"".join(v.to_bytes(2, "big") for v in (tenths, rate, 0))
    return b"\xfc" + body + bytes([sum(body) & 0xFF, 0xEC])


def test_the_code_is_answered():
    d = SkandikaDecoder()
    for code, answer in ((CODE, ANSWER), ("fc118f1e92ec", "ffbb696cebc2ec")):
        code, answer = (bytes.fromhex(x) if isinstance(x, str) else x for x in (code, answer))
        assert d.feed("c", code, 0.0) == [] and d.due(0.0) == [answer]
    assert d.due(0.1) == []  # once


def test_greets_again_until_accepted_and_then_asks():
    d = SkandikaDecoder()
    assert d.start(None) == [GREETING]
    assert [d.poll() for _ in range(6)] == [[]] * 5 + [[GREETING]]
    d.feed("c", ACCEPTED, 1.0)
    assert d.poll() == [ASK] == d.poll()


def test_the_recorded_numbers():
    (s,) = SkandikaDecoder().feed("c", NUMBERS, 1.0)
    assert s.counters[Counter.STROKES] == 19 and s.counters[Counter.DISTANCE_M] == 130
    assert s.counters[Counter.ENERGY_KCAL] == pytest.approx(5.1)
    assert s.live[Live.STROKE_RATE_SPM] == 24 and s.heart_rate_bpm is None
    assert numbers(19, 13, 24)[5:9] == NUMBERS[5:9]  # so the messages made here are like the real one


@pytest.mark.parametrize("bad", [NUMBERS[:-2] + b"\x6d\xec", NUMBERS[:-1], b"", b"\xfc"])
def test_what_is_not_right_is_left_out(bad):
    d = SkandikaDecoder()
    assert d.feed("c", bad, 1.0) == [] and d.due(1.0) == []


def test_pace_and_standing_still():
    d = SkandikaDecoder()
    for second in range(61):  # 2.5 m/s, 20 strokes a minute
        (s,) = d.feed("c", numbers(second // 3, second // 4, 20), float(second))
    assert s.live[Live.PACE_S_PER_500M] == pytest.approx(200, rel=0.03)
    assert s.live[Live.POWER_W] == pytest.approx(43.75, rel=0.1)
    assert s.counters[Counter.ELAPSED_S] == pytest.approx(58, abs=2)
    for second in range(61, 75):  # no strokes any more, the rate stays
        (s,) = d.feed("c", numbers(20, 15, 20), float(second))
    assert set(s.live.values()) == {0.0}


def test_found_by_name_but_ftms_goes_first():
    def kind(name, *services):
        found = protocol_for(
            SimpleNamespace(name=None), SimpleNamespace(local_name=name, service_uuids=list(services))
        )
        return found and found.id

    assert kind("Rower(1A2B)") == "skandika"
    assert kind("Rower(1A2B)", ftms_ble.SERVICE_UUID) is None
    assert kind("Rower") is None and kind("Rower 12") is None and kind("SmartRower(1)") is None
    assert kind("DOMYOS-ROW-1", ftms_ble.SERVICE_UUID) == "domyos"


class Client:
    """A connected rower: `chars` by service; writes go to `written`."""

    is_connected = True

    def __init__(self, chars, refuse=False):
        class Services(list):
            def get_service(self, uuid):
                return next((s for s in self if s.uuid == uuid), None)

            def get_characteristic(self, uuid):
                return next((c for s in self for c in s.characteristics if c.uuid == uuid), None)

        self.services = Services(
            SimpleNamespace(
                uuid=s, characteristics=[SimpleNamespace(uuid=c, handle=i) for i, c in enumerate(cs)]
            )
            for s, cs in chars.items()
        )
        self.notify, self.written, self.refuse = {}, [], refuse

    async def start_notify(self, char, callback):
        self.notify[getattr(char, "uuid", char)] = callback

    async def write_gatt_char(self, char, message, response):
        if self.refuse:
            raise OSError("not permitted")
        self.written.append((getattr(char, "uuid", char), bytes(message), response))


def test_the_whole_conversation():
    protocol = by_id("skandika")

    async def main():
        client, samples = Client({protocol.service: [protocol.write]}), []
        source = BrandRowerSource("hci0", protocols=[protocol])
        await source.serve(client, samples.append)
        say = client.notify[protocol.write]
        say(None, bytearray(CODE))
        await asyncio.sleep(0.15)
        say(None, bytearray(ACCEPTED))
        await asyncio.sleep(1.1)
        say(None, bytearray(NUMBERS))
        client.is_connected = False
        return client.written, samples

    written, samples = asyncio.run(main())
    assert written == [(protocol.write, m, False) for m in (GREETING, ANSWER, ASK)]
    assert samples[0].counters[Counter.STROKES] == 19
    assert skandika.PROTOCOL.write.startswith("0000fff6")  # never FFF5, which asks for a PIN


FTMS = {ftms_ble.SERVICE_UUID: [ftms_ble.ROWER_DATA_UUID, ftms_ble.CONTROL_POINT_UUID]}


@pytest.mark.parametrize(
    ("chars", "speaks", "refuse", "told"),
    [
        (FTMS, False, False, [b"\x00", b"\x07"]),
        (FTMS, True, False, []),  # sends by itself: left alone
        (FTMS, False, True, []),  # refuses: no more than a line in the log
        ({ftms_ble.SERVICE_UUID: [ftms_ble.ROWER_DATA_UUID]}, False, False, []),
    ],
)
@pytest.mark.parametrize("brand", [False, True])
def test_only_a_silent_ftms_rower_is_told_to_start(monkeypatch, chars, speaks, refuse, told, brand):
    monkeypatch.setattr(ftms_ble, "SILENT_S", 0.05)

    async def main():
        client = Client(chars, refuse)
        if brand:
            source = BrandRowerSource("hci0", protocols=[by_id("domyos")])
            await source.serve(client, lambda _s: None)
        else:
            source = ftms_ble.FtmsSource("hci0")

            async def run(on_connected):
                await on_connected(client)

            source.link.run = run
            await source.run(lambda _s: None)
        if speaks:
            data = SimpleNamespace(uuid=ftms_ble.ROWER_DATA_UUID, handle=0)
            client.notify[ftms_ble.ROWER_DATA_UUID](data, bytearray(5))  # zeros count too: it sends
        await asyncio.wait_for(source._starting, 2)
        return client

    client = asyncio.run(main())
    assert client.written == [(ftms_ble.CONTROL_POINT_UUID, m, True) for m in told]
    assert (ftms_ble.CONTROL_POINT_UUID in client.notify) == bool(told or refuse)

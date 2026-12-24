# SPDX-License-Identifier: GPL-3.0-only
"""ProForm and NordicTrack rowers on iFit Bluetooth: "I_RW...".

Ported from qdomyos-zwift (GPL-3.0) src/devices/proformrower/proformrower.cpp. Service
00001533-1412-efde-1523-785feabcd123 (write ...1534, notify ...1535). Four models, which differ
in their start-up frames and polling and which the name doesn't tell apart, so the three other
than the usual one are chosen in Settings, as in qdomyos-zwift:

- the usual model: 23 start-up frames 0.4 s apart, then a cycle of six polling frames;
- the Sport RL: the same, with its own start-up frames;
- the 750R: 40 start-up frames and its own cycle of six;
- the Sport RL PFRW48120: the 750R's way with a few frames of its own, 0.1 s apart.

Records, 20 bytes (little endian):
- FF 11 with bytes 2-9 zero: stroke rate [12], pace per 500 m in seconds [13:15];
- 00 12 01 04 02 then 2E, 30 or 31: power in W [12:14], distance in m [14:16]. In a pause the distance
  can read 0, and goes on from where it was;
- on the 750R and PFRW48120 also longer answers over 3 or 4 fragments (FE 02 <length> <count>,
  then 00 12 / 01 12 / FF <n> with 18 bytes each), with a checksum: 50 bytes from 01 04 02 2E 14
  2E 02 02 carry the strokes [46:48] and stroke rate [48]; 33 bytes from 01 04 02 1D 14 1D 02 02
  the pace per 500 m [27:29].

On the Sport RL, from fmairesse/rad-rower's notes (docs/agents/protocole-ble.md, commit 3ef650c; no
licence, so the facts only), made with that rower and captures of iFit: FF 11 also has the rower's own
stroke count [10:12], and the 50 bytes, asked for with this cycle, the state [25]: 1 idle, 2 rowing,
3 paused, 4 ended. The other models may differ.
"""

from __future__ import annotations

from dataclasses import replace

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Elapsed, Energy, Message, Protocol, StrokeCounter


def h(text: str) -> bytes:
    """A frame from hex; frames longer than four bytes are 20 bytes, padded with zeros."""
    raw = bytes.fromhex(text.replace(" ", ""))
    return raw if len(raw) <= 4 else raw + bytes(20 - len(raw))


SERVICE = "00001533-1412-efde-1523-785feabcd123"
WRITE = "00001534-1412-efde-1523-785feabcd123"
NOTIFY = "00001535-1412-efde-1523-785feabcd123"

# the usual model and the Sport RL
I1 = h("fe020802")
I2 = h("ff08 0204 0204 0204 8187")
I3 = h("ff08 0204 0204 1404 8098")
I4 = h("ff08 0204 0204 1404 88a0")
I5 = h("fe020a02")
I6 = h("ff0a 0204 0206 0206 8200 008a")
I7 = h("ff0a 0204 0206 0206 8400 008c")
I8 = h("ff08 0204 0204 0204 959b")
I9 = h("fe022c04")
I10 = h("0012020402281428900701ede8e9e8f5f009001d")
I11 = h("0112283948556099b0adc8e908557089a0fd0859")
I12 = h("ff0868b5c09802000055")
I10_RL = h("0012020402281428900701f2f4f4f2fe08001e2a")
I11_RL = h("01123c4c5a669088a6c2e404224e98b0ce1a2c7c")
I12_RL = h("ff088ad6209802")
N1 = h("fe021903")
N2 = h("001202040215141502000f001000c01c4c0000e0")
N3 = h("ff07 0000 0010 0008 6a")
N4 = h("fe021703")
N5 = h("0012 0204 0213 1413 020c")
N6 = h("ff05 0080 0100 b6")
N7_RL = h("0012 0204 0215 1415 020e")
N8_RL = h("ff07 0000 0010 0100 4a")
INIT_USUAL = (I1, I2, I1, I3, I1, I4, I5, I6, I5, I7, I1, I8, I9, I10, I11, I12, N4, N2, N3, N4, N5, N6, N4)
INIT_SPORT_RL = (
    *(I1, I2, I1, I3, I1, I4, I5, I6, I5, I7, I1, I8, I9),
    *(I10_RL, I11_RL, I12_RL, N4, N5, N6, N1, N7_RL, N8_RL, N1, N2, N3),
)
POLL_USUAL = (
    h("fe021703"),
    h("001202040213141302000d1c9e310000404000 80"),
    h("ff05 0000 0081 a2"),
    h("fe021903"),
    h("0012 0204 0215 1415 0200 0f80 0040"),
    h("ff07 0000 0000 e011 eb"),
)

# the 750R and the Sport RL PFRW48120
INIT_750R = (
    h("fe020802"),
    h("ff08 0204 0204 0204 8187"),
    h("fe020802"),
    h("ff08 0204 0204 1404 8098"),
    h("fe020802"),
    h("ff08 0204 0204 1404 88a0"),
    h("fe020b02"),
    h("ff0b 0204 0207 0207 8200 008b"),  # 8: the PFRW48120 has its own
    h("fe020a02"),
    h("ff0a 0204 0206 0206 8400 008c"),
    h("fe020802"),
    h("ff08 0204 0204 0204 959b"),
    h("fe022c04"),
    h("0012020402281428900701 1b2037445360779cbb"),  # 14
    h("0112c0e704234067 8cdbe0374493a0f73c7b80c7"),  # 15
    h("ff080443809802000 0cb".replace(" ", "")),  # 16
    h("fe021903"),
    h("0012 0204 0215 1415 020e"),
    h("ff07 0000 0010 0100 4a"),
    h("fe021703"),
    h("0012 0204 0213 1413 020c"),
    h("ff05 0080 0100 b6"),
    h("fe021903"),
    h("001202040215141502000f001000c01c4c0000e0"),
    h("ff07 0000 0010 0008 6a"),
    h("fe021803"),
    h("001202040214141402000e1c963100104040 0080"),
    h("ff06 0000 0081 600c"),
    h("fe021102"),
    h("ff11 0204 020d 140d 0205 0000 0000 0858 0200 8a"),
    h("fe021903"),
    h("0012 0204 0215 1415 020e"),
    h("ff07 0000 0010 0100 4a"),
    h("fe021002"),
    h("ff10 0204 020c 140c 0204 0000 0002 e41f 002b"),  # 35
    h("fe021903"),
    h("0012 0204 0215 1415 0200 0f80 0040"),
    h("ff07 0000 0010 8011 9b"),
    h("fe021002"),  # 39 and 40: not on the PFRW48120
    h("ff10 0204 020c 140c 0205 0000 0000 1000 0037"),
)
PFRW_SWAPS = {
    7: h("ff0b 0204 0207 0207 8200 0000 8b"),
    13: h("0012020402281428900701ede8e9e8f5f009001d"),
    14: h("0112283948556099b0adc8e908557089a0fd0859"),
    15: h("ff0868b5c09802000055"),
    34: h("ff10 0204 020c 140c 0204 0000 0002 d020 0018"),
}
INIT_PFRW48120 = tuple(PFRW_SWAPS.get(i, frame) for i, frame in enumerate(INIT_750R[:38]))
POLL_750R = (
    h("fe021803"),
    h("001202040214141402000e1c963100104040 0080"),
    h("ff06 0000 0081 600c"),
    h("fe021903"),
    h("0012 0204 0215 1415 0200 0f80 0040"),
    h("ff07 0000 0010 8011 9b"),
)


class LongAnswer:
    """Puts the 750R's answers together from their 20-byte fragments (ProformRowerTelemetryParser)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.body = b""
        self.length = 0
        self.count = 0
        self.received = 0

    def feed(self, fragment: bytes) -> dict[str, float] | None:
        if len(fragment) != 20:
            self.reset()
            return None
        first, second = fragment[0], fragment[1]
        if first == 0xFE and second == 0x02:
            self.reset()
            self.length, self.count = fragment[2], fragment[3]
            if (self.length, self.count) in ((50, 4), (33, 3)):
                self.received = 1
            else:
                self.reset()
            return None
        if self.length == 0 or self.received == 0:
            self.reset()
            return None
        if first == self.received - 1 and second == 0x12 and self.received < self.count:
            if len(self.body) + 18 > self.length:
                self.reset()
                return None
            self.body += fragment[2:20]
            self.received += 1
        elif first == 0xFF and self.received + 1 == self.count:
            final = second
            if final == 0 or final > 18 or final != self.length - len(self.body):
                self.reset()
                return None
            self.body += fragment[2 : 2 + final]
            self.received += 1
        else:
            self.reset()
            return None
        if self.received != self.count:
            return None
        body, length = self.body, self.length
        self.reset()
        if len(body) != length or len(body) < 2 or sum(body[4:-1]) & 0xFF != body[-1]:
            return None
        if len(body) == 50 and body.startswith(bytes.fromhex("0104022e142e0202")):
            return {
                "strokes": float(int.from_bytes(body[46:48], "little")),
                "rate": float(body[48]),
                "state": float(body[25]),
            }
        if len(body) == 33 and body.startswith(bytes.fromhex("0104021d141d0202")):
            pace = int.from_bytes(body[27:29], "little")
            return {"pace": float(pace)}
        return None


class ProFormDecoder(Decoder):
    polls: tuple[bytes, ...] = POLL_USUAL
    long_answers = False
    sport_rl = False

    def __init__(self) -> None:
        self.turn = 0
        self.rate = 0.0
        self.pace = 0.0
        self.power = 0.0
        self.distance = 0.0
        self.console_strokes: float | None = None
        self.paused = False
        self.long = LongAnswer()
        self.strokes = StrokeCounter()
        self.elapsed = Elapsed()
        self.energy = Energy()

    def poll(self) -> list[bytes]:
        frame = self.polls[self.turn]
        self.turn = (self.turn + 1) % len(self.polls)
        return [frame]

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) != 20:
            return []
        changed = False
        if self.long_answers:
            answer = self.long.feed(data)
            if answer is not None:
                self.rate = answer.get("rate", self.rate)
                self.pace = answer.get("pace", self.pace)
                if "strokes" in answer:
                    self.console_strokes = answer["strokes"]
                changed = True
        elif self.sport_rl:
            answer = self.long.feed(data)
            if answer is not None and "state" in answer:
                self.paused = answer["state"] in (3, 4)
                changed = True
        if data[0] == 0xFF and data[1] == 0x11 and not any(data[2:10]):
            if self.sport_rl:
                count = float(int.from_bytes(data[10:12], "little"))
                self.console_strokes = count or self.console_strokes  # 0 after a count: not a new total
            rate = data[12]
            pace = int.from_bytes(data[13:15], "little")
            if rate == 0 and pace > 0:
                return []
            self.rate, self.pace = float(rate), float(pace)
            changed = True
        elif (
            data[:5] == bytes([0x00, 0x12, 0x01, 0x04, 0x02])
            and data[5] in (0x2E, 0x30, 0x31)
            and data[12:20] != b"\xff" * 8
        ):
            self.power = float(int.from_bytes(data[12:14], "little"))
            # 0 in a pause; a new row counts up from 1 again, which the session takes as a restart
            self.distance = float(int.from_bytes(data[14:16], "little")) or self.distance
            changed = True
        if not changed:
            return []
        moving = self.rate > 0 and not self.paused
        live_rate = self.rate if moving else 0.0
        counted = self.strokes.add(live_rate, time)
        return [
            Sample(
                time,
                counters={
                    Counter.DISTANCE_M: self.distance,
                    Counter.STROKES: self.console_strokes if self.console_strokes is not None else counted,
                    Counter.ELAPSED_S: self.elapsed.add(moving, time),
                    Counter.ENERGY_KCAL: self.energy.add(self.power, moving, time),
                },
                live={
                    Live.STROKE_RATE_SPM: live_rate,
                    Live.PACE_S_PER_500M: self.pace if moving else 0.0,
                    Live.POWER_W: self.power if moving else 0.0,
                },
            )
        ]


class ProFormSportRLDecoder(ProFormDecoder):
    sport_rl = True


class ProForm750RDecoder(ProFormDecoder):
    polls = POLL_750R
    long_answers = True


PROTOCOL = Protocol(
    id="proform",
    label="ProForm rower",
    names=("I_RW",),
    service=SERVICE,
    write=WRITE,
    notify=(NOTIFY,),
    decoder=ProFormDecoder,
    capabilities=BASIC,
    init=INIT_USUAL,
    init_gap_s=0.4,
    poll_s=0.2,
)
SPORT_RL = replace(
    PROTOCOL,
    id="proform_sport_rl",
    label="ProForm Sport RL rower",
    init=INIT_SPORT_RL,
    decoder=ProFormSportRLDecoder,
    auto=False,
)
ROWER_750R = replace(
    PROTOCOL,
    id="proform_750r",
    label="ProForm 750R rower",
    init=INIT_750R,
    decoder=ProForm750RDecoder,
    auto=False,
)
PFRW48120 = replace(
    PROTOCOL,
    id="proform_pfrw48120",
    label="ProForm Sport RL rower (PFRW48120)",
    init=INIT_PFRW48120,
    init_gap_s=0.1,
    decoder=ProForm750RDecoder,
    auto=False,
)

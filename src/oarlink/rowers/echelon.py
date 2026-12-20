# SPDX-License-Identifier: GPL-3.0-only
"""Echelon rowers: "ECH-ROW...", "ROWSPORT...", "ROW-7S-...", "ROW-S...".

Ported from qdomyos-zwift (GPL-3.0) src/devices/echelonrower/echelonrower.cpp and
src/devices/echelonconnectsport/echelonunlock.cpp. The challenge and response were found and
written down by Christian Emerson (@christianbemerson), as qdomyos-zwift credits him.

Service 0bf669f1-45f2-11e7-9598-0800200c9a66: write ...f2, notify ...f3 and ...f4. Start-up frames,
then a poll every 2 s (F0 A0 01 <counter> <sum>).

Newer firmware first sends a challenge, F0 E0 and five bytes. Read as hexadecimal digits, the
decimal digits at the start of bytes 4+2 make a, of 3+5 make b, of 6 make c; the answer is
(a x b) mod c as two BCD digits in F0 E0 00 00 <answer> 00 00 <sum>, and half a second later the
activation F0 B0 01 01 A2. The rower then sends its records.

Records: 21 bytes from F0 (they may come in two parts): elapsed seconds [3:5], stroke rate [11],
pace per 500 m in seconds [13:15] (big endian); F0 D2, 5 bytes: resistance [3]. Power follows
from resistance and stroke rate through qdomyos-zwift's table.
"""

from __future__ import annotations

from ..metrics import Counter, Live, Sample
from . import BASIC, Decoder, Energy, Message, Odometer, Protocol, StrokeCounter

SERVICE = "0bf669f1-45f2-11e7-9598-0800200c9a66"
WRITE = "0bf669f2-45f2-11e7-9598-0800200c9a66"
NOTIFY = ("0bf669f3-45f2-11e7-9598-0800200c9a66", "0bf669f4-45f2-11e7-9598-0800200c9a66")

INIT_1 = bytes([0xF0, 0xA1, 0x00, 0x91])
INIT_2 = bytes([0xF0, 0xA3, 0x00, 0x93])
INIT_3 = bytes([0xF0, 0xB0, 0x01, 0x01, 0xA2])
INIT = (INIT_1, INIT_1, INIT_1, INIT_1, INIT_2, INIT_1, INIT_3)
ACTIVATION = bytes.fromhex("f0b00101a2")
ACTIVATION_DELAY_S = 0.5

# watts by resistance level (0-32) and stroke rate in steps of 5 (0, 5, ... 55)
_E = 0.0
WATTS = (
    (_E, _E, 30.0, 62.0, 88.0, 108.0, 119.0, 128.0, 141.0, 153.0, 162.0, 174.0),
    (_E, _E, 30.0, 62.0, 88.0, 108.0, 119.0, 128.0, 141.0, 153.0, 162.0, 174.0),
    (_E, _E, 31.0, 64.0, 90.0, 113.0, 123.0, 133.0, 144.0, 155.0, 164.0, 176.0),
    (_E, _E, 31.5, 65.0, 93.0, 117.0, 129.0, 137.0, 148.0, 158.0, 167.0, 180.0),
    (_E, _E, 32.0, 66.0, 96.0, 122.0, 134.0, 143.0, 153.0, 161.0, 169.0, 182.0),
    (_E, _E, 32.5, 67.0, 98.0, 127.0, 138.0, 151.0, 161.0, 168.0, 170.0, 184.0),
    (_E, _E, 33.0, 68.0, 103.0, 133.0, 145.0, 157.0, 167.0, 172.0, 174.0, 188.0),
    (_E, _E, 33.5, 69.0, 105.0, 136.0, 151.0, 160.0, 174.0, 179.0, 180.0, 193.0),
    (_E, _E, 34.0, 70.0, 107.0, 140.0, 159.0, 164.0, 177.0, 184.0, 186.0, 198.0),
    (_E, _E, 34.5, 71.0, 110.0, 144.0, 164.0, 168.0, 182.0, 188.0, 190.0, 205.0),
    (_E, _E, 35.0, 72.0, 113.0, 148.0, 169.0, 178.0, 194.0, 202.0, 209.0, 220.0),
    (_E, _E, 35.5, 73.5, 117.0, 155.0, 174.0, 185.0, 199.0, 209.0, 217.0, 227.0),
    (_E, _E, 36.0, 75.0, 120.0, 158.0, 179.0, 188.0, 205.0, 217.0, 225.0, 234.0),
    (_E, _E, 37.0, 76.5, 122.0, 162.0, 186.0, 202.0, 216.0, 225.0, 231.0, 243.0),
    (_E, _E, 38.0, 77.0, 124.0, 165.0, 189.0, 217.0, 224.0, 232.0, 240.0, 254.0),
    (_E, _E, 38.5, 78.0, 128.0, 168.0, 201.0, 221.0, 231.0, 243.0, 249.0, 262.0),
    (_E, _E, 39.5, 79.0, 132.0, 175.0, 208.0, 228.0, 239.0, 251.0, 261.0, 272.0),
    (_E, _E, 40.5, 80.5, 138.0, 180.0, 219.0, 234.0, 246.0, 259.0, 271.0, 281.0),
    (_E, _E, 41.0, 82.0, 145.0, 187.0, 229.0, 246.0, 252.0, 264.0, 278.0, 291.0),
    (_E, _E, 41.5, 85.0, 148.0, 202.0, 239.0, 253.0, 261.0, 270.0, 284.0, 299.0),
    (_E, _E, 42.0, 87.0, 153.0, 205.0, 249.0, 259.0, 266.0, 278.0, 291.0, 310.0),
    (_E, _E, 47.0, 92.0, 160.0, 208.0, 255.0, 266.0, 272.0, 283.0, 296.0, 315.0),
    (_E, _E, 48.0, 95.0, 168.0, 215.0, 269.0, 276.0, 282.0, 298.0, 307.0, 325.0),
    (_E, _E, 51.0, 100.0, 173.0, 218.0, 279.0, 283.0, 290.0, 305.0, 320.0, 341.0),
    (_E, _E, 56.0, 102.0, 177.0, 228.0, 289.0, 294.0, 301.0, 317.0, 330.0, 351.0),
    (_E, _E, 59.0, 108.0, 184.0, 236.0, 298.0, 303.0, 312.0, 323.0, 337.0, 367.0),
    (_E, _E, 61.0, 115.0, 188.0, 238.0, 309.0, 317.0, 325.0, 339.0, 353.0, 380.0),
    (_E, _E, 63.0, 125.0, 193.0, 248.0, 319.0, 329.0, 338.0, 347.0, 364.0, 389.0),
    (_E, _E, 70.0, 132.0, 196.0, 256.0, 324.0, 340.0, 351.0, 375.0, 389.0, 408.0),
    (_E, _E, 75.0, 136.0, 208.0, 258.0, 329.0, 350.0, 360.0, 382.0, 402.0, 421.0),
    (_E, _E, 82.0, 142.0, 213.0, 262.0, 335.0, 357.0, 367.0, 396.0, 414.0, 431.0),
    (_E, _E, 86.0, 152.0, 216.0, 266.0, 339.0, 362.0, 372.0, 415.0, 430.0, 445.0),
    (_E, _E, 90.0, 158.0, 223.0, 268.0, 344.0, 368.0, 399.0, 430.0, 444.0, 460.0),
)


def watts(resistance: float, rate: float) -> float:
    """qdomyos-zwift's wattsFromResistance (truncating to whole watts, as it returns uint16)."""
    if rate <= 0:
        return 0.0
    level = min(max(int(resistance), 0), len(WATTS) - 1)
    row = WATTS[level]
    step = int(rate / 5.0)
    if step >= 11:
        return float(int(rate / 55.0 * row[-1]))
    base = row[step]
    return float(int((row[step + 1] - base) / 5.0 * (int(rate) % 5) + base))


def _decimal_prefix(*values: int) -> int | None:
    digits = ""
    for ch in "".join(f"{v:02x}" for v in values):
        if not ch.isdigit():
            break
        digits += ch
    return int(digits) if digits else None


def unlock_response(challenge: bytes) -> bytes | None:
    """The answer to F0 E0 <5 bytes> <sum>, or None if it isn't one that can be answered."""
    if len(challenge) != 8 or challenge[0] != 0xF0 or challenge[1] != 0xE0:
        return None
    a = _decimal_prefix(challenge[4], challenge[2])
    b = _decimal_prefix(challenge[3], challenge[5])
    c = _decimal_prefix(challenge[6])
    if a is None or b is None or c is None or c == 0:
        return None
    value = (a * b) % c
    if not 0 <= value <= 99:
        return None
    response = bytearray.fromhex("f0e00000000000")
    response[4] = (value // 10) << 4 | value % 10
    response.append(sum(response) & 0xFF)
    return bytes(response)


class EchelonDecoder(Decoder):
    def __init__(self) -> None:
        self.counter = 1
        self.pending: list[tuple[float, bytes]] = []  # (when, frame)
        self.answered = False
        self.part = b""
        self.resistance = 0.0
        self.odometer = Odometer()
        self.strokes = StrokeCounter()
        self.energy = Energy()

    def poll(self) -> list[bytes]:
        frame = bytearray([0xF0, 0xA0, 0x01, self.counter])
        frame.append(sum(frame) & 0xFF)
        self.counter = self.counter + 1 if self.counter < 255 else 1
        return [bytes(frame)]

    def due(self, now: float) -> list[bytes]:
        ready = [frame for when, frame in self.pending if when <= now]
        self.pending = [(when, frame) for when, frame in self.pending if when > now]
        return ready

    def feed(self, char: str, data: bytes, time: float) -> list[Message]:
        if len(data) == 8 and data[:2] == b"\xf0\xe0":
            if not self.answered:
                response = unlock_response(data)
                if response is not None:
                    self.answered = True
                    self.pending += [(time, response), (time + ACTIVATION_DELAY_S, ACTIVATION)]
            return []
        if self.part and len(self.part) + len(data) == 21 and self.part[0] == 0xF0:
            packet, self.part = self.part + data, b""
        else:
            packet = self.part = data
        if len(packet) == 5 and packet[:2] == b"\xf0\xd2":
            self.resistance = float(packet[3])
            return []
        if len(packet) != 21:
            return []
        self.part = b""
        rate = float(packet[11])
        pace = int.from_bytes(packet[13:15], "big")
        rowing = rate > 0 and pace > 0
        pace_s = float(pace) if rowing else 0.0
        speed = 500 / pace_s if pace_s else 0.0
        power = watts(self.resistance, rate)
        return [
            Sample(
                time,
                counters={
                    Counter.ELAPSED_S: float(int.from_bytes(packet[3:5], "big")),
                    Counter.DISTANCE_M: self.odometer.add(speed, time),
                    Counter.STROKES: self.strokes.add(rate, time),
                    Counter.ENERGY_KCAL: self.energy.add(power, rowing, time),
                },
                live={Live.STROKE_RATE_SPM: rate, Live.PACE_S_PER_500M: pace_s, Live.POWER_W: power},
            )
        ]


PROTOCOL = Protocol(
    id="echelon",
    label="Echelon rower",
    names=("ECH-ROW", "ROWSPORT", "ROW-7S-", "ROW-S"),
    service=SERVICE,
    write=WRITE,
    notify=NOTIFY,
    decoder=EchelonDecoder,
    capabilities=BASIC,
    init=INIT,
    poll_s=2.0,
)

# SPDX-License-Identifier: GPL-3.0-only
"""SmartRow pulley BLE protocol: UUIDs, packet decoding, the V3 KEYLOCK handshake.

The pulley has one custom service (0x1234) with a write characteristic (0x1235) and a
notify characteristic (0x1236). Notifications are 17-byte ASCII records: byte 0 is the
record type, bytes 1-5 the distance in metres, bytes 14-15 a hex checksum, byte 16 a CR.

Ported from SmartRowBridge (madooroy/SmartRowBridge, smartrow_bridge/protocol.py,
GPL-3.0): the record layout, checksum, stop marker, elapsed-time format, average fields,
drive flag and force curve were worked out there from captures of a V3.10 pulley. That
module credits qdomyos-zwift by Roberto Viola (GPL-3.0,
src/devices/smartrowrower/smartrowrower.cpp) for the service and characteristic IDs, the
init command, the record layout and the V3 handshake; keylock_response() is a port of its
calculateSmartRowV3ChallengeResponse().

New here: `SmartRowDecoder` turns the records into Oarlink's Samples and StrokeEvents.
Nothing in this module changes raw bytes that are forwarded to the SmartRow app.
"""

from __future__ import annotations

from ..metrics import Average, Capabilities, Counter, Live, Sample, StrokeEvent, StrokePhase

SERVICE_UUID = "00001234-0000-1000-8000-00805f9b34fb"
WRITE_CHAR_UUID = "00001235-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR_UUID = "00001236-0000-1000-8000-00805f9b34fb"
SERVICE_UUID_16 = 0x1234

INIT_COMMAND = bytes([0x24, 0x0D, 0x56, 0x40, 0x0D])  # "$\rV@\r"
POLL_COMMAND = b"$"
KEYLOCK_RETRY = b"#"
CHALLENGE_REQUEST = b"#"  # V3: ask for a KEYLOCK challenge after the version reply

PACKET_LENGTH = 17
PACKET_TYPES = frozenset(b"abcdefxyz")

# Force curve: a stroke arrives as records 'x', 'y', 'z', whose bytes 6-13 hold 8 samples
# each, catch to finish. A sample is (code - '!') x 16 N. The 'b' record after the 'z'
# belongs to the same stroke and carries its work.
FORCE_UNIT_N = 16
FORCE_SAMPLES = 24

# Drive flag (V3 only): bit 0x10 of byte 3 (a distance digit whose high nibble
# decode_packet() drops) is set while the handle is loaded and clears at the finish.
# Without it (David's pulley sends plain digits) the force curve still says when the drive ended: its
# first record, 'x', comes as the flag goes off (median 0.00 s, spread 0.04 s, 43 strokes of a V3 capture)
# and, on 22 Dec 2026, 0.56 s after legs flat on the seat pod with a spread of 0.06 s (213 strokes, two
# rows, the same in both; the records come every 0.1 s). The finish itself is a little earlier: with a
# phone on the handle (23 Dec 2026, 187 strokes) the hands stopped 0.13 s before the 'x' came, the same
# in both rows and by both of the phone's routes, with a spread of 0.03 s.
FINISH_BEFORE_X_S = 0.13
FLAG_BYTE = 3
FLAG_BIT = 0x10


def is_v3_version_reply(notification: bytes) -> bool:
    """The init command is answered with e.g. "SmartRow 'V3.10'"; V3 needs the KEYLOCK handshake."""
    return b"V3." in notification


def is_power_handle_reply(notification: bytes) -> bool:
    """SmartRow's Power Handle has the pulley's service but another start: "SR-HANDLE V8.05"."""
    return b"SR-HANDLE" in notification


def _atoi(raw: bytes) -> int:
    """C atoi(): skip leading whitespace, optional sign, then leading digits."""
    s = raw.decode("ascii", "replace").lstrip()
    sign = 1
    if s[:1] in ("+", "-"):
        sign = -1 if s[0] == "-" else 1
        s = s[1:]
    digits = ""
    for ch in s:
        if not ch.isdigit():
            break
        digits += ch
    return sign * int(digits) if digits else 0


def decode_packet(packet: bytes) -> bytes:
    """Undo the V3 obfuscation of the distance digits (bytes 1-5). Identity for plain ASCII digits."""
    if len(packet) != PACKET_LENGTH or packet[0] not in PACKET_TYPES:
        return packet
    decoded = bytearray(packet)
    for i in range(1, 6):
        decoded[i] = (packet[i] & 0x0F) | 0x30
    return bytes(decoded)


def checksum_ok(packet: bytes) -> bool:
    """Bytes 14-15 are the hex of sum(raw bytes 0..13) & 0xFF."""
    try:
        return int(packet[14:16], 16) == sum(packet[:14]) & 0xFF
    except ValueError:
        return False


def keylock_response(notification: bytes) -> bytes:
    """Answer a V3 "KEYLOCK=..." challenge; returns b"#" to ask for a new one."""
    challenge = notification.strip()
    idx = challenge.find(b"KEYLOCK=")
    if idx >= 0:
        challenge = challenge[idx:]
    if len(challenge) < 16:
        return KEYLOCK_RETRY
    key = challenge[:14]
    if f"{sum(key) & 0xFF:02X}".encode() != challenge[14:16].upper():
        return KEYLOCK_RETRY
    try:
        seed = int(challenge[10:14], 16)
    except ValueError:
        return KEYLOCK_RETRY
    response = (seed * 17923) // 256
    return b"\r" + f"{response & 0xFFFF:04x}".encode() + b"\r"


def drive_flag(packet: bytes) -> bool | None:
    """The drive flag from a raw record, or None when the record cannot carry it (pre-V3 digits)."""
    if len(packet) != PACKET_LENGTH:
        return None
    b = packet[FLAG_BYTE]
    if b & 0xE0 != 0x40:
        return None
    return bool(b & FLAG_BIT)


def decode_force(payload: bytes) -> list[int]:
    """Force samples (N) from the 8 data bytes of an x/y/z record."""
    return [max(0, c - 0x21) * FORCE_UNIT_N for c in payload]


CAPABILITIES = Capabilities(
    counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S}),
    live=frozenset({Live.STROKE_RATE_SPM, Live.PACE_S_PER_500M, Live.POWER_W, Live.STROKE_LENGTH_CM}),
    averages=frozenset({Average.AVG_POWER_W, Average.AVG_PACE_S_PER_500M}),
    stroke_phases=True,
    force_curve=True,
    # Fixed-width ASCII fields: 5 distance digits, 4 stroke digits, 3 minute digits.
    wraps={Counter.DISTANCE_M: 100_000, Counter.STROKES: 10_000, Counter.ELAPSED_S: 1000 * 60},
    # Records come every 0.09-0.12 s.
    max_step={Counter.DISTANCE_M: 20, Counter.STROKES: 3, Counter.ELAPSED_S: 10},
)


class SmartRowDecoder:
    """Turns pulley notifications into Samples and StrokeEvents."""

    def __init__(self) -> None:
        self.v3 = False
        self.bad_checksums = 0
        self.stopped = False  # the pulley's own "not rowing" marker; informational only
        self._flag_on = False
        self._curve_parts: list[list[int]] = []
        self._pending_curve: list[int] | None = None
        self._finish_t: float | None = None  # when the 'x' came, from a pulley without the drive flag

    def feed(self, packet: bytes, time: float) -> list[Sample | StrokeEvent]:
        if b"KEYLOCK" in packet:
            self.v3 = True
            return []
        if len(packet) != PACKET_LENGTH or packet[0] not in PACKET_TYPES:
            return []
        if not checksum_ok(packet):
            self.bad_checksums += 1
            return []
        events: list[StrokeEvent] = []
        flag = drive_flag(packet)
        if flag is not None and flag != self._flag_on:
            self._flag_on = flag
            events.append(StrokeEvent(time, StrokePhase.DRIVE_START if flag else StrokePhase.RECOVERY_START))

        p = decode_packet(packet)
        counters: dict[Counter, float] = {Counter.DISTANCE_M: _atoi(p[1:6])}
        live: dict[Live, float] = {}
        averages: dict[Average, float] = {}
        kind = chr(p[0])
        if kind == "a":
            # "00159": minutes [6:9], seconds [9:11]
            counters[Counter.ELAPSED_S] = _atoi(p[6:9]) * 60 + _atoi(p[9:11])
        elif kind == "b":
            # " 2630108": work 263.0 J [6:11], stroke length 108 cm [11:14]
            live[Live.STROKE_LENGTH_CM] = _atoi(p[11:14])
            if self._pending_curve is not None:
                curve, self._pending_curve = self._pending_curve, None
                if any(curve):
                    events.append(
                        StrokeEvent(
                            time,
                            StrokePhase.STROKE_COMPLETE,
                            force_curve_n=tuple(curve),
                            work_j=_atoi(p[6:11]) / 10.0,
                            finish_t=self._finish_t,
                        )
                    )
        elif kind == "c":
            # " 45  358": instantaneous W [6:9], session average W x10 [9:14]
            live[Live.POWER_W] = _atoi(p[6:9])
            averages[Average.AVG_POWER_W] = _atoi(p[9:14]) / 10
        elif kind == "d":
            live[Live.STROKE_RATE_SPM] = _atoi(p[6:9]) / 10.0
            counters[Counter.STROKES] = _atoi(p[9:13])
        elif kind == "e":
            # "318335": split 3:18 [6:9], average split 3:35 [9:12]
            live[Live.PACE_S_PER_500M] = _atoi(p[6:7]) * 60 + _atoi(p[7:9])
            averages[Average.AVG_PACE_S_PER_500M] = _atoi(p[9:10]) * 60 + _atoi(p[10:12])
        elif kind == "f":
            # "---00 1720" while rowing, "---00!--15" once the flywheel stops
            self.stopped = p[11:12] == b"!"
        elif kind == "x":
            self._curve_parts = [decode_force(p[6:14])]  # a repeated 'x' starts over
            self._finish_t = time - FINISH_BEFORE_X_S if flag is None else None
        elif kind in "yz" and len(self._curve_parts) == "xyz".index(kind):
            self._curve_parts.append(decode_force(p[6:14]))
            if kind == "z":
                self._pending_curve = [f for part in self._curve_parts for f in part]
                self._curve_parts = []
        # The stroke event goes after the sample, so the session sees the stroke's numbers first.
        sample = Sample(time=time, counters=counters, live=live, averages=averages)
        before = [e for e in events if e.phase is not StrokePhase.STROKE_COMPLETE]
        after = [e for e in events if e.phase is StrokePhase.STROKE_COMPLETE]
        return [*before, sample, *after]

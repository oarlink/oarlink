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

# Power and pace. The pulley's power is a stroke's work x the stroke rate / 60, and its pace follows from
# that power (Concept2's relation, whole seconds, rounded down). There is no rate before the second catch,
# so it says 0 until after the second pull. And which stroke it is about differs (2 Jan 2027):
# - a V2.00 gives the stroke that has just ended (394 strokes on 23 Dec 2026, and 6 of 6 in
#   tests/data/smartrow_no_flags_2026-12-22.csv);
# - a V3.10 gives the one before it (42 of 42 strokes in tests/data/smartrow_sniff2.log, within 1.1 W,
#   where the stroke that has just ended is 10 W off). SmartRowBridge found this first (commit e7fc29e, 24
#   Oct 2026), and saw it in the SmartRow app's CSV export too. Known from one pulley: that all V3 pulleys
#   do this is an assumption.
# So for a V3 both are worked out here, from the stroke's own work, and for either at the second catch.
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

        self._work_j: float | None = None  # of the last stroke that ended
        self._rate: float = 0.0
        self._strokes = 0
        self._own_power: float | None = None  # worked out here (see "Power and pace" above)
        self._wants_rate = False  # a stroke has ended, and no stroke rate is known yet
        self._gives_power = False  # the pulley has sent a power of its own

    def _work_out(self, live: dict[Live, float]) -> None:
        """The power and pace of the stroke that ended last, in `live` where they replace the pulley's."""
        if self._work_j is None:
            return
        self._wants_rate = not self._rate
        if self._rate:
            self._own_power = self._work_j * self._rate / 60.0
            self._use_own(live, power=True, pace=True)

    def _use_own(self, live: dict[Live, float], power: bool = False, pace: bool = False) -> None:
        watts = self._own_power
        if watts is None or (self._gives_power and not self.v3):
            return
        if power:
            live[Live.POWER_W] = round(watts)
        if pace:
            live[Live.PACE_S_PER_500M] = int(500 * (2.8 / watts) ** (1 / 3)) if watts > 0 else 0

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
        if flag is not None:
            self.v3 = True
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
            work_j = _atoi(p[6:11]) / 10.0
            if self._pending_curve is not None or work_j != self._work_j:  # another stroke has ended
                self._work_j = work_j
                self._work_out(live)
            if self._pending_curve is not None:
                curve, self._pending_curve = self._pending_curve, None
                if any(curve):
                    events.append(
                        StrokeEvent(
                            time,
                            StrokePhase.STROKE_COMPLETE,
                            force_curve_n=tuple(curve),
                            work_j=work_j,
                            finish_t=self._finish_t,
                        )
                    )
        elif kind == "c":
            # " 45  358": instantaneous W [6:9], session average W x10 [9:14]
            live[Live.POWER_W] = _atoi(p[6:9])
            averages[Average.AVG_POWER_W] = _atoi(p[9:14]) / 10
            self._gives_power = self._gives_power or live[Live.POWER_W] > 0
            self._use_own(live, power=True)
        elif kind == "d":
            live[Live.STROKE_RATE_SPM] = _atoi(p[6:9]) / 10.0
            counters[Counter.STROKES] = strokes = _atoi(p[9:13])
            self._rate = live[Live.STROKE_RATE_SPM]
            if strokes < self._strokes:  # the pulley counts from 0 again: another row
                self._work_j = self._own_power = None
                self._wants_rate = self._gives_power = False
            self._strokes = strokes
            if self._wants_rate:
                self._work_out(live)
        elif kind == "e":
            # "318335": split 3:18 [6:9], average split 3:35 [9:12]
            live[Live.PACE_S_PER_500M] = _atoi(p[6:7]) * 60 + _atoi(p[7:9])
            averages[Average.AVG_PACE_S_PER_500M] = _atoi(p[9:10]) * 60 + _atoi(p[10:12])
            self._use_own(live, pace=True)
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

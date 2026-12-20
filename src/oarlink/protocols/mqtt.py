# SPDX-License-Identifier: GPL-3.0-only
"""The few MQTT 3.1.1 packets a publisher needs: CONNECT, CONNACK, PUBLISH (QoS 0),
PINGREQ and DISCONNECT. Written from the OASIS MQTT 3.1.1 standard; no library, so the
output needs nothing beyond Python and a broken broker cannot pull in anything else.

What goes out (the metrics as JSON) follows Open Rowing Monitor's mqtt.js (GPL-3.0) in
spirit; the fields are Oarlink's own (see metrics_json).
"""

from __future__ import annotations

import json
import time
from typing import Any

from ..metrics import Metrics

CONNECT, CONNACK, PUBLISH, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 12, 13, 14
_CONNECT_CLEAN = 0x02
_CONNECT_WILL = 0x04
_CONNECT_WILL_RETAIN = 0x20
_CONNECT_PASSWORD = 0x40
_CONNECT_USERNAME = 0x80

CONNACK_ERRORS = {
    1: "unacceptable protocol version",
    2: "client identifier rejected",
    3: "server unavailable",
    4: "bad user name or password",
    5: "not authorised",
}


class MqttError(Exception):
    pass


def _length(n: int) -> bytes:
    """The remaining length, 7 bits a byte."""
    if n > 268_435_455:
        raise MqttError("packet too large")
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _string(text: str | bytes) -> bytes:
    data = text.encode("utf-8") if isinstance(text, str) else text
    if len(data) > 0xFFFF:
        raise MqttError("string too long")
    return len(data).to_bytes(2, "big") + data


def _packet(kind: int, flags: int, body: bytes) -> bytes:
    return bytes([kind << 4 | flags]) + _length(len(body)) + body


def connect(
    client_id: str,
    keepalive_s: int = 60,
    username: str = "",
    password: str = "",
    will: tuple[str, bytes] | None = None,
) -> bytes:
    """CONNECT with a clean session; the will (topic, message) is retained."""
    flags = _CONNECT_CLEAN
    payload = _string(client_id)
    if will is not None:
        flags |= _CONNECT_WILL | _CONNECT_WILL_RETAIN
        payload += _string(will[0]) + _string(will[1])
    if username:
        flags |= _CONNECT_USERNAME
        payload += _string(username)
        if password:
            flags |= _CONNECT_PASSWORD
            payload += _string(password)
    header = _string("MQTT") + bytes([4, flags]) + keepalive_s.to_bytes(2, "big")
    return _packet(CONNECT, 0, header + payload)


def publish(topic: str, message: bytes, retain: bool = False) -> bytes:
    """PUBLISH at QoS 0: no packet id, no acknowledgement."""
    if not topic or "+" in topic or "#" in topic:
        raise MqttError(f"not a topic to publish to: {topic!r}")
    return _packet(PUBLISH, 1 if retain else 0, _string(topic) + message)


def pingreq() -> bytes:
    return _packet(PINGREQ, 0, b"")


def disconnect() -> bytes:
    return _packet(DISCONNECT, 0, b"")


def check_connack(packet: bytes) -> None:
    """Raise MqttError unless `packet` (4 bytes) accepts the connection."""
    if len(packet) != 4 or packet[0] != CONNACK << 4 or packet[1] != 2:
        raise MqttError(f"no CONNACK from the broker: {packet.hex()}")
    code = packet[3]
    if code:
        raise MqttError(f"broker refused: {CONNACK_ERRORS.get(code, f'code {code}')}")


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


def metrics_json(m: Metrics, wall_clock: float | None = None) -> bytes:
    """The state as JSON. Values the source does not deliver are null, not 0."""
    data: dict[str, Any] = {
        "timestamp": round(time.time() if wall_clock is None else wall_clock, 3),
        "state": m.state.value,
        "moving": m.moving,
        "strokes": m.strokes,
        "distance_m": round(m.distance_m, 1),
        "elapsed_s": round(m.elapsed_s, 1),
        "energy_kcal": round(m.energy_kcal, 1),
        "stroke_rate_spm": _round(m.stroke_rate_spm, 1),
        "pace_s_per_500m": _round(m.pace_s_per_500m, 1),
        "power_w": _round(m.power_w, 0),
        "stroke_length_cm": _round(m.stroke_length_cm, 0),
        "avg_power_w": _round(m.avg_power_w, 0),
        "avg_pace_s_per_500m": _round(m.avg_pace_s_per_500m, 1),
        "heart_rate_bpm": m.heart_rate_bpm,
        "heart_rate_source": m.heart_rate_source,
    }
    return json.dumps(data, separators=(",", ":")).encode()

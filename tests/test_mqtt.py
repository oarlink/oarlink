"""MQTT: the packets, and the output against a small broker in the test."""

import asyncio
import json

import pytest

from oarlink.metrics import Capabilities, Live, Metrics, SessionState
from oarlink.outputs.mqtt import MqttOutput
from oarlink.protocols import mqtt

CAPS = Capabilities(live=frozenset({Live.POWER_W}))


def metrics(t, strokes, state=SessionState.ROWING, distance=None):
    return Metrics(
        time=t,
        state=state,
        capabilities=CAPS,
        strokes=strokes,
        distance_m=10.0 * strokes if distance is None else distance,
        power_w=140.0,
        heart_rate_bpm=131,
        heart_rate_source="ant_strap",
    )


def test_connect_packet():
    packet = mqtt.connect("rc", 60, "user", "secret", will=("oarlink/status", b"offline"))
    assert packet[0] == 0x10
    body = packet[2:]
    assert packet[1] == len(body)
    assert body[:7] == b"\x00\x04MQTT\x04"
    assert body[7] == 0x02 | 0x04 | 0x20 | 0x40 | 0x80  # clean, will, will retained, password, user
    assert body[8:10] == (60).to_bytes(2, "big")
    assert body[10:] == (
        b"\x00\x02rc" + b"\x00\x0eoarlink/status" + b"\x00\x07offline" + b"\x00\x04user" + b"\x00\x06secret"
    )
    assert mqtt.connect("rc")[9] == 0x02  # no will, no user name


def test_publish_and_long_lengths():
    assert mqtt.publish("a/b", b"hi") == b"\x30\x07\x00\x03a/bhi"
    assert mqtt.publish("a", b"x", retain=True)[0] == 0x31
    long = mqtt.publish("t", bytes(200))
    assert long[1:3] == bytes([203 % 128 | 0x80, 1])  # 203 in two bytes
    with pytest.raises(mqtt.MqttError):
        mqtt.publish("a/#", b"")


def test_connack():
    mqtt.check_connack(bytes([0x20, 2, 0, 0]))
    with pytest.raises(mqtt.MqttError, match="bad user name or password"):
        mqtt.check_connack(bytes([0x20, 2, 0, 4]))
    with pytest.raises(mqtt.MqttError):
        mqtt.check_connack(bytes([0x30, 2, 0, 0]))


def test_metrics_json_leaves_out_what_the_source_lacks():
    data = json.loads(mqtt.metrics_json(metrics(1.0, 12), wall_clock=1_765_000_000.0))
    assert data["strokes"] == 12 and data["distance_m"] == 120.0 and data["power_w"] == 140
    assert data["state"] == "rowing" and data["moving"] is True
    assert data["stroke_rate_spm"] is None and data["heart_rate_bpm"] == 131
    assert data["timestamp"] == 1_765_000_000.0


class Broker:
    """Accepts one client, answers CONNECT, and keeps what it publishes."""

    def __init__(self, refuse=0):
        self.refuse = refuse
        self.connects = []
        self.published = []
        self.got = asyncio.Event()

    async def handle(self, reader, writer):
        try:
            while True:
                head = await reader.readexactly(1)
                length, shift = 0, 0
                while True:
                    b = (await reader.readexactly(1))[0]
                    length |= (b & 0x7F) << shift
                    shift += 7
                    if not b & 0x80:
                        break
                body = await reader.readexactly(length)
                kind = head[0] >> 4
                if kind == mqtt.CONNECT:
                    self.connects.append(body)
                    writer.write(bytes([0x20, 2, 0, self.refuse]))
                    await writer.drain()
                elif kind == mqtt.PUBLISH:
                    n = int.from_bytes(body[:2], "big")
                    self.published.append((body[2 : 2 + n].decode(), body[2 + n :], bool(head[0] & 1)))
                    self.got.set()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


async def run_output(refuse=0, batteries=None):
    broker = Broker(refuse)
    server = await asyncio.start_server(broker.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    out = MqttOutput("127.0.0.1", port, topic="garage/rower/", idle_publish_s=0.2, retry_s=0.1)
    out.batteries = batteries
    out.update(metrics(1.0, 0, SessionState.WAITING))
    await out.start()
    await asyncio.sleep(0.15)
    out.update(metrics(2.0, 1))
    out.update(metrics(2.1, 1))  # nothing new: waits for the next stroke or the idle time
    await asyncio.sleep(0.05)
    out.update(metrics(3.0, 2))
    await asyncio.sleep(0.05)
    status = out.status()
    await out.stop()
    await asyncio.sleep(0.05)
    server.close()
    await server.wait_closed()
    return broker, status


def test_the_output_publishes_strokes_and_state():
    broker, status = asyncio.run(run_output())
    assert status == {"broker": f"127.0.0.1:{status['broker'].split(':')[1]}", "connected": True}
    assert len(broker.connects) == 1
    topics = [t for t, _m, _r in broker.published]
    assert topics[0] == "garage/rower/status" and broker.published[0][1:] == (b"online", True)
    assert topics[-1] == "garage/rower/status" and broker.published[-1][1:] == (b"offline", True)
    strokes = [json.loads(m)["strokes"] for t, m, _r in broker.published if t == "garage/rower/metrics"]
    assert strokes[:3] == [0, 1, 2]


def test_a_refusing_broker_is_reported_and_retried():
    broker, status = asyncio.run(run_output(refuse=5))
    assert status["connected"] is False and status["error"] == "broker refused: not authorised"
    assert len(broker.connects) >= 2
    assert not broker.published


def test_the_batteries_are_published_retained_when_they_change():
    known = [{"name": "Polar H10", "percent": 15, "status": None, "level": "low"}]
    broker, _status = asyncio.run(run_output(batteries=lambda: known))
    sent = [(json.loads(m), r) for t, m, r in broker.published if t == "garage/rower/batteries"]
    assert sent == [(known, True)]  # once: it didn't change

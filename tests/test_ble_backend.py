"""One radio for the apps and the sources (sources/ble_backend.py, open point 14 step 2): the apps'
Bumble device finds a rower, connects to it and reads it, while an app is connected to it."""

from __future__ import annotations

import asyncio
from typing import Any

from oarlink.metrics import Capabilities, Counter, Live, Metrics, SessionState
from oarlink.protocols import ftms
from oarlink.sources import ble_backend
from oarlink.sources.ble_backend import _Seen, _uuid_bytes

FTMS = f"0000{ftms.SERVICE_UUID_16:04x}-0000-1000-8000-00805f9b34fb"
ROWER_DATA = f"0000{ftms.ROWER_DATA_UUID_16:04x}-0000-1000-8000-00805f9b34fb"


def metrics(**kw: Any) -> Metrics:
    caps = Capabilities(
        counters=frozenset({Counter.DISTANCE_M, Counter.STROKES, Counter.ELAPSED_S}),
        live=frozenset({Live.POWER_W, Live.PACE_S_PER_500M, Live.STROKE_RATE_SPM}),
    )
    return Metrics(time=1.0, state=SessionState.ROWING, capabilities=caps, **kw)


def test_advertisements_read_as_bleak_reads_them() -> None:
    seen = _Seen()
    seen.add([(0x01, b"\x06"), (0x03, bytes([0x26, 0x18, 0x0D, 0x18]))])
    seen.add([(0x09, b"WRX700"), (0xFF, bytes([0x4C, 0x00, 1, 2])), (0x16, bytes([0x0D, 0x18, 7]))])
    assert seen.name == "WRX700" and seen.uuids == [FTMS, "0000180d-0000-1000-8000-00805f9b34fb"]
    assert seen.manufacturer == {0x004C: b"\x01\x02"}
    assert seen.service_data == {"0000180d-0000-1000-8000-00805f9b34fb": b"\x07"}
    u = bytes.fromhex("00112233445566778899aabbccddeeff")[::-1]
    assert _uuid_bytes(u) == "00112233-4455-6677-8899-aabbccddeeff"


async def one_radio() -> dict[str, Any]:
    from bumble import hci
    from bumble.controller import Controller
    from bumble.device import Device, Peer
    from links import SetsLink

    from oarlink.outputs.ble import BleOutput
    from oarlink.outputs.ftms_ble import FtmsPersona
    from oarlink.sources.ble_link import BleLink
    from oarlink.sources.scan import ScanHub

    link = SetsLink()
    # a rower: Oarlink's own FTMS output on a radio of its own
    rc = Controller("rower", link=link)
    rower = BleOutput(
        [FtmsPersona(name="TestRower", address="F1:00:00:00:00:21", interval_s=0.05)],
        hci_source=rc,
        hci_sink=rc,
        use_sets=False,
    )
    await rower.start()
    # the Pi with one radio: the apps' output, its Bumble device shared with the sources
    pc = Controller("pi", link=link)
    pi = BleOutput([FtmsPersona(name="Oarlink")], hci_source=pc, hci_sink=pc, use_sets=False)
    await pi.start()
    ble_backend.share("virtual0", pi)
    out: dict[str, Any] = {}
    try:
        hub = ScanHub("virtual0")
        reader = BleLink("rower", "virtual0", hub, lambda d, a: (a.local_name or "") == "TestRower")
        got: list[bytes] = []

        async def subscribe(client: Any) -> None:
            out["services"] = sorted(s.uuid for s in client.services)
            await client.start_notify(ROWER_DATA, lambda _c, data: got.append(bytes(data)))
            await asyncio.Event().wait()

        task = asyncio.get_running_loop().create_task(reader.run(subscribe))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if reader.connected and "services" in out:
                break
        out["connected"] = reader.connected
        # an app connects to the Pi meanwhile
        ac = Controller("app", link=link)
        app = Device.with_hci("app", hci.Address("F0:00:00:00:00:07"), ac, ac)
        await app.power_on()
        peer = Peer(await app.connect(hci.Address(pi.personas[0].address), timeout=5))
        await peer.discover_services()
        await asyncio.sleep(0.3)
        out["apps_on_pi"] = len(pi.connections())
        out["links_on_pi"] = len(pi.device.connections) if pi.device else 0
        for k in range(4):
            rower.update(metrics(distance_m=10.0 * (k + 1), stroke_rate_spm=24, power_w=150, elapsed_s=k))
            await asyncio.sleep(0.15)
        out["got"] = got
        out["rower_links"] = len(rower.connections())
        task.cancel()
    finally:
        ble_backend.unshare("virtual0")
        await rower.stop()
        await pi.stop()
    return out


def test_the_apps_radio_reads_a_rower_beside_an_app() -> None:
    out = asyncio.run(one_radio())
    assert out["connected"] and FTMS in out["services"]
    assert out["apps_on_pi"] == 1 and out["links_on_pi"] == 2  # the rower link is not an app
    assert out["rower_links"] == 1  # only the Pi reads the rower
    assert out["got"] and ftms.parse_rower_data(out["got"][-1])["power"] == 150

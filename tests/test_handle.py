"""The phone on the handle: samples onto the Pi's clock, saved per session, and the web routes."""

import asyncio
import shutil
from types import SimpleNamespace

import pytest
from weblogin import log_in

from oarlink.handle import HandleSensor, HandleWriter, certificate


def test_browser_samples_go_onto_the_pi_clock_by_the_quickest_batch():
    """The phone's clock is 100 s ahead of the Pi's wall clock; batches take 40 to 300 ms to come.
    The quickest batch sets the offset, so a slow one does not move the samples."""
    h = HandleSensor()
    mono_minus_wall = -1000.0  # the Pi's monotonic clock against its wall clock
    for i, delay in enumerate((0.3, 0.04, 0.25, 0.1)):
        phone_sent = 100.0 + 2000.0 + i  # the phone's clock
        received_wall = 2000.0 + i + delay
        samples = [[phone_sent - 0.2 + k * 0.01, 0.1, 0.2, 0.3] for k in range(20)]
        h.add_browser(phone_sent, samples, received_wall, received_wall + mono_minus_wall)
    rows = h.since(0)
    # the second batch (40 ms) is the quickest: from then on every sample is 40 ms after its phone time
    last = rows[-1]
    phone_t = 100.0 + 2000.0 + 3 - 0.2 + 19 * 0.01
    assert last[1] == pytest.approx(phone_t - 100.0 + 0.04 + mono_minus_wall, abs=1e-6)
    assert last[2:] == (0.1, 0.2, 0.3, "browser")
    assert [r[0] for r in rows] == list(range(1, len(rows) + 1))


def test_samples_sent_twice_are_kept_once_and_bad_ones_skipped():
    h = HandleSensor()
    batch = [[10.0, 0, 0, 0], [10.01, 0, 0, 0], ["x", 0, 0, 0], [10.02, 0, 0]]
    assert h.add_browser(10.05, batch, 20.0, 5.0) == 2
    h.add_browser(10.05, batch, 20.0, 5.0)
    assert len(h.since(0)) == 2


def test_phyphox_samples():
    h = HandleSensor()
    assert h.add_phyphox([0.0, 0.01, 0.02, None], ([1, 2, 3, 4], [0, 0, 0, 0], [0, 0, None, 0]), 50.0) == 2
    rows = h.since(0)
    assert [r[1] for r in rows] == pytest.approx([49.99, 50.0])  # the newest sample "now"
    assert rows[0][5] == "phyphox"
    assert h.status()["samples"] == 2


def test_saved_with_the_session(tmp_path):
    h = HandleSensor()
    h.add_browser(10.0, [[9.9 + k * 0.01, 0.5, -0.25, 1.0] for k in range(10)], 1000.0, 100.0)
    writer = HandleWriter(str(tmp_path), h)
    t0 = h.since(0)[0][1]
    assert writer.update(("2026-12-13T150000", t0)) == 10
    lines = (tmp_path / "2026-12-13T150000.handle.csv").read_text().splitlines()
    assert lines[0] == "t,ax,ay,az,route"
    assert lines[1] == "0.000,0.500,-0.250,1.000,browser"


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_certificate_made_once_per_address(tmp_path):
    made = certificate(tmp_path, "192.0.2.10")
    assert made is not None and made[0].exists()
    stamp = made[0].stat().st_mtime_ns
    assert certificate(tmp_path, "192.0.2.10")[0].stat().st_mtime_ns == stamp
    certificate(tmp_path, "192.0.2.11")
    assert (tmp_path / "address").read_text().startswith("192.0.2.11")


def test_web_routes(tmp_path, monkeypatch):
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    from oarlink import settings as settings_mod
    from oarlink.web import WebServer

    h = HandleSensor()
    server = WebServer(
        status=lambda: {"source": {}, "outputs": {}, "metrics": None},
        settings=settings_mod.Settings(),
        settings_path=tmp_path / "s.toml",
        restart=lambda: None,
        handle=h,
    )
    server.https_url = "https://192.0.2.10:8443/handle"

    async def go():
        async with TestClient(TestServer(server.app)) as client:
            log_in(server, client)
            origin = str(client.make_url("")).rstrip("/")
            page = await client.get("/handle")
            assert page.status == 200 and "Phone on the handle" in await page.text()
            assert (await client.get("/handle.js")).status == 200
            r = await client.post(
                "/api/handle/samples",
                json={"now": 1000.0, "s": [[999.9, 1, 2, 3], [999.91, 1, 2, 3]]},
                headers={"Origin": origin},
            )
            assert (await r.json()) == {"taken": 2, "strokes": 0, "drawing": None}
            st = await (await client.get("/api/handle")).json()
            assert st["enabled"] and st["connected"] and st["url"].endswith("/handle")
            assert st["qr"] is None or st["qr"].startswith("data:image/svg+xml")
            # the Wi-Fi was late, then the router gave another address: the QR code follows
            loaded = []
            context = SimpleNamespace(load_cert_chain=lambda *files: loaded.append(files))
            server._https, server.https_url = (context, 8443, tmp_path), None
            monkeypatch.setattr("oarlink.handle.certificate", lambda _dir, ip: (ip, "key"))
            urls = []
            for ip in ("192.0.2.10", "192.0.2.10", "192.0.2.11", None):
                monkeypatch.setattr("oarlink.handle.own_ip", lambda ip=ip: ip)
                urls.append((await (await client.get("/api/handle")).json())["url"])
            assert urls == [f"https://192.0.2.{n}:8443/handle" for n in (10, 10, 11, 11)]
            assert loaded == [("192.0.2.10", "key"), ("192.0.2.11", "key")]
            bad = await client.post("/api/handle/samples", json={"s": []}, headers={"Origin": origin})
            assert bad.status == 400

    asyncio.run(go())
    assert len(h.since(0)) == 2

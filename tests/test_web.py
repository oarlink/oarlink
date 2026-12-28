import asyncio
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")

from aiohttp.test_utils import TestClient, TestServer
from weblogin import log_in

from oarlink import settings as settings_mod
from oarlink.web import WebServer, hash_pin, valid_pin, verify_pin

PIN = "4321"
HASH = hash_pin(PIN)  # scrypt is slow on purpose: once per test run


def test_pin_hashing():
    assert verify_pin(PIN, HASH) and not verify_pin("1234", HASH)
    assert not verify_pin(PIN, "garbage") and not verify_pin(PIN, "")
    assert valid_pin("123456") and not valid_pin("12a456") and not valid_pin("12345")


def run(scenario, tmp_path, **kw):
    path = tmp_path / "settings.toml"
    if kw.pop("keep", False):
        s = settings_mod.load(path)
    else:
        s = settings_mod.Settings()
        s.web.pin_hash = kw.pop("pin_hash", HASH)
        settings_mod.save(s, path)
    events = {"restarts": 0, "commands": []}

    def restart():
        events["restarts"] += 1

    async def run_command(cmd):
        events["commands"].append(cmd)
        return 0

    clock = kw.pop("clock", None)
    logged_in = kw.pop("logged_in", False)
    updater = kw.pop("updater", None)
    switch_system_updates = kw.pop("switch_system_updates", None)
    peloton_index = kw.pop("peloton_index", None)
    list_radios = kw.pop("list_radios", None)
    known = kw.pop("known", None)
    sessions_dir = kw.pop("sessions_dir", None)
    apply_live = kw.pop("apply_live", None)
    people = kw.pop("people", None)
    if "tweak" in kw:
        kw.pop("tweak")(s)
    server = WebServer(
        status=lambda: {
            "source": {"name": "SmartRow", "connected": True},
            "outputs": {"FTMS": {}},
            "metrics": None,
        },
        settings=s,
        settings_path=path,
        people=people,
        restart=restart,
        run_command=run_command,
        updater=updater,
        switch_system_updates=switch_system_updates,
        peloton_index=peloton_index,
        list_radios=list_radios,
        known=known,
        sessions_dir=sessions_dir,
        apply_live=apply_live,
        **({"clock": clock} if clock else {}),
    )

    async def go():
        async with TestClient(TestServer(server.app)) as client:
            origin = str(client.make_url("")).rstrip("/")
            if logged_in:
                log_in(server, client)
            await scenario(client, origin)
            await asyncio.sleep(0.6)  # actions run after the answer

    asyncio.run(go())
    return server, events, path


def test_status_settings_and_page_headers(tmp_path):
    async def scenario(client, origin):
        r = await client.get("/api/status")
        assert r.status == 200 and (await r.json())["source"]["name"] == "SmartRow"
        page = await client.get("/")
        assert "Content-Security-Policy" in page.headers and page.headers["X-Frame-Options"] == "SAMEORIGIN"
        assert (await client.get("/settings.js")).status == 200
        settings = await (await client.get("/api/settings")).json()
        assert "pin_hash" not in settings["settings"]["web"]

    run(scenario, tmp_path, logged_in=True)


def test_the_tab_icon_is_served_and_linked(tmp_path):
    """A plainer logo for the browser tab, 16 to 32 px (20 Dec 2026)."""

    async def scenario(client, origin):
        svg = await client.get("/favicon.svg")
        assert svg.status == 200 and svg.headers["Content-Type"].startswith("image/svg+xml")
        assert (await client.get("/favicon-32.png")).status == 200
        assert (await client.get("/favicon.ico")).status == 200
        for page in ("/", "/settings"):
            assert 'href="/favicon.svg"' in await (await client.get(page)).text()

    run(scenario, tmp_path, logged_in=True)


def test_the_pages_files_are_packed_and_kept_by_the_browser(tmp_path):
    """28 Dec 2026: every page fetched all of its scripts anew."""

    async def scenario(client, origin):
        r = await client.get("/coach.js", headers={"Accept-Encoding": "gzip"})
        assert r.headers["Content-Encoding"] == "gzip" and r.headers["Cache-Control"] == "no-cache"
        assert int(r.headers["Content-Length"]) < len(await r.read()) / 2
        tag = {"If-None-Match": r.headers["ETag"]}
        again = await client.get("/coach.js", headers=tag)
        assert again.status == 304 and "Content-Security-Policy" in again.headers
        assert (await client.get("/coach.css", headers=tag)).status == 200
        plain = await client.get("/coach.js", headers={"Accept-Encoding": "identity"})
        assert "Content-Encoding" not in plain.headers and plain.status == 200
        # another language is another file
        dutch = await client.get("/lang.js", headers={"Accept-Language": "nl"})
        english = {"Accept-Language": "en", "If-None-Match": dutch.headers["ETag"]}
        assert (await client.get("/lang.js", headers=english)).status == 200
        assert (await client.get("/api/settings")).headers["Cache-Control"] == "no-store"

    run(scenario, tmp_path, logged_in=True)


def test_changes_need_a_login(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.post("/api/restart", json={}, headers=h)).status == 401
        assert (await client.post("/api/settings", json={"source": {"kind": "s4"}}, headers=h)).status == 401
        assert (await client.post("/api/login", json={"pin": "0000"}, headers=h)).status == 401

    _, events, _ = run(scenario, tmp_path)
    assert events["restarts"] == 0


def test_cross_site_posts_are_refused(tmp_path):
    async def scenario(client, origin):
        r = await client.post("/api/login", json={"pin": PIN}, headers={"Origin": "http://evil.example"})
        assert r.status == 403
        r = await client.post("/api/login", json={"pin": PIN})  # no Origin at all
        assert r.status == 403
        r = await client.post("/api/login", data="pin=4321", headers={"Origin": origin})  # a plain form
        assert r.status == 415

    run(scenario, tmp_path)


def test_login_change_settings_and_shutdown(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        r = await client.post("/api/login", json={"pin": PIN}, headers=h)
        assert r.status == 200 and "httponly" in r.headers["Set-Cookie"].lower()
        r = await client.post(
            "/api/settings", json={"source": {"kind": "smartrow"}, "outputs": {"name": "Pi"}}, headers=h
        )
        assert r.status == 200
        r = await client.post("/api/settings", json={"web": {"pin_hash": "x"}}, headers=h)
        assert r.status == 400
        r = await client.post("/api/settings", json={"sessions": {"directory": "/etc"}}, headers=h)
        assert r.status == 400
        r = await client.post("/api/settings", json={"uploads": {"strava": False}}, headers=h)
        assert r.status == 200
        r = await client.post("/api/settings", json={"source": {"kind": "bike"}}, headers=h)
        assert r.status == 400
        assert (await client.post("/api/shutdown", json={}, headers=h)).status == 200
        await client.post("/api/logout", json={}, headers=h)
        assert (await client.post("/api/restart", json={}, headers=h)).status == 401

    _, events, path = run(scenario, tmp_path)
    saved = settings_mod.load(path)
    assert saved.source.kind == "smartrow" and saved.outputs.name == "Pi"
    assert saved.web.pin_hash == HASH  # untouched
    assert saved.sessions.directory == "/var/lib/oarlink/sessions" and not saved.uploads.strava
    assert events["restarts"] == 0  # saving restarts nothing by itself (22 Dec 2026)
    assert events["commands"] == [("systemctl", "poweroff")]


def test_claude_report_on_and_off_from_the_page(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        data = await (await client.get("/api/settings")).json()
        assert data["claude_key_set"] is False and data["settings"]["claude"]["enabled"] is False
        r = await client.post(
            "/api/settings", json={"claude": {"enabled": True, "effort": "high"}}, headers=h
        )
        assert r.status == 200
        r = await client.post("/api/settings", json={"claude": {"effort": "max"}}, headers=h)
        assert r.status == 400
        advanced = {"strap_address": "A0:9E:1A:12:34:56", "ant_strap_number": 50392}
        r = await client.post(
            "/api/settings", json={"heart_rate": advanced, "outputs": {"ant_device_number": 17305}}, headers=h
        )
        assert r.status == 200
        r = await client.post("/api/settings", json={"heart_rate": {"strap_address": "my strap"}}, headers=h)
        assert r.status == 400

    _, _, path = run(scenario, tmp_path)
    saved = settings_mod.load(path)
    assert saved.claude.enabled and saved.claude.effort == "high" and saved.claude.language == ""
    assert (
        saved.heart_rate.strap_address == "A0:9E:1A:12:34:56" and saved.heart_rate.ant_strap_number == 50392
    )
    assert saved.outputs.ant_device_number == 17305


def test_lockout_after_five_wrong_pins(tmp_path):
    now = [0.0]

    async def scenario(client, origin):
        h = {"Origin": origin}
        for _ in range(5):
            assert (await client.post("/api/login", json={"pin": "0000"}, headers=h)).status == 401
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 429
        now[0] = 61.0
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200

    run(scenario, tmp_path, clock=lambda: now[0])


def test_requests_for_another_host_are_refused():
    from oarlink.web import host_allowed

    names = {"localhost", "oarlink", "oarlink.local"}
    for ok in (
        "192.0.2.10",
        "192.0.2.10:8443",
        "[fe80::1]:80",
        "oarlink.local",
        "OARLINK:80",
        "localhost",
    ):
        assert host_allowed(ok, names), ok
    for bad in ("evil.example", "evil.example:80", "", "oarlink.evil.example"):
        assert not host_allowed(bad, names), bad


def test_a_rebinding_page_gets_421(tmp_path):
    async def scenario(client, origin):
        r = await client.get("/status.json", headers={"Host": "evil.example"})
        assert r.status == 421
        r = await client.post(
            "/api/login", json={"pin": PIN}, headers={"Host": "evil.example", "Origin": "http://evil.example"}
        )
        assert r.status == 421

    run(scenario, tmp_path)


def test_a_login_survives_a_restart(tmp_path):
    cookie = {}

    async def first(client, origin):
        r = await client.post("/api/login", json={"pin": PIN}, headers={"Origin": origin})
        assert r.status == 200
        cookie["v"] = r.cookies["oarlink_session"].value

    run(first, tmp_path)

    async def after_restart(client, origin):  # a new server, as after Save and restart
        client.session.cookie_jar.update_cookies({"oarlink_session": cookie["v"]})
        assert (await client.get("/api/settings")).status == 200
        assert (await client.post("/api/logout", json={}, headers={"Origin": origin})).status == 200
        assert (await client.get("/api/settings")).status == 401

    run(after_restart, tmp_path, keep=True)
    assert "oarlink_session" not in (tmp_path / "web-logins.json").read_text()  # only hashes are kept


def test_the_first_visit_chooses_the_pin(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.post("/api/login", json={"pin": "123456"}, headers=h)).status == 403
        assert (
            await client.post("/api/setup/pin", json={"pin": "1234"}, headers=h)
        ).status == 400  # too short
        r = await client.post("/api/setup/pin", json={"pin": "123456"}, headers=h)
        assert r.status == 200 and (await client.get("/api/settings")).status == 200
        assert (
            await client.post("/api/setup/pin", json={"pin": "654321"}, headers=h)
        ).status == 403  # once only

    _, _, path = run(scenario, tmp_path, pin_hash="")
    assert verify_pin("123456", settings_mod.load(path).web.pin_hash)


def test_links_and_a_bad_setting_need_care(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        for path in ("/api/link/intervals", "/api/link/claude", "/api/link/strava", "/api/link/forget"):
            assert (await client.post(path, json={}, headers=h)).status == 401, path
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        r = await client.post("/api/link/intervals", json={"api_key": ""}, headers=h)
        assert r.status == 400 and "API key" in (await r.json())["error"]
        r = await client.post("/api/link/strava", json={"client_id": "abc", "client_secret": "x"}, headers=h)
        assert r.status == 400
        r = await client.post("/api/link/strava", json={"client_id": "123", "client_secret": "x"}, headers=h)
        url = (await r.json())["url"]
        assert "state=" in url and "strava%2Fcallback" in url
        r = await client.get("/strava/callback?state=unknown&code=1", allow_redirects=False)
        assert r.status == 302 and "strava=expired" in r.headers["Location"]
        r = await client.post("/api/settings", json={"outputs": {"name": "Row\tcast"}}, headers=h)
        assert r.status == 400  # a control character: a clear answer, not a crash

    _, events, _ = run(scenario, tmp_path)
    assert events["restarts"] == 0


def test_updates_need_a_login_and_a_version_number(tmp_path):
    class FakeUpdater:
        def __init__(self):
            self.asked = []

        def status(self):
            return {"current": "0.1.0", "latest": "0.2.0", "newer": True}

        async def check(self):
            self.asked.append("check")

        async def install(self, version):
            self.asked.append(version)
            return None if version == "0.2.0" else "not on PyPI"

    fake = FakeUpdater()

    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.get("/api/update")).status == 401
        assert (await client.post("/api/update/install", json={"version": "0.2.0"}, headers=h)).status == 401
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        assert (await (await client.get("/api/update")).json())["latest"] == "0.2.0"
        assert (await client.post("/api/update/check", json={}, headers=h)).status == 200
        r = await client.post("/api/update/install", json={"version": "0.2; rm -rf /"}, headers=h)
        assert r.status == 400
        assert (await client.post("/api/update/install", json={"version": "9.9"}, headers=h)).status == 409
        r = await client.post("/api/update/install", json={"version": "0.2.0"}, headers=h)
        assert (await r.json()) == {"ok": True, "installing": "0.2.0"}

    run(scenario, tmp_path, updater=fake)
    assert fake.asked == ["check", "9.9", "0.2.0"]


def test_peloton_classes_only_when_on_and_written(tmp_path):
    index = tmp_path / "peloton" / "classes.json"

    async def off(client, origin):
        assert (await client.get("/peloton/classes.json")).status == 404

    run(off, tmp_path, logged_in=True)

    async def not_yet(client, origin):
        assert (await client.head("/peloton/classes.json")).status == 404  # the coach page hides Classes

    run(not_yet, tmp_path, peloton_index=index, logged_in=True)
    index.parent.mkdir()
    index.write_text('{"generated": 1, "classes": []}')
    (index.with_name("sync.json")).write_text('{"ok": true}')

    async def on(client, origin):
        r = await client.get("/peloton/classes.json")
        assert r.status == 200 and (await r.json())["classes"] == []
        assert r.headers["Cache-Control"] == "no-store"
        assert (await client.head("/peloton/classes.json")).status == 200
        assert (await (await client.get("/peloton/sync.json")).json()) == {"ok": True}

    run(on, tmp_path, peloton_index=index, logged_in=True)


def test_radio_plan_for_the_form_as_it_is(tmp_path):
    from oarlink.radio import Adapter

    radios = [
        Adapter("hci0", 0, "B8:27:EB:00:00:01", usb=False),
        Adapter("hci1", 1, "A8:29:DC:00:00:03", usb=True),
    ]

    async def scenario(client, origin):
        h = {"Origin": origin}
        body = {"outputs": {"ftms": True, "pm5": True, "cps": True, "heart_rate_sensor": True}}
        r = await (await client.post("/api/radio-plan", json=body, headers=h)).json()
        dongle = next(x for x in r["radios"] if x["radio"] == "hci1")
        assert dongle["apps"]["limit"] == 3 and dongle["apps"]["used"] == 3
        last = r["radios"][-1]
        assert last["label"] == "No place left for the apps" and "Heart rate sensor" in last["missing"]
        assert [a["label"] for a in r["adapters"]] == ["Built-in radio", "Dongle 00:03"]
        moved = {"radio": {"rower": "A8:29:DC:00:00:03"}, "source": {"kind": "smartrow"}}
        r = await (await client.post("/api/radio-plan", json=moved, headers=h)).json()
        assert next(x for x in r["radios"] if x["radio"] == "hci1")["reads"]["items"] == ["Rower"]
        assert r["radios"][-1]["label"] == "No radio for the apps"
        bad = await client.post("/api/radio-plan", json={"radio": {"nope": 1}}, headers=h)
        assert bad.status == 400

    run(scenario, tmp_path, list_radios=lambda: radios, logged_in=True)


def test_devices_page_and_its_api(tmp_path):
    from oarlink.radio import Adapter

    radios = [
        Adapter("hci0", 0, "B8:27:EB:00:00:01", usb=False),
        Adapter("hci1", 1, "A8:29:DC:00:00:03", usb=True),
    ]

    async def scenario(client, origin):
        page = await client.get("/devices")
        assert page.status == 200 and "Devices" in await page.text()
        assert (await client.get("/devices.js")).status == 200
        v = await (await client.get("/api/devices")).json()
        assert v["devices"][0]["role"] == "Rower" and v["devices"][0]["name"] == "SmartRow"
        assert v["radios"]["apps_limit"] == 3 and isinstance(v["problems"], list)

    run(scenario, tmp_path, list_radios=lambda: radios, logged_in=True)


def test_my_devices_only_this_one_and_forget(tmp_path):
    from oarlink.known_devices import KnownDevices

    known = KnownDevices(tmp_path / "known-devices.json")
    known.remember("rower", "E1:2B:3C:4D:5E:6F", "SmartRow 1234")
    known.remember("strap", "A0:9E:1A:00:00:01", "Polar H10")

    async def scenario(client, origin):
        h = {"Origin": origin}
        body = {"role": "rower", "key": "E1:2B:3C:4D:5E:6F", "on": True}
        assert (await client.post("/api/devices/only", json=body, headers=h)).status == 401
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        v = await (await client.get("/api/devices")).json()
        assert [d["name"] for d in v["known"]] == ["SmartRow 1234", "Polar H10"]
        r = await (await client.post("/api/devices/only", json=body, headers=h)).json()
        assert r["restarting"]
        v = await (await client.get("/api/devices")).json()
        assert v["known"][0]["only_this"]
        r = await (
            await client.post(
                "/api/devices/forget", json={"role": "strap", "key": "A0:9E:1A:00:00:01"}, headers=h
            )
        ).json()
        assert r == {"ok": True, "restarting": False}
        r = await (
            await client.post(
                "/api/devices/forget", json={"role": "rower", "key": "E1:2B:3C:4D:5E:6F"}, headers=h
            )
        ).json()
        assert r["restarting"]
        assert (
            await client.post("/api/devices/forget", json={"role": "nope", "key": "x"}, headers=h)
        ).status == 400

    _server, events, path = run(scenario, tmp_path, known=known)
    assert known.entries("rower") == known.entries("strap") == []
    assert settings_mod.load(path).source.rower_address == "" and events["restarts"] == 2


def test_look_for_another_rower_lets_go_of_the_kept_one_and_restarts(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.post("/api/forget-rower", json={}, headers=h)).status == 401
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        body = {"source": {"rower_address": "E1:2B:3C:4D:5E:6F"}}
        assert (await client.post("/api/settings", json=body, headers=h)).status == 200
        assert (await (await client.get("/api/devices")).json())["session_running"] is False
        r = await (await client.post("/api/forget-rower", json={}, headers=h)).json()
        assert r["restarting"]

    _server, events, path = run(scenario, tmp_path)
    assert settings_mod.load(path).source.rower_address == "" and events["restarts"] == 1


def test_every_restart_button_asks_or_says_so_first():
    """22 Dec 2026: "Look for another rower" restarted Oarlink at once, without a word."""
    web = Path(settings_mod.__file__).parent / "web"
    for script in web.glob("settings*.js"):
        text = script.read_text(encoding="utf-8")
        assert 'act("/api/forget-rower")' not in text and 'act("/api/restart")' not in text
    save = (web / "settings-save.js").read_text(encoding="utf-8")
    assert "Look for another rower? Oarlink restarts" in save and '"Restart Oarlink?"' in save


def test_settings_page_ids_are_unique_and_its_scripts_are_served(tmp_path):
    """21 Dec 2026 (U2): a section named "claude" took the id of the live table's cell, and the page
    wrote the report's state over the whole section."""
    import re
    from collections import Counter

    from oarlink import web

    for page in ("settings.html", "devices.html", "setup.html", "coach.html", "login.html", "handle.html"):
        html = (Path(web.__file__).parent / page).read_text(encoding="utf-8")
        twice = [i for i, n in Counter(re.findall(r'\bid="([^"]+)"', html)).items() if n > 1]
        assert twice == [], page

    async def scenario(client, origin):
        assert (await client.get("/settings-nav.js")).status == 200
        assert (await client.get("/pinpad.js")).status == 200
        assert (await client.get("/settings-rules.js")).status == 200
        assert (await client.get("/settings-fields.js")).status == 200
        assert (await client.get("/settings-save.js")).status == 200
        assert (await client.get("/logo.svg")).status == (await client.get("/logo-mark.svg")).status == 200

    run(scenario, tmp_path, logged_in=True)


def test_a_wrong_pin_says_how_many_tries_are_left(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        r = await client.post("/api/login", json={"pin": "000000"}, headers=h)
        assert r.status == 401 and (await r.json())["tries_left"] == 4
        page = await (await client.get("/settings", headers={"Accept": "text/html"})).text()
        assert (
            '<form id="login"' in page
            and 'autocomplete="current-password"' in page
            and "Forgot the PIN?" in page
        )

    run(scenario, tmp_path)


def test_the_next_workout_is_put_ready(tmp_path):
    """Open point 12: Claude's next workout as a FIT file in the workouts folder."""
    from oarlink import recording, workout
    from oarlink.uploads import save_secret

    sessions, workouts = tmp_path / "sessions", tmp_path / "workouts"
    sessions.mkdir()
    sid = "2026-12-21T090000"
    bands = [
        ["Recovery", None, 104],
        ["Easy", 104, 159],
        ["Moderate", 159, 212],
        ["Challenging", 212, 268],
        ["Max", 268, None],
    ]
    recording.write_json(recording.session_path(sessions, sid), {"id": sid, "coach": {"power_bands": bands}})
    plan = {"name": "Easy 30", "steps": [{"minutes": 30, "zone": "Easy", "spm": 20, "note": ""}]}
    from oarlink.claude_report import report_path

    save_secret(report_path(sessions, sid), {"summary": "x", "next_workout": plan})

    def tweak(s):
        s.coach.workouts = str(workouts)

    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.post("/api/workout/ready", json={"session": sid}, headers=h)).status == 401
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        r = await (await client.post("/api/workout/ready", json={"session": sid}, headers=h)).json()
        assert r["ok"] and r["file"] == f"next-{sid}.fit"
        bad = await client.post("/api/workout/ready", json={"session": "nope"}, headers=h)
        assert bad.status == 404

    run(scenario, tmp_path, sessions_dir=sessions, tweak=tweak)
    w = workout.read_fit(str(workouts / f"next-{sid}.fit"))
    assert w.name == "Easy 30" and (w.steps[0].low_w, w.steps[0].high_w) == (104, 159)


def test_mqtt_and_peloton_are_set_up_on_the_page(tmp_path):
    """21 Dec 2026: no terminal needed for the MQTT password or the Peloton sign-in."""

    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.post("/api/link/mqtt", json={"password": "x"}, headers=h)).status == 401
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200
        links = await (await client.get("/api/links")).json()
        assert links["mqtt"] == {"linked": False} and not links["peloton"]["linked"]
        assert (await client.post("/api/link/mqtt", json={"password": ""}, headers=h)).status == 400
        assert (await client.post("/api/link/mqtt", json={"password": "secret"}, headers=h)).status == 200
        assert (await (await client.get("/api/links")).json())["mqtt"]["linked"]
        assert "secret" not in await (await client.get("/api/settings")).text()
        r = await client.post("/api/link/peloton", json={"pasted": "only-one-value"}, headers=h)
        assert r.status == 400 and "two values" in (await r.json())["error"]
        assert (await client.post("/api/link/forget", json={"service": "mqtt"}, headers=h)).status == 200
        assert not (await (await client.get("/api/links")).json())["mqtt"]["linked"]

    run(scenario, tmp_path)


def test_every_page_has_the_same_bar(tmp_path):
    """22 Dec 2026 (David): sometimes a menu, sometimes buttons, Sessions hidden behind Progress."""
    import re

    async def scenario(client, origin):
        bars = {}
        for page in ("/", "/devices", "/settings"):
            html = await (await client.get(page)).text()
            (bar,) = re.findall(r'<nav class="site".*?</nav>', html, re.S)
            assert bar.count('aria-current="page"') == 1 and '<script src="/nav.js">' in html
            bars[page] = re.sub(r'\s+|aria-current="page"', "", bar)
        assert len(set(bars.values())) == 1
        assert re.findall(r'data-view="(\w+)"', html) == [
            "live", "sessions", "progress", "classes", "devices", "settings"
        ]  # fmt: skip
        for f in ("/nav.css", "/nav.js", "/draw.js"):
            assert (await client.get(f)).status == 200

    run(scenario, tmp_path, logged_in=True)


def test_the_systems_updates_are_switched_after_a_login(tmp_path):
    asked = []

    def switch(on):
        asked.append(on)
        return None if on else "the last change is still being made"

    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.post("/api/system-updates", json={"on": True}, headers=h)).status == 401
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        assert (await client.post("/api/system-updates", json={"on": "yes"}, headers=h)).status == 400
        assert (await client.post("/api/system-updates", json={"on": True}, headers=h)).status == 200
        assert (await client.post("/api/system-updates", json={"on": False}, headers=h)).status == 409

    run(scenario, tmp_path, switch_system_updates=switch)
    assert asked == [True, False]

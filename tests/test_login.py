"""Oarlink's pages open with the PIN (23 Dec 2026): what is open, what is not, and the login itself."""

import asyncio
import time
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")

from aiohttp.test_utils import TestClient, TestServer
from test_web import HASH, PIN, run
from weblogin import log_in

from oarlink import recording
from oarlink import settings as settings_mod
from oarlink import web as web_mod
from oarlink.web import COOKIE, HEALTH, LOGIN_S, OPEN, RESTORE, WebServer, access, pin_guard
from oarlink.web.security import from_this_pi

WEB = Path(web_mod.__file__).parent


def make(tmp_path, pin_hash=HASH, **kw):
    s = settings_mod.Settings()
    s.web.pin_hash = pin_hash
    return WebServer(
        status=lambda: {"source": {}, "outputs": {}, "metrics": {"state": "waiting"}},
        settings=s,
        settings_path=tmp_path / "settings.toml",
        restart=kw.pop("restart", lambda: None),
        **kw,
    )


def visit(server, scenario):
    async def go():
        async with TestClient(TestServer(server.app)) as client:
            return await scenario(client, {"Origin": str(client.make_url("")).rstrip("/")})

    return asyncio.run(go())


def test_every_route_needs_a_login_but_the_open_ones(tmp_path):
    """Walks the server's own routes, so a route added later is closed or in OPEN on purpose."""
    server = make(tmp_path)
    routes = [
        ("GET" if r.method == "HEAD" else r.method, r.resource.canonical.replace("{id}", "x"))
        for r in server.app.router.routes()
    ]
    assert len(routes) > 60

    async def scenario(client, h):
        closed = []
        for method, path in sorted(set(routes)):
            if path == RESTORE:  # the one that takes a zip
                body = {"data": b"x", "headers": {**h, "Content-Type": "application/zip"}}
            else:
                body = {"json": {} if method == "POST" else None, "headers": h}
            r = await client.request(method, path, allow_redirects=False, **body)
            refused = r.status == 401 or r.headers.get("Location", "").startswith("/login?next=")
            if (method, path) in OPEN or path == HEALTH:
                own_key = path == "/mcp"  # off here: 404
                assert not refused or own_key or (method, path) == ("POST", "/api/login"), (method, path)
            else:
                assert refused, (method, path)
                closed.append(path)
        return closed

    closed = visit(server, scenario)
    for path in ("/", "/status.json", "/sessions.json", "/api/settings", "/api/handle/samples", "/coach.js"):
        assert path in closed


def test_open_paths_all_exist(tmp_path):
    known = {(r.method, r.resource.canonical) for r in make(tmp_path).app.router.routes()}
    assert known >= OPEN


def test_a_page_goes_to_the_login_and_comes_back(tmp_path):
    async def scenario(client, h):
        r = await client.get("/settings?strava=linked", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/login?next=%2Fsettings%3Fstrava%3Dlinked"
        assert "Content-Security-Policy" in r.headers
        r = await client.get("/no-such-page", headers={"Accept": "text/html,*/*"}, allow_redirects=False)
        assert r.status == 302
        r = await client.get("/status.json")
        assert r.status == 401 and (await r.json()) == {"error": "log in first"}
        assert (await (await client.get("/api/login")).json()) == {"pin_set": True, "logged_in": False}
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200
        assert (await (await client.get("/api/login")).json())["logged_in"]
        assert (await client.get("/")).status == 200
        missing = await client.get("/no-such-page")
        assert missing.status == 404 and "Content-Security-Policy" in missing.headers

    visit(make(tmp_path), scenario)


def test_a_new_oarlink_goes_to_its_setup(tmp_path):
    async def scenario(client, h):
        r = await client.get("/", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/setup"
        assert (await (await client.get("/status.json")).json())["no_pin"] is True
        assert (await client.get("/setup")).status == 200
        assert (await client.get("/api/settings")).status == 401  # nothing to see before a PIN is chosen

    visit(make(tmp_path, pin_hash=""), scenario)


def test_two_visitors_choosing_the_first_pin_at_once(tmp_path):
    async def scenario(client, h):
        answers = await asyncio.gather(
            *(client.post("/api/setup/pin", json={"pin": p}, headers=h) for p in ("111111", "222222"))
        )
        return sorted(a.status for a in answers)

    assert visit(make(tmp_path, pin_hash=""), scenario) == [200, 403]


def test_many_wrong_pins_at_once_get_no_more_than_five_checks(tmp_path, monkeypatch):
    """20 of 80 sent at once were judged before the count reached five (code review, 23 Dec 2026)."""
    checked = []

    def verify(pin, stored):
        checked.append(pin)
        time.sleep(0.01)
        return False

    monkeypatch.setattr(access, "verify_pin", verify)

    async def scenario(client, h):
        answers = await asyncio.gather(
            *(client.post("/api/login", json={"pin": f"{n:06d}"}, headers=h) for n in range(40))
        )
        return [a.status for a in answers]

    got = visit(make(tmp_path), scenario)
    assert len(checked) == pin_guard.MAX_FAILURES
    assert got.count(401) == pin_guard.MAX_FAILURES and got.count(429) == 40 - pin_guard.MAX_FAILURES


def test_the_right_pin_on_the_fifth_try_gets_in(tmp_path):
    async def scenario(client, h):
        for left in (4, 3, 2, 1):
            r = await client.post("/api/login", json={"pin": "0000"}, headers=h)
            assert (await r.json())["tries_left"] == left
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200
        r = await client.post("/api/login", json={"pin": "0000"}, headers=h)
        assert (await r.json())["tries_left"] == 4  # counted afresh

    visit(make(tmp_path), scenario)


def test_a_login_in_use_lasts_on_and_one_left_unused_ends(tmp_path):
    now = [1_800_000_000.0]
    server = make(tmp_path, wall_clock=lambda: now[0])

    async def scenario(client, h):
        log_in(server, client, "tablet", ends=now[0] + LOGIN_S)
        r = await client.get("/api/settings")
        assert COOKIE not in r.cookies  # not on every request
        now[0] += 100 * 86400
        r = await client.get("/api/settings")
        assert r.cookies[COOKIE].value == "tablet" and int(r.cookies[COOKIE]["max-age"]) == LOGIN_S
        assert (tmp_path / "web-logins.json").exists()
        now[0] += 100 * 86400  # 200 days after the login itself
        assert (await client.get("/api/settings")).status == 200
        now[0] += LOGIN_S + 1
        assert (await client.get("/api/settings")).status == 401

    visit(server, scenario)


def test_logging_out_is_not_undone_by_a_renewal(tmp_path):
    now = [1_800_000_000.0]
    server = make(tmp_path, wall_clock=lambda: now[0])

    async def scenario(client, h):
        log_in(server, client, "tablet", ends=now[0] + 86400)  # due for a renewal
        r = await client.post("/api/logout", json={}, headers=h)
        assert r.status == 200 and not server._logins
        assert (await client.get("/api/settings")).status == 401

    visit(server, scenario)


def test_health_is_for_the_pi_itself(tmp_path):
    async def scenario(client, h):
        r = await (await client.get(HEALTH)).json()  # the test's client is on the loopback address
        assert r["ok"] and r["state"] == "waiting" and r["session_running"] is False and r["version"]
        assert set(r) == {"ok", "version", "state", "session_running"}

    visit(make(tmp_path), scenario)
    assert from_this_pi("127.0.0.1") and from_this_pi("::1")
    assert not from_this_pi("192.168.1.20") and not from_this_pi(None)


class Rowing:
    def __init__(self):
        self.session = "2026-12-23T100000"

    def status(self):
        return {"session": self.session, "strokes": 100, "drill": False}


def test_a_restart_during_a_row_is_refused_until_the_page_asked(tmp_path):
    from oarlink.known_devices import KnownDevices

    class Updater:
        async def install(self, version):
            done.append("update")
            return None

    done, rower = [], "E1:2B:3C:4D:5E:6F"
    known = KnownDevices(tmp_path / "known-devices.json")
    known.remember("rower", rower, "SmartRow 1234")
    rowing = Rowing()

    async def run_command(cmd):
        done.append("shutdown")
        return 0

    server = make(
        tmp_path,
        restart=lambda: done.append("restart"),
        session_control=rowing,
        known=known,
        updater=Updater(),
        run_command=run_command,
    )
    asks = [
        ("/api/devices/only", {"role": "rower", "key": rower, "on": True}),
        ("/api/devices/forget", {"role": "rower", "key": rower}),
        ("/api/forget-rower", {}),
        ("/api/restart", {}),
        ("/api/update/install", {"version": "9.9.9"}),
        ("/api/shutdown", {}),
    ]

    async def scenario(client, h):
        log_in(server, client)
        server.settings.source.rower_address = rower  # held: forgetting it restarts too
        for path, body in asks:
            r = await client.post(path, json=body, headers=h)
            said = await r.json()
            assert r.status == 409 and said["session_running"] and "being rowed" in said["error"], path
        await asyncio.sleep(0.6)
        assert done == [] and known.entries("rower")  # nothing half done either
        for path, body in asks:
            r = await client.post(path, json={**body, "during_session": True}, headers=h)
            assert r.status == 200, path
        await asyncio.sleep(0.6)
        assert done.count("restart") == 4 and "update" in done and "shutdown" in done
        rowing.session = None
        assert (await client.post("/api/restart", json={}, headers=h)).status == 200

    visit(server, scenario)


def test_a_held_device_and_a_setting_saved_at_once_both_stay(tmp_path):
    """One way to save (code review, 23 Dec 2026): holding on to a device changed the settings in place,
    outside the lock, so a change saved at the same moment could undo it."""

    async def scenario(client, origin):
        h = {"Origin": origin}
        answers = await asyncio.gather(
            client.post("/api/settings", json={"outputs": {"name": "Attic"}}, headers=h),
            client.post(
                "/api/devices/only", json={"role": "rower", "key": "E1:2B:3C:4D:5E:6F", "on": True}, headers=h
            ),
            client.post("/api/settings", json={"coach": {"ftp_w": 210}}, headers=h),
        )
        assert [a.status for a in answers] == [200, 200, 200]

    server, _, path = run(scenario, tmp_path, logged_in=True)
    s = settings_mod.load(path)
    assert (s.outputs.name, s.source.rower_address, s.coach.ftp_w) == ("Attic", "E1:2B:3C:4D:5E:6F", 210)
    assert server.settings.source.rower_address == s.source.rower_address


def test_send_again_from_the_session_page(tmp_path):
    asked = []

    def again(session_id):
        asked.append(session_id)
        return ["Strava"] if session_id.endswith("0") else []

    server = make(tmp_path, send_again=again)

    async def scenario(client, h):
        url = "/api/uploads/again"
        assert (await client.post(url, json={"session": "2026-12-23T100000"}, headers=h)).status == 401
        log_in(server, client)
        r = await client.post(url, json={"session": "2026-12-23T100000"}, headers=h)
        assert (await r.json()) == {"ok": True, "to": ["Strava"]}
        assert (await client.post(url, json={"session": "2026-12-23T100001"}, headers=h)).status == 409
        assert (await client.post(url, json={"session": "../../etc"}, headers=h)).status == 404

    visit(server, scenario)
    assert asked == ["2026-12-23T100000", "2026-12-23T100001"]


def test_a_new_pin_logs_every_device_out(tmp_path, monkeypatch, capsys):
    from oarlink import tools as main_mod

    path = tmp_path / "settings.toml"
    settings_mod.save(settings_mod.Settings(), path)
    (tmp_path / "web-logins.json").write_text("{}")
    monkeypatch.setattr(main_mod.getpass, "getpass", lambda _q: "246810")
    assert main_mod.set_pin(path) == 0
    assert not (tmp_path / "web-logins.json").exists() and "logs in again" in capsys.readouterr().out


def test_every_page_behind_the_login_can_go_to_it():
    """A page whose device was logged out must go to the login, not stand still with an error."""
    for page in ("coach.html", "settings.html", "devices.html", "handle.html", "setup.html"):
        assert '<script src="/to-login.js"></script>' in (WEB / page).read_text(encoding="utf-8"), page
    for script in ("coach.js", "settings.js", "devices.js", "handle.js", "setup.js"):
        assert "toLogin()" in (WEB / script).read_text(encoding="utf-8"), script
    login = (WEB / "login.js").read_text(encoding="utf-8")
    assert "url.origin !== location.origin" in login  # never on to another site


def test_a_pin_that_can_not_be_is_asked_again_in_the_terminal(tmp_path, monkeypatch):
    """25 Dec 2026: one PIN too short ended the whole installation."""
    from oarlink import tools as main_mod

    path = tmp_path / "settings.toml"
    settings_mod.save(settings_mod.Settings(), path)
    good = "9" * 8
    typed = iter(["12", good, "1" * 8, good, good])  # too short; two that differ; right
    monkeypatch.setattr(main_mod.getpass, "getpass", lambda _q: next(typed))
    assert main_mod.set_pin(path) == 0
    assert settings_mod.load(path).web.pin_hash
    monkeypatch.setattr(main_mod.getpass, "getpass", lambda _q: "12")
    assert main_mod.set_pin(path) == 1  # it does not ask for ever


def test_the_language_of_a_logged_in_page_is_noted_and_a_report_written_in_it(tmp_path):
    """27 Dec 2026: what is written without a page follows the page opened last by who is logged in."""
    from test_claude_report import REPLY, client, save

    from oarlink import claude_report

    session = "2026-12-12T090000"
    folder = tmp_path / "sessions"
    folder.mkdir()
    save(folder, session, time.time())
    recording.write_json(claude_report.report_path(folder, session), {**REPLY, "summary": "Old"})
    fake, messages = client()
    reporter = claude_report.ClaudeReporter(folder, tmp_path / "claude.json", client=fake)
    seen = []
    server = make(tmp_path, sessions_dir=folder, claude=lambda: reporter, language_seen=seen.append)
    dutch = {"Accept-Language": "nl-NL"}

    async def scenario(client, h):
        await client.get("/lang.js", headers=dutch)
        out = (await client.post("/api/session/report", json={"session": session}, headers=h)).status
        assert out == 401 and seen == []
        log_in(server, client)
        await client.get("/lang.js", headers=dutch)
        before = await (await client.get(f"/session/{session}.json", headers=dutch)).json()
        ask = {**h, **dutch}
        ok = await client.post("/api/session/report", json={"session": session}, headers=ask)
        after = await (await client.get(f"/session/{session}.json", headers=dutch)).json()
        gone = await client.post("/api/session/report", json={"session": "2020-01-01T000000"}, headers=ask)
        bad = await client.post("/api/session/report", json={"session": "../x"}, headers=ask)
        return before, ok.status, after, gone.status, bad.status

    before, ok, after, gone, bad = visit(server, scenario)
    assert seen == ["nl"]
    assert before["claude_other_language"] and before["claude"]["summary"] == "Old"
    assert ok == 200 and not after["claude_other_language"] and after["claude"]["language"] == "nl"
    assert (gone, bad) == (404, 409) and len(messages.calls) == 1


def test_guessing_from_many_addresses_is_slowed_down():
    """28 Dec 2026: five tries per address, and an address is taken in a moment."""
    now = [1000.0]
    guard = pin_guard.PinGuard(lambda: now[0])
    for n in range(pin_guard.ALL_MAX):
        assert guard.wait_s(f"10.0.0.{n}") == 0
        guard.begin(f"10.0.0.{n}")
        guard.wrong(f"10.0.0.{n}")
    assert guard.wait_s("10.0.1.1") == pin_guard.SLOW_S and "10.0.0.19" in guard.problems()[0]
    now[0] += pin_guard.SLOW_S
    assert guard.wait_s("10.0.1.1") == 0
    guard.begin("10.0.1.1")
    guard.right("10.0.1.1")  # the owner still gets in
    assert guard.wait_s("10.0.1.2") == pin_guard.SLOW_S
    now[0] += pin_guard.ALL_WITHIN_S + 1
    assert guard.wait_s("10.0.1.2") == 0 and guard.problems()
    now[0] += pin_guard.SAID_FOR_S
    assert guard.problems() == []


def test_another_pin_and_the_other_devices(tmp_path):
    server = make(tmp_path)

    async def scenario(client, h):
        assert (await client.post("/api/pin", json={"pin": PIN, "new": "246810"}, headers=h)).status == 401
        log_in(server, client)
        server._logins["another tablet"] = time.time() + LOGIN_S
        assert (await (await client.get("/api/login")).json())["other_devices"] == 1
        r = await client.post("/api/pin", json={"pin": "0000", "new": "246810"}, headers=h)
        assert r.status == 403 and (await r.json())["tries_left"] == 4  # 401 would go to the login
        assert (await client.post("/api/pin", json={"pin": PIN, "new": "12"}, headers=h)).status == 400
        assert len(server._logins) == 2
        r = await client.post("/api/pin", json={"pin": PIN, "new": "246810"}, headers=h)
        assert (await r.json())["logged_out"] == 1 and len(server._logins) == 1
        assert (await client.get("/api/settings")).status == 200  # this one stays
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 401
        assert (await client.post("/api/login", json={"pin": "246810"}, headers=h)).status == 200
        assert (await (await client.post("/api/logout/others", json={}, headers=h)).json())["logged_out"] == 1

    visit(server, scenario)
    assert web_mod.verify_pin("246810", settings_mod.load(tmp_path / "settings.toml").web.pin_hash)


def test_paths_from_the_page_stay_in_oarlinks_own_folder(tmp_path):
    server = make(tmp_path)
    home = tmp_path / "state"
    server.settings.sessions.directory = str(home / "sessions")
    tries = [
        ("coach", "workouts", tmp_path / "elsewhere", 400),
        ("coach", "workouts", home / ".." / "elsewhere", 400),
        ("coach", "workouts", home / "plans", 200),
        ("coach", "workouts", "", 200),
        ("flywheel", "capture", home / "sessions" / "x.json", 400),
        ("flywheel", "capture", tmp_path / "settings.toml", 400),
        ("flywheel", "capture", home / "pulses.csv", 200),
    ]

    async def scenario(client, h):
        log_in(server, client)
        for section, key, value, status in tries:
            r = await client.post("/api/settings", json={section: {key: str(value)}}, headers=h)
            assert r.status == status, (key, value)

    visit(server, scenario)

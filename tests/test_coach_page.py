"""The coach page's data: Oarlink's status and saved sessions laid out as SmartRowBridge's page
reads them (web.page_status, session_views.py), and the routes that serve them."""

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_coach import Rower
from weblogin import log_in

from oarlink import recording, session_views, uploads
from oarlink.outputs.coach import CoachOutput
from oarlink.web import COACH_JS, COACH_OFF, COACH_WAITING, page_status

WALL = 1_800_000_000.0


WEB = Path(session_views.__file__).parent / "web"


def coach_js() -> str:
    """The coach page's script: its files in the order of the page, which share one scope."""
    return "\n".join((WEB / name).read_text(encoding="utf-8") for name in COACH_JS)


def test_the_page_loads_every_part_of_its_script_in_order():
    html = (WEB / "coach.html").read_text(encoding="utf-8")
    assert re.findall(r'<script src="/(coach[\w-]*\.js)">', html) == list(COACH_JS)
    assert (
        sorted(COACH_JS) == sorted(p.name for p in WEB.glob("coach*.js")) and COACH_JS[-1] == "coach-start.js"
    )


@pytest.mark.parametrize("page", sorted(p.name for p in WEB.iterdir() if p.suffix in (".css", ".html")))
def test_no_style_rule_is_tied_to_a_theme_by_accident(page: str) -> None:
    """A theme's selector left before a comment tied the next rule to that theme: in the dark theme
    the weeks' power zones lost their bars (23 Dec 2026). Twice in one selector matches nothing."""
    text = (WEB / page).read_text(encoding="utf-8")
    assert not re.findall(r"\[data-theme=[^\]]*\]\)?\s*/\*", text)
    assert not re.findall(r"\[data-theme=[^{},]*\[data-theme=[^{},]*", text)


def rowed_session(directory: Path) -> tuple[str, CoachOutput]:
    """Easy rowing, one effort, Easy again: saved with the coach's summary."""
    out = CoachOutput(ftp_w=185, sessions_dir=directory)
    rec = recording.Recorder(directory, wall_clock=lambda: WALL + r.t, coach_summary=out.summary)
    r = Rower(out, rec)
    out.clock = lambda: r.t
    r.row(200, 105)
    r.row(30, 150, skew=0.7)
    r.row(20, 105)
    asyncio.run(rec.stop())
    (session_id,) = recording.list_ids(directory)
    return session_id, out


def test_a_session_as_the_page_reads_it(tmp_path):
    session_id, _ = rowed_session(tmp_path)
    views = session_views.SessionViews(tmp_path)
    (entry,) = views.list_sessions()
    assert entry["id"] == session_id and entry["complete"] and entry["intervals"] == 1
    assert entry["distance_m"] == 2500 and entry["rowing_s"] > 600
    s = views.session(session_id)
    assert s is not None
    assert s["intervals"][0]["intensity"] == "Moderate" and s["findings"] and s["steady_curve"]
    assert s["uploads"] == {
        "intervals_activity": False,
        "intervals_note": False,
        "strava": False,
        "failed": [],
    }
    strokes = views.strokes(session_id)
    assert strokes is not None and strokes[0]["t"] == 0 and len(strokes[0]["force_n"]) == 24
    assert len(strokes) == 250 and strokes[-1]["distance_m"] == 2500

    # An upload noted beside the session shows at once (the cached view is read again).
    uploads.save_secret(uploads.marks_path(tmp_path, session_id), {"strava": {"activity_id": 7}})
    s = views.session(session_id)
    assert s is not None and s["uploads"]["strava"]

    progress = views.progress(weeks=None, now=WALL + 3600)
    (point,) = progress["sessions"]
    assert point["intervals"] == 1 and point["easy_length_cm"] == 120.0
    assert progress["findings"][0].startswith("1 session and 2 km")
    assert progress["by_week"][0]["sessions"] == 1


def test_a_session_without_the_coach(tmp_path):
    rec = recording.Recorder(tmp_path, wall_clock=lambda: WALL + r.t)
    r = Rower(rec)
    r.row(40, 120)
    asyncio.run(rec.stop())
    (session_id,) = recording.list_ids(tmp_path)
    s = session_views.SessionViews(tmp_path).session(session_id)
    assert s is not None and s["strokes"] == 40 and s["avg_power_w"] == 120 and s["avg_length_cm"] == 120.0
    assert "intervals" not in s and s["distance_m"] == 400


def test_ids_are_checked(tmp_path):
    views = session_views.SessionViews(tmp_path)
    assert views.session("../secrets") is None and views.strokes("2026-01-01T000000/../x") is None


def status(metrics=None, connected=True, name="SmartRow", made=WALL):
    return {"time": made, "source": {"name": name, "connected": connected}, "outputs": {}, "metrics": metrics}


def test_page_status():
    m = {
        "state": "rowing",
        "distance_m": 1234.6,
        "strokes": 50,
        "elapsed_s": 300.2,
        "stroke_rate_spm": 24.5,
        "pace_s_per_500m": 121.4,
        "power_w": 180.4,
        "heart_rate_bpm": 140,
        "heart_rate_source": "ble_strap",
    }
    st = page_status(status(m), None, now=WALL + 0.25)
    assert st["stage"] == "connected" and st["pulley"] == "SmartRow" and st["rowing"] and st["age_s"] == 0.2
    assert st["metrics"] == {
        "elapsed_s": 300,
        "distance_m": 1235,
        "stroke_count": 50,
        "power_w": 180,
        "stroke_rate_spm": 24.5,
        "pace_s_per_500m": 121,
        "heart_rate_bpm": 140,
        "temperature_c": None,
    }
    assert st["heart_rate"] == {"name": "Bluetooth strap", "connected": True}
    assert st["coach"] is None and st["coach_note"] == COACH_OFF

    waiting = page_status(status(None, connected=False, name="WaterRower S4"), lambda: None, now=WALL)
    assert "handle" in waiting["wake"] and "monitor" in waiting["wake"]  # any rower
    assert "key" in page_status(status(None, connected=False), None, now=WALL, kind="s4")["wake"]
    assert waiting["stage"] == "searching" and waiting["coach_note"] == COACH_WAITING
    assert waiting["metrics"]["stroke_count"] == 0 and waiting["heart_rate"] is None


def test_page_status_with_the_coach_rowing():
    out = CoachOutput(ftp_w=185)
    assert out.page_state() is None
    r = Rower(out)
    out.clock = lambda: r.t
    r.row(200, 105)
    state = out.page_state()
    assert state is not None and state["mode"] == "steady" and len(state["stroke_curve"]) == 24
    st = page_status(status(), out.page_state, now=WALL)
    json.dumps(st)  # what the page gets
    assert st["coach"]["power_bands"] and st["coach_note"] is None
    assert st["coach"]["seat_sensor"] is False  # the page shows the pulley's rhythm bar
    for port, there in ((None, False), ("pod not found", False), ("pod AA, resting until you row", True)):
        out.seat = SimpleNamespace(port=port)
        assert out.page_state()["seat_sensor"] is there


def test_routes(tmp_path):
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    from oarlink import settings as settings_mod
    from oarlink.web import WebServer

    session_id, out = rowed_session(tmp_path)
    s = settings_mod.Settings()
    server = WebServer(
        status=lambda: status(),
        settings=s,
        settings_path=tmp_path / "settings.toml",
        restart=lambda: None,
        coach=out.page_state,
        sessions_dir=tmp_path,
    )

    async def go():
        async with TestClient(TestServer(server.app)) as client:
            log_in(server, client)
            page = await (await client.get("/")).text()
            assert '<script src="/coach.js">' in page and 'href="/settings"' in page
            files = ("/coach.js", "/coach.css", "/sw.js", "/icon-192.png", "/settings.js", "/settings.css")
            for path in files:
                assert (await client.get(path)).status == 200, path
            assert 'src="/settings.js"' in await (await client.get("/settings")).text()
            manifest = await (await client.get("/manifest.webmanifest")).json(content_type=None)
            assert manifest["start_url"] == "/"
            assert manifest["display"] == "fullscreen"  # the installed app starts without any bars
            st = await (await client.get("/status.json")).json()
            assert st["coach"]["mode"] == "steady" and st["stage"] == "connected"
            (entry,) = await (await client.get("/sessions.json")).json()
            assert entry["id"] == session_id
            one = await (await client.get(f"/session/{session_id}.json")).json()
            assert one["intervals"][0]["intensity"] == "Moderate"
            assert len(await (await client.get(f"/strokes/{session_id}.json")).json()) == 250
            assert (await client.get("/session/nope.json")).status == 404
            progress = await (await client.get("/progress.json?weeks=4000")).json()
            assert progress["weeks"] is None
            csp = (await client.get("/")).headers["Content-Security-Policy"]
            assert "script-src" not in csp and "'unsafe-inline'" in csp.split("style-src")[1].split(";")[0]

    asyncio.run(go())


def test_page_status_carries_an_apps_targets():
    s = status({"state": "rowing"})
    s["outputs"] = {
        "Bluetooth": {"devices": [{"label": "FTMS rower", "targets": ["distance 2000 m: 1500 m to go"]}]},
        "coach": {"mode": "steady"},
    }
    assert page_status(s, None, now=WALL)["app_targets"] == ["FTMS rower: distance 2000 m: 1500 m to go"]
    assert page_status(status({"state": "rowing"}), None, now=WALL)["app_targets"] == []


def test_progress_has_the_time_per_zone_each_week(tmp_path):
    """Open point 10 (21 Dec 2026): from the saved strokes, with the session's zones."""
    import time as _time

    from oarlink import recording
    from oarlink.session_views import SessionViews

    sid = "2026-12-21T090000"
    rows = [[i * 3.0, i * 10, i, 20, 130 if i < 100 else 230, 125, 140, 125] for i in range(200)]
    bands = [
        ["Recovery", None, 104],
        ["Easy", 104, 159],
        ["Moderate", 159, 212],
        ["Challenging", 212, 268],
        ["Max", 268, None],
    ]
    recording.write_json(
        recording.session_path(tmp_path, sid),
        {
            "version": 2,
            "id": sid,
            "source": "SmartRow",
            "started_at": _time.time() - 3600,
            "ended_at": _time.time() - 3000,
            "complete": True,
            "columns": recording.COLUMNS,
            "rows": rows,
            "totals": {"distance_m": 2000, "strokes": 200},
            "coach": {"strokes": 200, "rowing_s": 600, "power_bands": bands, "intervals": [], "findings": []},
        },
    )
    weeks = SessionViews(tmp_path).progress(weeks=2)["by_week"]
    zones = next(w for w in weeks if w["sessions"])["power_zones_s"]
    assert zones == {"Easy": 300, "Challenging": 297}  # 100 strokes of 3 s each, the last has no next


def test_block_titles_are_headings_and_names_are_read_out():
    """23 Dec 2026, trying screen readers: Sessions and Progress had no headings to jump between, and
    the technique tiles' "off target" stood on plain divs, where a name is not read out."""
    web = Path(recording.__file__).parent / "web"
    page = (web / "coach.html").read_text(encoding="utf-8")
    pages = page[page.index('<section id="session">') : page.index('<section id="classes">')]
    titles = re.findall(r'<div class="(?:label|sesstitle)"[^>]*>', pages)
    assert len(titles) > 5
    assert [t for t in titles if 'role="heading"' not in t] == []
    for file in [*web.glob("*.html"), *web.glob("*.js")]:
        named = re.findall(r"<(?:div|span)\b[^>]*aria-label=[^>]*>", file.read_text(encoding="utf-8"))
        assert [t for t in named if "role=" not in t] == [], file.name


def test_the_cue_sits_in_the_banner_and_done_keeps_its_place():
    """24 Dec 2026, David: a bar of its own for the cue took the curve's height, and at a pause the
    Full screen and Alerts buttons came in and pushed Done to the right."""
    html = (WEB / "coach.html").read_text(encoding="utf-8")
    banner = html[html.index('id="rBanner"') : html.index('id="rBanner"') + 400].split("</div></div>")[0]
    assert 'id="rCue"' in banner
    buttons = [html.index(f'id="{b}"') for b in ("alertsBtn", "drillTag", "doneBtn", "menuBtn")]
    assert buttons == sorted(buttons)  # what comes and goes stands before what stays


def test_the_silent_video_keeps_the_screen_on():
    """25 Dec 2026: the tablet went dark in the middle of a row. Chrome counts a muted video only over
    20 % of the view, Safari only one that has sound on and doesn't loop."""
    js = coach_js()
    assert "muted: !SAFARI, loop: !SAFARI" in js
    style = js[js.index("awakeVideo.style.cssText") :].split("\n")[0]
    assert "width:100%;height:100%" in style and "pointer-events:none" in style


def test_the_two_quarter_charts_share_one_scale():
    """25 Dec 2026, David: at each place in the drive the scale jumped, so the force there didn't show."""
    js = coach_js()
    assert "chartArea(cv, top, 0, !!newton)" in js and "chartArea(pv, top, 0, !!newton)" in js


def test_the_screen_stays_on_only_while_rowing():
    """25 Dec 2026, David: not while waiting for the rower or when the Pi can't be reached."""
    js = coach_js()
    assert "if (st.rowing) awakeUntil = performance.now() / 1000" in js
    assert "else if (st.session && !st.session.session) awakeUntil = 0;" in js
    assert "clearTimeout(timer);\n    stayAwake();" in js  # after a failed look at the Pi as well
    assert "\nkeepAwake();" not in js and "\nawakeByVideo();" not in js  # not when the page opens


def test_the_live_clocks_run_between_two_answers():
    """24 Dec 2026, David: a second took 0.75 to 1.25 s, drawn only when an answer came in."""
    js = coach_js()
    assert "clocksNow(state) !== clocksDrawn" in js and "if (ticked) render();" in js
    assert "fmtTime(effort.elapsed_s)" not in js and "fmtTime(live.elapsed_s)" not in js


def test_the_voice_says_looks_good_once():
    js = coach_js()
    assert "text === CUES.good[0] || now - lastSaid.at < VOICE_REPEAT_S" in js


def test_the_parts_of_the_stroke_are_named_by_what_you_do():
    """25 Dec 2026, David: legs, body, still, slide didn't explain itself."""
    js = coach_js()
    assert 'body: ["body + arms", "body"], parked: ["hands away", "away"]' in js and '"still"' not in js


def test_done_asks_for_a_second_tap():
    js = coach_js()
    assert "if (!doneTimer) return askDone(true);" in js


def test_the_intervals_come_with_the_first_one():
    """24 Dec 2026, David: he seldom rows them; the empty table was a waste of the screen."""
    js = coach_js()
    assert "if (live || items.length) lapsOf = now;" in js
    assert 'classList.toggle("with-history", !!coach && lapsOf === now)' in js

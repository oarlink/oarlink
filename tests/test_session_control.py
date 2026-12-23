"""Drills, Discard and Done on the coach page (session_control.py, recording.py)."""

import asyncio
import json

import pytest
from test_coach import Rower

from oarlink import coach_report, recording, session_views
from oarlink.outputs.coach import CoachOutput
from oarlink.session_control import SessionControl

WALL = 1_800_000_000.0


def rowing(tmp_path):
    out = CoachOutput(ftp_w=185, sessions_dir=tmp_path)
    rec = recording.Recorder(tmp_path, wall_clock=lambda: WALL + r.t, coach_summary=out.summary)
    r = Rower(out, rec)
    out.clock = lambda: r.t
    return r, rec, out, SessionControl(rec, out.new_session)


def test_drills_are_saved_without_the_analysis(tmp_path):
    r, rec, _out, control = rowing(tmp_path)
    assert control.act("drill", True)["drill"] and control.status() == {
        "session": None,
        "strokes": 0,
        "drill": True,
    }
    r.row(200, 105)
    r.row(30, 150, skew=0.7)
    assert control.status()["drill"] and control.status()["session"] == rec.id
    session_id = control.act("finish")["session"]
    record = recording.read(tmp_path, session_id)
    assert record["complete"] and record["drill"]
    assert record["coach"]["intervals"] == [] and record["coach"]["findings"] == [recording.DRILL_TEXT]
    assert "fresh_easy" not in record["coach"] and record["coach"]["strokes"] == 230
    assert coach_report.report(record).endswith(recording.DRILL_TEXT)
    assert "drills" in coach_report.note_for(record)["name"]
    assert session_views.view(record)["drill"]
    assert not control.status()["drill"]  # the next session is not drills


def test_done_saves_at_once_and_rowing_on_is_a_new_session(tmp_path):
    saved = []
    r, rec, out, control = rowing(tmp_path)
    rec.on_saved = saved.append
    r.row(200, 105)
    first = control.act("finish")["session"]
    assert saved == [first] and recording.read(tmp_path, first)["complete"]
    assert out.coach.strokes_total == 0  # the coach starts afresh
    r.row(40, 105)
    assert rec.id is not None and rec.id != first
    assert control.act("finish")["session"] is not None
    assert control.act("finish")["session"] is None  # nothing being rowed


def test_discard_moves_the_session_and_its_files_aside(tmp_path):
    r, rec, _out, control = rowing(tmp_path)
    r.row(100, 105)
    session_id = rec.id
    rec._write_beside()
    (tmp_path / f"{session_id}.uploads.json").write_text(json.dumps({"strava": {"activity_id": 5}}))
    (tmp_path / f"{session_id}.seat.csv").write_text("t,cm\n")
    result = control.act("discard")
    assert result == {"action": "discard", "session": session_id, "uploaded": ["strava"]}
    # not deleted: moved to the discarded folder, with what was rowed since the last save
    assert [p.name for p in tmp_path.iterdir()] == [recording.DISCARDED] and rec.id is None
    kept = sorted(p.name for p in (tmp_path / recording.DISCARDED).iterdir())
    assert kept == [f"{session_id}.json", f"{session_id}.seat.csv", f"{session_id}.uploads.json"]
    moved = json.loads((tmp_path / recording.DISCARDED / f"{session_id}.json").read_text())
    assert moved["discarded"] and len(moved["rows"]) == 100
    asyncio.run(rec.stop())
    assert recording.list_ids(tmp_path) == []
    with pytest.raises(ValueError):
        control.act("explode")


def test_the_page_needs_a_login_for_them(tmp_path):
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    from oarlink import settings as settings_mod
    from oarlink.web import WebServer, hash_pin

    r, rec, _out, control = rowing(tmp_path)
    s = settings_mod.Settings()
    s.web.pin_hash = hash_pin("4321")
    server = WebServer(
        status=lambda: {"time": WALL, "source": {"name": "SmartRow", "connected": True}, "metrics": None},
        settings=s,
        settings_path=tmp_path / "settings.toml",
        restart=lambda: None,
        sessions_dir=tmp_path,
        session_control=control,
    )
    r.row(40, 105)

    async def go():
        async with TestClient(TestServer(server.app)) as client:
            h = {"Origin": str(client.make_url("")).rstrip("/")}
            assert (await client.get("/status.json")).status == 401
            assert (await client.post("/api/session", json={"action": "discard"}, headers=h)).status == 401
            assert (await client.post("/api/login", json={"pin": "4321"}, headers=h)).status == 200
            st = await (await client.get("/status.json")).json()
            assert st["session"]["session"] == rec.id and not st["drill"]
            bad = await client.post("/api/session", json={"action": "nope"}, headers=h)
            assert bad.status == 400
            r1 = await (
                await client.post("/api/session", json={"action": "drill", "on": True}, headers=h)
            ).json()
            assert r1["ok"] and r1["drill"]
            assert (await (await client.get("/status.json")).json())["drill"]
            r2 = await (await client.post("/api/session", json={"action": "finish"}, headers=h)).json()
            assert r2["session"] is not None

    asyncio.run(go())
    assert recording.read(tmp_path, recording.list_ids(tmp_path)[0])["drill"]


def test_the_page_gets_the_sessions_own_time_and_metres(tmp_path):
    """19 Dec 2026: after Done the page kept counting the rower's time since it connected."""
    r, _rec, _out, control = rowing(tmp_path)
    r.row(200, 105)
    during = control.status()
    assert during["elapsed_s"] > 0 and during["distance_m"] > 0
    control.act("finish")
    after = control.status()
    assert after["session"] is None and "elapsed_s" not in after and "distance_m" not in after


def test_delete_a_saved_session(tmp_path):
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    from oarlink import settings as settings_mod
    from oarlink.web import WebServer, hash_pin

    r, rec, _out, control = rowing(tmp_path)
    r.row(100, 105)
    old = control.act("finish")["session"]
    (tmp_path / f"{old}.uploads.json").write_text("{}")
    (tmp_path / f"{old}.pod.csv").write_text("t\n")
    r.row(100, 105)
    rec._write_beside()
    s = settings_mod.Settings()
    s.web.pin_hash = hash_pin("4321")
    server = WebServer(
        status=lambda: {"time": WALL, "source": {"name": "SmartRow", "connected": True}, "metrics": None},
        settings=s,
        settings_path=tmp_path / "settings.toml",
        restart=lambda: None,
        sessions_dir=tmp_path,
        session_control=control,
    )

    async def go():
        async with TestClient(TestServer(server.app)) as client:
            h = {"Origin": str(client.make_url("")).rstrip("/")}

            async def delete(session):
                return await client.post("/api/session/delete", json={"session": session}, headers=h)

            assert (await delete(old)).status == 401
            await client.post("/api/login", json={"pin": "4321"}, headers=h)
            for wrong in ("", "../settings", "2020-01-01T000000", None):
                assert (await delete(wrong)).status == 404
            assert (await delete(rec.id)).status == 409  # still being rowed
            assert (await delete(old)).status == 200
            assert old not in [x["id"] for x in await (await client.get("/sessions.json")).json()]
            assert (await client.get(f"/session/{old}.json")).status == 404
            assert (await delete(old)).status == 404

    asyncio.run(go())
    # moved with everything that belongs to it, so it can be put back
    kept = sorted(p.name for p in (tmp_path / recording.DISCARDED).iterdir())
    assert kept == [f"{old}.json", f"{old}.pod.csv", f"{old}.uploads.json"]


def test_a_session_that_cannot_be_moved_stays_whole(tmp_path, monkeypatch):
    name = "2026-12-23T101500"
    (tmp_path / f"{name}.json").write_text("{}")
    (tmp_path / f"{name}.pod.csv").write_text("t\n")

    def refuse(self, target):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(type(tmp_path), "replace", refuse)
    assert [n for n, _ in recording.move_aside(tmp_path, name)] == [f"{name}.json"]
    assert (tmp_path / f"{name}.pod.csv").exists()

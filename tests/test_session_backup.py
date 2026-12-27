"""All sessions in one zip and back, and the digests that make a long list quick (25 Dec 2026)."""

import asyncio
import io
import json
import os
import shutil
import threading
import zipfile

import pytest
from test_coach_page import rowed_session
from test_web import run

from oarlink import recording, session_backup
from oarlink.session_backup import BackupError
from oarlink.session_digests import FILE
from oarlink.session_views import SessionViews


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    out.seek(0)
    return out


def with_session(directory):
    directory.mkdir(exist_ok=True)
    session_id, _ = rowed_session(directory)
    (directory / f"{session_id}.uploads.json").write_text('{"strava": {"activity_id": 1}}')
    (directory / f"{session_id}.seat.csv").write_bytes(b"t,cm\n0,10\n")
    return session_id


def test_a_copy_goes_out_and_comes_back(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    session_id = with_session(old)
    out = io.BytesIO()
    session_backup.write_zip(old, out)
    assert session_backup.restore(new, out) == {"added": 1, "already": 0, "unreadable": 0}
    for name in (f"{session_id}.json", f"{session_id}.uploads.json"):
        assert (new / name).read_bytes() == (old / name).read_bytes()
    assert not (new / f"{session_id}.seat.csv").exists()  # raw data only when asked for
    assert not list(new.glob("*.tmp"))
    assert session_backup.restore(new, out) == {"added": 0, "already": 1, "unreadable": 0}

    raw = io.BytesIO()
    session_backup.write_zip(old, raw, raw=True)
    assert f"{session_id}.seat.csv" in zipfile.ZipFile(raw).namelist()
    has = session_backup.contents(old)
    assert has["sessions"] == 1 and has["bytes"] > 0 and has["raw_bytes"] == 10


def test_a_zip_can_not_write_outside_the_folder_or_over_a_session(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    session_id = with_session(old)
    good = (old / f"{session_id}.json").read_bytes()
    wrong = {
        "../2026-01-01T100000.json": b"{}",  # not a session
        f"some folder/{session_id}.json": good,  # repacked on a computer: fine
        f"{session_id}.uploads.json": b"no json",
        "../../evil.sh": b"x",
        "settings.toml": b"x",
    }
    assert session_backup.restore(new, zipped(wrong)) == {"added": 1, "already": 0, "unreadable": 1}
    assert [p.name for p in new.iterdir()] == [f"{session_id}.json"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["new", "old"]


def test_what_is_no_copy_is_said_so(tmp_path):
    with pytest.raises(BackupError, match="not a zip"):
        session_backup.restore(tmp_path, io.BytesIO(b"hello"))
    with pytest.raises(BackupError, match="no Oarlink sessions"):
        session_backup.restore(tmp_path, zipped({"holiday.jpg": b"x"}))


def test_a_full_card_leaves_no_half_session(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    session_id = with_session(old)
    out = io.BytesIO()
    session_backup.write_zip(old, out)
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: usage._replace(free=1000))
    with pytest.raises(BackupError, match="not enough room"):
        session_backup.restore(new, out)
    assert not (new / f"{session_id}.json").exists() and not list(new.glob("*.tmp"))


def test_the_page_downloads_and_puts_back(tmp_path):
    sessions = tmp_path / "sessions"
    session_id = with_session(sessions)

    async def scenario(client, origin):
        h = {"Origin": origin, "Content-Type": "application/zip"}
        assert (await (await client.get("/api/sessions/contents")).json())["sessions"] == 1
        r = await client.get("/api/sessions/backup")
        assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
        assert r.headers["X-Frame-Options"] == "SAMEORIGIN"
        data = await r.read()
        assert f"{session_id}.json" in zipfile.ZipFile(io.BytesIO(data)).namelist()
        recording.session_path(sessions, session_id).unlink()
        r = await client.post("/api/sessions/restore", data=data, headers=h)
        assert r.status == 200 and (await r.json())["added"] == 1
        assert [s["id"] for s in await (await client.get("/sessions.json")).json()] == [session_id]
        r = await client.post("/api/sessions/restore", data=b"hello", headers=h)
        assert r.status == 400 and "not a zip" in (await r.json())["error"]
        # not from another site, and not as a plain form or JSON
        evil = {**h, "Origin": "http://evil.example"}
        assert (await client.post("/api/sessions/restore", data=data, headers=evil)).status == 403
        assert (await client.post("/api/sessions/restore", json={}, headers={"Origin": origin})).status == 415
        assert (await client.post("/api/restart", data=data, headers=h)).status == 415

    run(scenario, tmp_path, sessions_dir=sessions, logged_in=True)


def test_a_download_nobody_takes_is_let_go(tmp_path, monkeypatch):
    """A tablet out of reach halfway: the thread that makes the zip waited for it for good. The browser
    must not take the half it has for the whole."""
    import aiohttp

    from oarlink import web as web_mod

    sessions = tmp_path / "sessions"
    session_id = with_session(sessions)
    (sessions / f"{session_id}.seat.csv").write_bytes(os.urandom(24_000_000))  # more than the buffers hold
    monkeypatch.setattr(web_mod._Outgoing, "PATIENCE_S", 0.5)
    write_zip, ended = session_backup.write_zip, threading.Event()

    def watched(*args):
        try:
            write_zip(*args)
        finally:
            ended.set()

    monkeypatch.setattr(session_backup, "write_zip", watched)

    async def scenario(client, _origin):
        r = await client.get("/api/sessions/backup?raw=1")
        assert r.status == 200
        assert await asyncio.to_thread(ended.wait, 10)
        with pytest.raises((aiohttp.ClientError, ConnectionError)):
            await r.read()
        assert (await client.get("/api/sessions/contents")).status == 200

    run(scenario, tmp_path, sessions_dir=sessions, logged_in=True)


def test_the_copy_needs_a_login(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin, "Content-Type": "application/zip"}
        assert (await client.get("/api/sessions/backup")).status == 401
        assert (await client.post("/api/sessions/restore", data=b"x", headers=h)).status == 401

    run(scenario, tmp_path, sessions_dir=tmp_path / "sessions")


def test_the_list_reads_each_session_once_also_over_a_restart(tmp_path, monkeypatch):
    session_id, _ = rowed_session(tmp_path)
    first = SessionViews(tmp_path)
    listed, progress = first.list_sessions(), first.progress()
    assert [s["id"] for s in listed] == [session_id]

    def no_reading(*_a):
        raise AssertionError("read again")

    with monkeypatch.context() as m:
        m.setattr(recording, "read", no_reading)
        again = SessionViews(tmp_path)
        assert again.list_sessions() == listed
        assert json.loads(json.dumps(again.progress())) == json.loads(json.dumps(progress))

    (tmp_path / FILE).write_bytes(b"not a database, or a broken one" * 50)  # thrown away: made again
    assert SessionViews(tmp_path).list_sessions() == listed
    recording.session_path(tmp_path, session_id).unlink()
    assert SessionViews(tmp_path).list_sessions() == []

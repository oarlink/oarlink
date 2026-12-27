"""Uploads to intervals.icu and Strava, against a stand-in for both on localhost."""

import asyncio
import base64
import os
import threading
import time

import pytest

pytest.importorskip("aiohttp")
import aiohttp
from aiohttp import web

from oarlink import recording, uploads
from oarlink.uploads import IntervalsIcu, Strava, Uploader

NOW = time.time()


def save_session(directory, session_id, ended_at=NOW - 60, complete=True, source="SmartRow"):
    record = {
        "version": 1,
        "id": session_id,
        "source": source,
        "started_at": ended_at - 600,
        "ended_at": ended_at,
        "complete": complete,
        "totals": {"distance_m": 2000.0, "strokes": 3, "elapsed_s": 600.0, "kcal": 100},
        "columns": recording.COLUMNS,
        "rows": [[0.0, 10.0, 1, 24.0, 150, 120.0, 140, 118.0], [2.5, 20.0, 2, 24.0, 150, 120.0, 141, 118.0]],
        "force_curves": {},
    }
    recording.write_json(directory / f"{session_id}.json", record)


def day_id(epoch, suffix="0800"):
    return time.strftime("%Y-%m-%dT", time.localtime(epoch)) + suffix + "00"


class FakeServices:
    def __init__(self):
        self.calls = []
        self.intervals_status = 200
        self.strava_upload = {"id": 7, "activity_id": None, "error": None}
        self.app = web.Application()
        self.app.router.add_post("/icu/athlete/0/activities", self.icu_upload)
        self.app.router.add_put("/icu/activity/{id}", self.icu_rename)
        self.app.router.add_post("/icu/athlete/0/events", self.icu_event)
        self.app.router.add_get("/icu/activity/{id}/streams.json", self.icu_streams)
        self.app.router.add_put("/icu/activity/{id}/intervals", self.icu_intervals)
        self.stream_ready_after = 0  # empty answers before the time stream is there
        self.app.router.add_post("/strava/token", self.strava_token)
        self.app.router.add_post("/strava/uploads", self.strava_post)
        self.app.router.add_get("/strava/uploads/{id}", self.strava_poll)

    async def icu_upload(self, request):
        form = await request.post()
        self.calls.append(
            ("icu", request.headers["Authorization"], form["file"].filename, len(form["file"].file.read()))
        )
        if self.intervals_status != 200:
            return web.Response(status=self.intervals_status, text="no")
        return web.json_response({"id": "i42"})

    async def icu_rename(self, request):
        self.calls.append(("icu-name", request.match_info["id"], (await request.json())["name"]))
        return web.json_response({})

    async def icu_event(self, request):
        self.calls.append(("icu-note", request.query.get("upsertOnUid"), await request.json()))
        return web.json_response({"id": 99})

    async def icu_streams(self, request):
        self.calls.append(("icu-streams", request.query.get("types")))
        if self.stream_ready_after > 0:
            self.stream_ready_after -= 1
            return web.json_response([])
        return web.json_response([{"type": "time", "data": list(range(0, 600))}])

    async def icu_intervals(self, request):
        self.calls.append(("icu-intervals", request.query.get("all"), await request.json()))
        return web.json_response({})

    async def strava_token(self, request):
        form = await request.post()
        self.calls.append(("token", form["grant_type"], form["refresh_token"]))
        return web.json_response({"access_token": "new", "expires_at": NOW + 21600, "refresh_token": "r2"})

    async def strava_post(self, request):
        form = await request.post()
        self.calls.append(
            (
                "strava",
                request.headers["Authorization"],
                form["data_type"],
                form["external_id"],
                form["trainer"],
            )
        )
        return web.json_response({"id": 7, "activity_id": None, "error": None})

    async def strava_poll(self, request):
        return web.json_response(self.strava_upload)


async def with_services(test):
    fake = FakeServices()
    runner = web.AppRunner(fake.app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        async with aiohttp.ClientSession() as http:
            return await test(fake, f"http://127.0.0.1:{port}", http)
    finally:
        await runner.cleanup()


def test_intervals_upload_names_it_and_notes_it_once(tmp_path):
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k3y", "since": NOW - 3600})
    old, new = day_id(NOW - 30 * 86400), day_id(NOW)
    save_session(tmp_path, old, ended_at=NOW - 30 * 86400)  # too old to go by itself
    save_session(tmp_path, new)

    async def test(fake, base, http):
        icu = IntervalsIcu(tmp_path / "intervals.json", api=f"{base}/icu")
        up = Uploader(tmp_path, [icu])
        assert up.pending(icu) == [new]
        await up.check(http)
        await up.check(http)  # noted: not sent twice
        return fake.calls, up.status()

    calls, status = asyncio.run(with_services(test))
    auth = "Basic " + base64.b64encode(b"API_KEY:k3y").decode()
    assert calls[0][:3] == ("icu", auth, f"oarlink-{new}.fit") and calls[0][3] > 100
    assert calls[1] == ("icu-name", "i42", "Indoor rowing 2000 m in 10 min")
    assert len(calls) == 2
    assert uploads.read_marks(tmp_path, new)["intervals"]["activity_id"] == "i42"
    assert status["intervals.icu"] == {"set_up": True, "last": f"session {new} sent"}


def test_trouble_holds_off_or_counts_tries(tmp_path):
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k", "since": 0})
    session = day_id(NOW)
    save_session(tmp_path, session)

    async def test(fake, base, http):
        icu = IntervalsIcu(tmp_path / "intervals.json", api=f"{base}/icu")
        clock = [NOW]
        up = Uploader(tmp_path, [icu], clock=lambda: clock[0])
        fake.intervals_status = 503
        await up.check(http)
        unreachable = (uploads.read_marks(tmp_path, session), len(fake.calls))
        await up.check(http)  # held off: no new call
        held = len(fake.calls)
        clock[0] += 601
        fake.intervals_status = 400
        for _ in range(uploads.GIVE_UP_AFTER + 2):
            await up.check(http)
        return unreachable, held, len(fake.calls), up.pending(icu)

    unreachable, held, calls, pending = asyncio.run(with_services(test))
    assert unreachable == ({}, 1) and held == 1
    assert calls == 1 + uploads.GIVE_UP_AFTER and pending == []
    assert uploads.read_marks(tmp_path, session)["intervals"]["tries"] == uploads.GIVE_UP_AFTER


def test_strava_renews_the_token_uploads_and_takes_a_duplicate_as_done(tmp_path):
    secret = tmp_path / "strava.json"
    uploads.save_secret(
        secret,
        {"client_id": "1", "client_secret": "s", "access_token": "old", "refresh_token": "r1",
         "expires_at": NOW - 10, "since": 0},
    )  # fmt: skip
    first, second = day_id(NOW, "0700"), day_id(NOW, "0900")
    save_session(tmp_path, first)
    save_session(tmp_path, second)
    save_session(tmp_path, day_id(NOW, "1000"), complete=False)  # still rowing: not yet

    async def test(fake, base, http):
        strava = Strava(secret, api=f"{base}/strava", token_url=f"{base}/strava/token", poll_s=0.01)
        up = Uploader(tmp_path, [strava])
        fake.strava_upload = {"id": 7, "activity_id": 2**60, "activity_id_str": str(2**60), "error": None}
        await up.send(http, strava, first)
        fake.strava_upload = {"id": 8, "activity_id": None, "error": "duplicate of activity 5"}
        await up.check(http)
        return fake.calls, up.pending(strava)

    calls, pending = asyncio.run(with_services(test))
    assert calls[0] == ("token", "refresh_token", "r1")
    assert calls[1] == ("strava", "Bearer new", "fit", f"oarlink-{first}", "1")
    assert [c[0] for c in calls] == ["token", "strava", "strava"]  # the new token is kept
    assert uploads.read_secret(secret)["refresh_token"] == "r2"
    assert uploads.read_marks(tmp_path, first)["strava"]["activity_id"] == str(2**60)
    assert "duplicate" in uploads.read_marks(tmp_path, second)["strava"]
    assert pending == []


def test_strava_setup_helpers():
    url = uploads.strava_authorize_url("123")
    assert url.startswith(uploads.STRAVA_AUTHORIZE_URL) and "activity%3Awrite" in url
    assert uploads.strava_code_from(
        "http://localhost/exchange_token?state=&code=abc&scope=read,activity:write"
    ) == (
        "abc",
        "read,activity:write",
    )
    assert uploads.strava_code_from("abc") == ("abc", "")
    assert uploads.strava_code_from("http://localhost/exchange_token?error=access_denied") == (None, "")


def test_not_set_up_means_nothing_pending(tmp_path):
    save_session(tmp_path, day_id(NOW))
    up = Uploader(tmp_path, [IntervalsIcu(tmp_path / "none.json")])
    assert up.pending(up.destinations[0]) == []
    assert up.status() == {"intervals.icu": {"set_up": False, "last": ""}}


def test_a_played_back_session_is_never_sent(tmp_path):
    """16 Dec 2026: a recording played back on the Pi went to intervals.icu and Strava as rowed."""
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k3y", "since": NOW - 3600})
    rowed, played = day_id(NOW, "0700"), day_id(NOW, "0800")
    save_session(tmp_path, rowed)
    save_session(tmp_path, played, source="replay:smartrow_replay.log")
    up = Uploader(tmp_path, [IntervalsIcu(tmp_path / "intervals.json")])
    assert up.pending(up.destinations[0]) == [rowed]


def test_intervals_as_a_calendar_note(tmp_path):
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k3y", "since": NOW - 3600})
    new = day_id(NOW)
    save_session(tmp_path, new)

    async def test(fake, base, http):
        icu = IntervalsIcu(tmp_path / "intervals.json", api=f"{base}/icu", mode="note")
        up = Uploader(tmp_path, [icu])
        await up.check(http)
        await up.check(http)  # noted: not sent twice
        return fake.calls

    (call,) = asyncio.run(with_services(test))
    kind, upsert, note = call
    assert kind == "icu-note" and upsert == "true"
    assert note["category"] == "NOTE" and note["uid"] == f"oarlink-{new}"
    assert note["start_date_local"].endswith("T00:00:00") and note["name"].startswith("Oarlink: 10:00")
    assert "2.00 km" in note["name"] and note["description"].startswith("Rowed with Oarlink")
    assert uploads.read_marks(tmp_path, new)["intervals"]["event_id"] == "99"


def test_intervals_marks_the_coach_efforts_as_its_intervals(tmp_path):
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k3y", "since": NOW - 3600})
    new = day_id(NOW)
    save_session(tmp_path, new)
    record = recording.read(tmp_path, new)
    record["coach"] = {
        "intervals": [
            {"index": 1, "started_at_s": 100.0, "duration_s": 60.0, "intensity": "Moderate"},
            {
                "index": 2,
                "started_at_s": 200.0,
                "duration_s": 30.0,
                "intensity": "Recovery",
            },  # not work: left out
            {"index": 3, "started_at_s": 300.0, "duration_s": 90.0, "intensity": "Challenging"},
        ]
    }
    recording.write_json(tmp_path / f"{new}.json", record)

    async def test(fake, base, http):
        fake.stream_ready_after = 1  # the stream comes on the second look
        icu = IntervalsIcu(tmp_path / "intervals.json", api=f"{base}/icu", stream_wait_s=0.01)
        await Uploader(tmp_path, [icu]).check(http)
        return fake.calls

    calls = asyncio.run(with_services(test))
    kinds = [c[0] for c in calls if c[0] != "icu-name"]  # this bare summary has no report to name it by
    assert kinds == ["icu", "icu-streams", "icu-streams", "icu-intervals"]
    _, everything, marks = calls[-1]
    assert everything == "true"
    assert marks == [
        {"start_index": 100, "end_index": 160, "type": "WORK", "label": "Moderate"},
        {"start_index": 300, "end_index": 390, "type": "WORK", "label": "Challenging"},
    ]


def test_work_intervals_never_overlap():
    record = {
        "columns": recording.COLUMNS,
        "rows": [[0.0, 10.0, 1, 24.0, 150, 120.0, 140, 118.0]],
        "coach": {
            "intervals": [
                {"started_at_s": 10.0, "duration_s": 30.0, "intensity": "Max"},
                {"started_at_s": 35.0, "duration_s": 30.0, "intensity": "Max"},
            ]
        },
    }
    marks = uploads.work_intervals(record, [float(t) for t in range(100)])
    assert [(m["start_index"], m["end_index"]) for m in marks] == [(10, 34), (35, 65)]
    assert uploads.work_intervals(record, []) == []


def test_a_session_turned_down_says_so_and_goes_again_when_asked(tmp_path):
    """23 Dec 2026: after five tries a failed upload was silently given up."""
    from oarlink import session_views

    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k", "since": 0})
    session = day_id(NOW)
    save_session(tmp_path, session)

    async def test(fake, base, http):
        icu = IntervalsIcu(tmp_path / "intervals.json", api=f"{base}/icu")
        clock = [NOW]
        up = Uploader(tmp_path, [icu], clock=lambda: clock[0])
        fake.intervals_status = 400
        await up.check(http)
        first = session_views.SessionViews(tmp_path).session(session)["uploads"]["failed"]
        for _ in range(uploads.GIVE_UP_AFTER):
            await up.check(http)
        last = session_views.SessionViews(tmp_path).session(session)["uploads"]["failed"]
        clock[0] += 30 * 86400  # a month later, asked for on the page
        assert up.pending(icu) == []
        fake.intervals_status = 200
        assert up.again(session) == ["intervals.icu"] and up.pending(icu) == [session]
        await up.check(http)
        assert up.pending(icu) == [] and up.again(session) == []
        return first, last, session_views.SessionViews(tmp_path).session(session)["uploads"]

    first, last, sent = asyncio.run(with_services(test))
    assert first[0]["name"] == "intervals.icu" and "HTTP 400" in first[0]["error"] and first[0]["trying"]
    assert last[0]["tries"] == uploads.GIVE_UP_AFTER and not last[0]["trying"]
    assert sent["intervals_activity"] and sent["failed"] == []


def test_a_refused_key_is_a_problem_until_it_is_linked_again(tmp_path):
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k", "since": 0})
    save_session(tmp_path, day_id(NOW))

    async def test(fake, base, http):
        icu = IntervalsIcu(tmp_path / "intervals.json", api=f"{base}/icu")
        up = Uploader(tmp_path, [icu], clock=lambda: NOW)
        assert up.problems() == []
        fake.intervals_status = 401
        await up.check(http)
        said = up.problems()
        up.use([icu])
        return said, up.problems()

    said, after = asyncio.run(with_services(test))
    assert len(said) == 1 and "intervals.icu" in said[0] and "Settings" in said[0] and after == []


def test_a_session_with_an_old_date_in_its_id_still_goes(tmp_path):
    """Rowed before the Pi got the time: the id says last month, the file and its times say today."""
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k", "since": 0})
    old = day_id(NOW - 30 * 86400)
    save_session(tmp_path, old)  # ended_at: now
    icu = IntervalsIcu(tmp_path / "intervals.json")
    path = recording.session_path(tmp_path, old)
    os.utime(path, (NOW, NOW))
    assert Uploader(tmp_path, [icu], clock=lambda: NOW).pending(icu) == [old]
    os.utime(path, (NOW - 30 * 86400,) * 2)
    assert Uploader(tmp_path, [icu], clock=lambda: NOW).pending(icu) == []


def test_the_file_and_its_texts_are_made_beside_the_radios(tmp_path, monkeypatch):
    """1.6 s on a Pi 3: made in the event loop, the rower and the watch heard nothing for that long."""
    uploads.save_secret(tmp_path / "intervals.json", {"api_key": "k3y", "since": NOW - 3600})
    save_session(tmp_path, day_id(NOW))
    where, build = [], uploads.fit.build
    monkeypatch.setattr(uploads.fit, "build", lambda r: where.append(threading.current_thread()) or build(r))

    async def test(fake, base, http):
        await Uploader(tmp_path, [IntervalsIcu(tmp_path / "intervals.json", api=f"{base}/icu")]).check(http)

    asyncio.run(with_services(test))
    assert where and threading.main_thread() not in where

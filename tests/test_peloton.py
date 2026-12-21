"""Peloton's row classes: the sign-in, class plans, the index, the jobs and the calendar skylines.

Ported from SmartRowBridge's tests/test_peloton_*.py (GPL-3.0), for Oarlink's API.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import time
import urllib.error
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

from oarlink import peloton
from oarlink.peloton import auth as pa
from oarlink.peloton import calendar as pc
from oarlink.peloton import plans as pp
from oarlink.uploads import IntervalsIcu, save_secret

ROW_A, ROW_B = "2026-11-02T060300", "2026-11-16T190000"


def details(
    title: str, minutes: int, segs: list[tuple[int, int, float]], names: bool = False
) -> dict[str, Any]:
    """A class reply shaped like Peloton's (segs: (start, end, level))."""
    d: dict[str, Any] = {
        "ride": {
            "title": title,
            "duration": minutes * 60,
            "original_air_time": 1700000000,
            "instructor": {"name": "Coach"},
        },
        "target_metrics_data": {
            "target_metrics": [
                {
                    "offsets": {"start": a, "end": b},
                    "segment_type": "row",
                    "metrics": [{"name": "pace_intensity", "lower": v, "upper": v}],
                }
                for a, b, v in segs
            ]
        },
    }
    if names:
        d["target_metrics_data"]["pace_intensities"] = [
            {"value": k, "display_name": n} for k, n in enumerate(["Rec", "Ez", "Mod", "Chal", "Mx"])
        ]
    return d


def write_class(cache: Path, cid: str, d: dict[str, Any]) -> None:
    (cache / "classes").mkdir(parents=True, exist_ok=True)
    (cache / "classes" / f"{cid}.json").write_text(json.dumps(d))


# ------------------------------------------------------------------ the sign-in


class FakeReply(io.BytesIO):
    def __enter__(self) -> FakeReply:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class TokenServer:
    def __init__(self, reply: dict[str, Any] | None = None, error: int | None = None) -> None:
        self.reply, self.error, self.calls = reply or {}, error, []  # type: ignore[var-annotated]

    def __call__(self, req: Any, timeout: float = 30) -> FakeReply:
        self.calls.append(json.loads(req.data))
        if self.error:
            raise urllib.error.HTTPError(req.full_url, self.error, "no", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]
        return FakeReply(json.dumps(self.reply).encode())


def test_parse_the_console_line() -> None:
    assert pa.parse_entry("  abc123 v1.MRrt-xyz\n") == ("abc123", "v1.MRrt-xyz")


def test_parse_a_local_storage_value_and_key() -> None:
    value = json.dumps(
        {"body": {"client_id": "cid", "refresh_token": "rt", "access_token": "at"}, "expiresAt": 1}
    )
    assert pa.parse_entry(value) == ("cid", "rt")
    no_id = json.dumps({"body": {"refresh_token": "rt"}})
    key = "@@auth0spajs@@::fromkey::https://api.onepeloton.com/::openid offline_access"
    assert pa.parse_entry(f"{key}\t{no_id}") == ("fromkey", "rt")


@pytest.mark.parametrize("text", ["undefined", "one", json.dumps({"body": {"client_id": "c"}}), "{broken"])
def test_parse_nothing_usable(text: str) -> None:
    with pytest.raises(ValueError):
        pa.parse_entry(text)


def test_renews_saves_the_rotated_token_first_then_reuses(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "peloton-auth.json"
    pa.save(path, {"client_id": "cid", "refresh_token": "rt1"})
    server = TokenServer({"access_token": "at2", "refresh_token": "rt2", "expires_in": 172800})
    assert pa.access_token(path, now=1000.0, opener=server) == "at2"
    assert server.calls == [{"grant_type": "refresh_token", "client_id": "cid", "refresh_token": "rt1"}]
    saved = json.loads(path.read_text())
    assert (saved["refresh_token"], saved["expires_at"]) == ("rt2", 1000.0 + 172800)
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600  # readable by its owner only
    # Still valid (more than an hour left): no request at all.
    assert pa.access_token(path, now=1000.0 + 172800 - 7200, opener=TokenServer(error=500)) == "at2"
    # Within the last hour: renewed; without a new refresh token the old one is kept.
    pa.access_token(path, now=1000.0 + 172800 - 60, opener=TokenServer({"access_token": "at3"}))
    assert json.loads(path.read_text())["refresh_token"] == "rt2"


def test_refused_or_missing_sign_in(tmp_path: Path) -> None:
    path = tmp_path / "peloton-auth.json"
    with pytest.raises(pa.SignInNeeded):
        pa.access_token(path, opener=TokenServer())  # nothing saved
    pa.save(path, {"client_id": "cid", "refresh_token": "rt1"})
    with pytest.raises(pa.SignInNeeded):
        pa.access_token(path, opener=TokenServer(error=403))
    assert json.loads(path.read_text())["refresh_token"] == "rt1"  # left as it was


def test_set_up_checks_with_peloton_before_saving(tmp_path: Path) -> None:
    path = tmp_path / "peloton-auth.json"
    with pytest.raises(ValueError):
        pa.set_up(path, "cid rt0", opener=TokenServer(error=400))
    assert not path.exists()
    assert (
        pa.set_up(path, "cid rt0", opener=TokenServer({"access_token": "at", "refresh_token": "rt1"})) == "at"
    )
    assert json.loads(path.read_text())["refresh_token"] == "rt1"


# ------------------------------------------------------------------ class plans


def test_back_to_back_segments_at_one_intensity_are_one_interval() -> None:
    d = details("60 min Endurance", 60, [(0, 300, 0), (300, 600, 0), (600, 660, 1), (660, 1200, 2)])
    assert pp.plan(d, pp.PELOTON_LEVELS) == [
        (0, 600, "Easy"),
        (600, 60, "Moderate"),
        (660, 540, "Challenging"),
    ]


def test_names_from_the_reply_win() -> None:
    d = details("x", 10, [(0, 60, 4)], names=True)
    assert pp.plan(d, pp.PELOTON_LEVELS) == [(0, 60, "Mx")]


def test_peloton_numbering_and_float_levels() -> None:
    # Peloton numbers Recovery -1 and Easy 0; some replies store -1 as -1.0.
    d = details("x", 10, [(0, 60, -1.0), (60, 120, 0), (120, 180, 3), (180, 240, -1)])
    assert [x[2] for x in pp.plan(d, pp.PELOTON_LEVELS)] == ["Recovery", "Easy", "Max", "Recovery"]


def test_a_class_without_a_plan() -> None:
    assert pp.plan({"ride": {"title": "x"}}, pp.PELOTON_LEVELS) == []


class FakeClient:
    def __init__(self, pages: Any = None) -> None:
        self.asked: list[str] = []
        self.pages = pages

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        self.asked.append(path)
        if path == "/api/me":
            return {"id": "u1"}
        if path.startswith("/api/user/"):
            self.asked[-1] = f"page {params['page']}"
            return self.pages[params["page"]]  # type: ignore[no-any-return]
        return details("x", 10, [(0, 60, 1)])


def test_fetch_goes_longest_first_one_length_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = [
        {"id": f"c{m}{k}", "duration": m * 60, "fitness_discipline": "caesar"}
        for m in (10, 30, 60)
        for k in range(2)
    ]
    monkeypatch.setattr(pp, "list_rows", lambda c: catalogue)
    client = FakeClient()
    assert pp.fetch(client, tmp_path, minutes=[60, 30]) == 4  # type: ignore[arg-type]
    assert client.asked == [
        "/api/ride/c600/details",
        "/api/ride/c601/details",
        "/api/ride/c300/details",
        "/api/ride/c301/details",
    ]
    client.asked.clear()
    pp.fetch(client, tmp_path)  # type: ignore[arg-type]  # the rest; the cached ones are skipped
    assert client.asked == ["/api/ride/c100/details", "/api/ride/c101/details"]


DRILL_CATALOGUE = [
    {
        "id": "d1",
        "title": "10 min Rowing Form Drills",
        "duration": 600,
        "description": "Arms, body, then legs.",
    },
    {
        "id": "d2",
        "title": "5 min Catch Technique",
        "duration": 300,
        "description": "Reach long at the catch.",
    },
    {"id": "d3", "title": "20 min Pop Row", "duration": 1200, "description": "We'll finish with a drill."},
    {"id": "n1", "title": "10 min Rush Row", "duration": 600, "description": "Hits from Rush."},
    {"id": "n2", "title": "30 min Performance Row", "duration": 1800, "description": "Push hard."},
]


def test_drill_match() -> None:
    assert [pp.drill_match(r) for r in DRILL_CATALOGUE] == ["title", "title", "description", "", ""]


def test_fetch_drills_only_or_by_title(tmp_path: Path) -> None:
    (tmp_path / "catalogue.json").write_text(json.dumps(DRILL_CATALOGUE))
    client = FakeClient()
    pp.fetch(client, tmp_path, drills=True)  # type: ignore[arg-type]
    assert sorted(client.asked) == ["/api/ride/d1/details", "/api/ride/d2/details", "/api/ride/d3/details"]
    client.asked.clear()
    pp.fetch(client, tmp_path, title="rush")  # type: ignore[arg-type]
    assert client.asked == ["/api/ride/n1/details"]


class _Reply(io.BytesIO):
    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def test_client_is_gentle_and_says_when_refused() -> None:
    waits: list[float] = []
    codes = [429, 503, None]

    def opener(req: Any, timeout: float = 30) -> _Reply:
        assert req.headers["Authorization"] == "Bearer tok"
        code = codes.pop(0)
        if code:
            raise urllib.error.HTTPError(req.full_url, code, "busy", {}, io.BytesIO(b""))  # type: ignore[arg-type]
        return _Reply(b'{"ok": 1}')

    client = pp.Client("tok", delay=0, opener=opener, sleep=waits.append)
    assert client.get("/api/x", page=1) == {"ok": 1}
    assert waits == [10, 20]  # backs off on 429 and server errors

    def refused(req: Any, timeout: float = 30) -> _Reply:
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b""))  # type: ignore[arg-type]

    with pytest.raises(pp.Refused):
        pp.Client("tok", delay=0, opener=refused, sleep=waits.append).get("/api/x")


# ------------------------------------------------------------------ the index


def test_entry_scores_and_totals() -> None:
    d = details(
        "30 min Endurance Row", 30, [(60, 1260, 0), (1260, 1560, 2), (1560, 1590, 3), (1590, 1740, -1)]
    )
    e = pp.index_entry("abc", d)
    assert e is not None
    assert (e["m"], e["g"], e["k"], e["i"]) == (30, "Endurance", "Endurance Row", "Coach")
    assert e["s"] == {"0": 1200, "2": 300, "3": 30, "-1": 150}
    assert e["none"] == 1800 - 1680
    assert (e["x"], e["b"]["2"]) == (1, 300)
    expected = ((0.55**2 * 1200 + 1.0**2 * 300 + 1.3**2 * 30 + 0.45**2 * 150 + 0.45**2 * 120) / 1800) ** 0.5
    assert e["if"] == pytest.approx(round(expected, 3))
    assert e["load"] == round(expected**2 * 0.5 * 100)


def test_stroke_rate_per_block() -> None:
    d = details("20 min Intervals Row", 20, [(60, 120, 0), (120, 150, 2), (150, 180, 2)])
    tm = d["target_metrics_data"]["target_metrics"]
    for t, (lo, hi) in zip(tm, [(18, 22), (24, 28), (26, 30)], strict=True):
        t["metrics"].append({"name": "stroke_rate", "lower": float(lo), "upper": float(hi)})
    tm[2]["offsets"]["end"] = 200  # the second Challenging piece is longer: its rate covers most of the block
    e = pp.index_entry("abc", d)
    assert e is not None
    assert [x[3] for x in e["p"]] == [[18, 22], [26, 30]]
    plain = pp.index_entry("abc", details("20 min Row", 20, [(60, 120, 0)]))
    assert plain is not None and plain["p"][0][3] is None


def test_groups() -> None:
    assert pp.class_group("20 min Tabata Row") == "HIIT & Tabata"
    assert pp.class_group("30 min Intervals & Arms Row") == "Intervals"
    assert pp.class_group("30 min 2000s Row") == "Music & themes"
    assert pp.class_group("10 min Form & Drills Row: The Drive") == "Form & drills"
    assert pp.class_group("20 min Form Fixer Row") == "Form fixer"
    assert pp.class_group("20 min Advanced Beginner Row") == "Beginner"


def test_drill_classes_name_their_part_of_the_stroke() -> None:
    assert pp.stroke_part("10 min Form & Drills: The Recovery") == "Recovery"
    assert pp.stroke_part("10 min Form & Drills Row: Recovery") == "Recovery"
    assert pp.stroke_part("10 min Form & Drills Row") == "Whole stroke"
    e = pp.index_entry("abc", details("10 min Form & Drills: The Catch", 10, [(60, 300, 0)]))
    assert e is not None and (e["g"], e["fp"]) == ("Form & drills", "Catch")
    assert "fp" not in (pp.index_entry("abc", details("30 min Pop Row", 30, [(0, 600, 1)])) or {})


def test_stroke_rate_classes(tmp_path: Path) -> None:
    assert pp.class_group("15 min Stroke Rate Row: 24 SPM") == "Stroke rate"
    assert pp.class_group("10 min Intro to Stroke Rate") == "Stroke rate"
    e = pp.index_entry("abc", details("15 min Stroke Rate Row: 24 SPM", 15, [(60, 300, 1)]))
    assert e is not None and (e["g"], e["spm"]) == ("Stroke rate", 24)
    write_class(tmp_path, "s", details("15 min Stroke Rate Row: 18 SPM", 15, [(0, 300, 0)]))
    assert [x["id"] for x in pp.build_index(tmp_path)] == ["s"]  # kept although under 20 min


def test_index_keeps_short_drill_classes_only(tmp_path: Path) -> None:
    for cid, title, m in (
        ("a", "10 min Form & Drills: The Recovery", 10),
        ("b", "10 min Pop Row", 10),
        ("c", "30 min Pop Row", 30),
    ):
        write_class(tmp_path, cid, details(title, m, [(0, 300, 0)]))
    assert sorted(e["id"] for e in pp.build_index(tmp_path)) == ["a", "c"]


def test_drill_stretches_from_the_class_outline() -> None:
    d = details("10 min Form & Drills: The Recovery", 10, [(60, 180, 0), (180, 300, 1)])
    d["ride"]["pedaling_start_offset"] = 60
    d["segments"] = {
        "segment_list": [
            {"name": "Warm Up", "is_drill": False, "start_time_offset": 0, "length": 120},
            {
                "name": "Drills",
                "is_drill": True,
                "start_time_offset": 120,
                "length": 120,
                "subsegments_v2": [
                    {"offset": 120, "length": 60, "display_name": "Arms Only"},
                    {"offset": 180, "length": 60, "display_name": "Challenging Effort"},
                ],
            },
        ]
    }
    e = pp.index_entry("a", d)
    assert e is not None and e["dr"] == [[180, 120]]  # class seconds, neighbouring drill parts joined
    assert "dr" not in (pp.index_entry("b", details("30 min Pop Row", 30, [(0, 600, 1)])) or {})


def test_index_marks_bookmarks_taken_and_links_oarlink_sessions(tmp_path: Path) -> None:
    cache, sessions = tmp_path / "c", tmp_path / "sessions"
    sessions.mkdir()
    for cid in ("a", "b"):
        write_class(cache, cid, details(f"30 min {cid}", 30, [(0, 600, 1)]))
    (cache / "catalogue.json").write_text(
        json.dumps(
            [
                {"id": "a", "is_favorite": True, "total_user_workouts": 2},
                {"id": "b", "is_favorite": False, "total_user_workouts": 0},
            ]
        )
    )
    (cache / "history.json").write_text(
        json.dumps([{"ride": "a", "start": 1_000_000}, {"ride": "a", "start": 2_000_000}])
    )
    (sessions / f"{ROW_A}.json").write_text(json.dumps({"id": ROW_A, "started_at": 2_000_300}))
    (sessions / f"{ROW_A}.strokes.json").write_text("[]")
    entries = {e["id"]: e for e in pp.build_index(cache, sessions)}
    a, b = entries["a"], entries["b"]
    assert a["fav"] and a["n"] == 2
    assert a["taken"] == [[2_000_000, ROW_A], [1_000_000, None]]  # newest first
    assert (b["fav"], b["n"], b["taken"]) == (False, 0, [])
    pp.write_index(list(entries.values()), tmp_path / "pub" / "classes.json")
    assert len(json.loads((tmp_path / "pub" / "classes.json").read_text())["classes"]) == 2


def test_fetch_history(tmp_path: Path) -> None:
    pages = [
        {
            "data": [{"ride": {"id": "a"}, "start_time": 5}, {"ride_id": "b", "start_time": 4}],
            "page_count": 2,
        },
        {"data": [{"ride": {"id": "c"}, "created_at": 3}, {"ride": {}}], "page_count": 2},
    ]
    assert pp.fetch_history(FakeClient(pages), tmp_path) == 3  # type: ignore[arg-type]
    assert json.loads((tmp_path / "history.json").read_text()) == [
        {"ride": "a", "start": 5},
        {"ride": "b", "start": 4},
        {"ride": "c", "start": 3},
    ]


def test_fetch_history_stops_at_what_is_saved(tmp_path: Path) -> None:
    pages = [
        {
            "data": [{"ride": {"id": "new"}, "start_time": 9}, {"ride": {"id": "a"}, "start_time": 5}],
            "page_count": 3,
        },
        {"data": [], "page_count": 3},
        {"data": [], "page_count": 3},
    ]
    (tmp_path / "history.json").write_text(json.dumps([{"ride": "a", "start": 5}, {"ride": "b", "start": 4}]))
    client = FakeClient(pages)
    assert pp.fetch_history(client, tmp_path) == 3  # type: ignore[arg-type]
    assert client.asked == ["/api/me", "page 0"]  # one page: it reached a saved workout
    assert [k["ride"] for k in json.loads((tmp_path / "history.json").read_text())] == ["new", "a", "b"]
    client.asked.clear()
    pp.fetch_history(client, tmp_path, full=True)  # type: ignore[arg-type]  # the weekly run reads it all again
    assert client.asked == ["/api/me", "page 0", "page 1"]


# ------------------------------------------------------------------ keeping it current


@pytest.fixture
def dirs(tmp_path: Path) -> dict[str, Path]:
    out = {
        "cache": tmp_path / "cache",
        "sessions": tmp_path / "sessions",
        "index": tmp_path / "pub" / "classes.json",
    }
    for p in (out["cache"], out["sessions"], out["index"].parent):
        p.mkdir(parents=True)
    out["auth"] = tmp_path / "peloton-auth.json"
    return out


def touch(path: Path, when: float) -> None:
    path.write_text("{}")
    os.utime(path, (when, when))


def test_history_due_once_a_row_has_finished(dirs: dict[str, Path]) -> None:
    now = time.time()
    cache, sessions = dirs["cache"], dirs["sessions"]
    assert not pp.history_due(cache, sessions, now)  # no rows
    touch(sessions / f"{ROW_B}.json", now - 120)
    assert not pp.history_due(cache, sessions, now)  # just finished: wait
    assert pp.history_due(cache, sessions, now + 600)
    touch(cache / "history.json", now + 600)
    assert not pp.history_due(cache, sessions, now + 700)  # already downloaded


def test_refused_sign_in_is_shown_and_not_retried(
    dirs: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    dirs["auth"].write_text(json.dumps({"client_id": "c", "refresh_token": "r"}))
    touch(dirs["sessions"] / f"{ROW_B}.json", time.time() - 3600)
    tries: list[Path] = []

    def refuse(path: Path) -> pp.Client:
        tries.append(path)
        raise pa.SignInNeeded("run setup")

    monkeypatch.setattr(pp, "signed_in", refuse)
    args = (dirs["auth"], dirs["cache"], dirs["index"], dirs["sessions"], False)
    assert pp.refresh(*args).startswith("sign-in refused")
    sync = pp.read_sync(dirs["index"])
    assert sync["ok"] is False and "run setup" in sync["message"]
    assert pp.refresh(*args) == "waiting for a new sign-in"  # same saved sign-in: no new attempt
    assert len(tries) == 1
    future = time.time() + 60
    os.utime(dirs["auth"], (future, future))  # set up again: tried again
    pp.refresh(*args)
    assert len(tries) == 2


def test_after_row_downloads_history_and_indexes(
    dirs: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    dirs["auth"].write_text("{}")
    touch(dirs["sessions"] / f"{ROW_B}.json", time.time() - 3600)
    calls: list[str] = []
    monkeypatch.setattr(pp, "fetch", lambda *a, **k: calls.append("fetch"))
    monkeypatch.setattr(pp, "fetch_history", lambda *a, **k: calls.append("history"))
    args = (dirs["auth"], dirs["cache"], dirs["index"], dirs["sessions"])
    assert pp.refresh(*args, weekly=False, client=object()) == "updated"  # type: ignore[arg-type]
    assert calls == ["history"]
    sync = pp.read_sync(dirs["index"])
    assert sync["ok"] is True and "history_at" in sync and "classes_at" not in sync
    assert dirs["index"].exists()
    calls.clear()
    assert pp.refresh(*args, weekly=True, client=object()) == "updated"  # type: ignore[arg-type]
    assert calls == ["fetch", "history"]
    assert "classes_at" in pp.read_sync(dirs["index"])


def test_no_saved_sign_in_does_nothing(dirs: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pp, "signed_in", lambda path: pytest.fail("no sign-in: no request"))
    assert (
        pp.refresh(dirs["auth"], dirs["cache"], dirs["index"], dirs["sessions"], True) == "no saved sign-in"
    )
    assert not dirs["index"].with_name("sync.json").exists()


def test_offline_keeps_the_index_and_says_so(dirs: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    dirs["auth"].write_text("{}")

    def offline(*a: Any, **k: Any) -> None:
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(pp, "fetch", offline)
    result = pp.refresh(dirs["auth"], dirs["cache"], dirs["index"], None, True, client=object())  # type: ignore[arg-type]
    assert result.startswith("couldn't update")
    assert "no route" in pp.read_sync(dirs["index"])["last_error"]
    assert "ok" not in pp.read_sync(dirs["index"])  # not a sign-in problem: tried again next time


def test_job_times() -> None:
    sunday_5 = datetime(2026, 12, 20, 5, 0)  # a Sunday, after 04:20
    assert peloton.last_planned(sunday_5, 6, (4, 20)) == datetime(2026, 12, 20, 4, 20)
    assert peloton.last_planned(datetime(2026, 12, 20, 4, 0), 6, (4, 20)) == datetime(2026, 12, 13, 4, 20)
    assert peloton.last_planned(datetime(2026, 12, 23, 12, 0), 6, (4, 20)) == datetime(2026, 12, 20, 4, 20)
    assert peloton.last_planned(datetime(2026, 12, 23, 5, 0), None, (5, 40)) == datetime(2026, 12, 22, 5, 40)
    ran = datetime(2026, 12, 20, 4, 25).timestamp()
    assert not peloton.due(datetime(2026, 12, 26, 23, 0), ran, 6, (4, 20))
    assert peloton.due(datetime(2026, 12, 27, 4, 20), ran, 6, (4, 20))


def test_jobs_run_the_weekly_update_once(dirs: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[bool] = []

    def refresh(auth: Path, cache: Path, index: Path, sessions: Path | None, weekly: bool, now: float) -> str:
        runs.append(weekly)
        return "updated"

    monkeypatch.setattr(pp, "refresh", refresh)
    jobs = peloton.PelotonJobs(peloton.Paths(dirs["auth"], dirs["cache"], dirs["index"], dirs["sessions"]))
    sunday = datetime(2026, 12, 20, 5, 0).timestamp()
    asyncio.run(jobs.tick(sunday))
    asyncio.run(jobs.tick(sunday + 900))
    assert runs == [True, False]


# ------------------------------------------------------------------ the calendar

CLASS = "b509df2da1de43bf9450c33b476fe336"
LINK = f"https://members.onepeloton.com/classes/rowing?modal=classDetailsModal&classId={CLASS}"


def test_one_step_per_stretch_as_percent_of_ftp() -> None:
    plan = [(60, 300, "Easy"), (360, 90, "Moderate"), (450, 30, "Max"), (480, 60, "Recovery")]
    assert pc.steps(plan) == ["- 5m 58%", "- 1m30s 80%", "- 30s 128%", "- 1m 37%"]
    assert pc.steps([(0, 60, "Easy"), (120, 60, "Challenging")]) == ["- 1m 58%", "- 1m 37%", "- 1m 102%"]


def test_description_keeps_its_text_and_loses_old_steps() -> None:
    old = f"- 30m\n\nPeloton class: 30 min Endurance Row.\n{LINK} Class plan: about 22 min Easy."
    assert (
        pc.new_description(old, ["- 5m 44-72%"])
        == f"Peloton class: 30 min Endurance Row.\n{LINK} Class plan: about 22 min Easy.\n\n- 5m 44-72%\n"
    )


def run_calendar(
    tmp_path: Path, events: list[dict[str, Any]], dry_run: bool = False
) -> tuple[list[str], list[Any]]:
    cache = tmp_path / "cache"
    write_class(cache, CLASS, details("30 min Endurance Row", 30, [(60, 1380, 0), (1380, 1800, 1)]))
    save_secret(tmp_path / "intervals.json", {"api_key": "k3y"})
    calls: list[Any] = []

    async def get(request: web.Request) -> web.Response:
        calls.append(("GET", dict(request.query)))
        return web.json_response(events)

    async def put(request: web.Request) -> web.Response:
        calls.append(("PUT", request.match_info["id"], await request.json()))
        return web.json_response({})

    async def go() -> list[str]:
        app = web.Application()
        app.router.add_get("/api/v1/athlete/0/events", get)
        app.router.add_put("/api/v1/athlete/0/events/{id}", put)
        async with TestServer(app) as server, ClientSession() as http:
            icu = IntervalsIcu(tmp_path / "intervals.json", api=str(server.make_url("/api/v1")))
            return await pc.add_skylines(http, icu, cache, date(2026, 12, 4), dry_run=dry_run)

    return asyncio.run(go()), calls


def test_adds_steps_to_planned_peloton_rows_only(tmp_path: Path) -> None:
    events = [
        {
            "id": 1,
            "name": "Optional: 30 min Endurance Row",
            "type": "Rowing",
            "start_date_local": "2026-12-10T19:30:00",
            "description": f"- 30m\n\nPeloton class: 30 min Endurance Row.\n{LINK}",
        },
        {"id": 2, "name": "Z2 Pyramid", "type": "Ride", "description": "- 10m 60%"},  # not a Peloton row
        {
            "id": 3,
            "name": "Done already",
            "type": "Rowing",
            "description": f"{LINK}\n\n- 22m 58%\n- 7m 80%\n",
        },
    ]
    said, calls = run_calendar(tmp_path, events)
    assert calls[0] == ("GET", {"oldest": "2026-12-04", "newest": "2027-01-29", "category": "WORKOUT"})
    puts = [c for c in calls if c[0] == "PUT"]
    assert len(puts) == 1 and puts[0][1] == "1"
    assert puts[0][2]["description"].endswith("\n\n- 22m 58%\n- 7m 80%\n")
    assert said == [
        "2026-12-10 Optional: 30 min Endurance Row: added 2 steps",
        "Done already: has its skyline",
    ]


def test_range_steps_from_before_are_redone(tmp_path: Path) -> None:
    old = {"id": 5, "name": "Row", "type": "Rowing", "description": f"{LINK}\n\n- 22m 44-72%\n- 7m 72-88%\n"}
    said, calls = run_calendar(tmp_path, [old])
    assert said == ["Row: added 2 steps"]
    assert calls[-1][2]["description"] == f"{LINK}\n\n- 22m 58%\n- 7m 80%\n"


def test_a_class_not_cached_waits_and_dry_run_writes_nothing(tmp_path: Path) -> None:
    other = LINK.replace(CLASS, "0" * 32)
    events = [
        {"id": 4, "name": "New class", "type": "Rowing", "description": other},
        {"id": 1, "name": "Row", "type": "Rowing", "description": LINK},
    ]
    said, calls = run_calendar(tmp_path, events, dry_run=True)
    assert said == ["New class: class not in the cache yet (next run)", "Row: would add 2 steps"]
    assert [c[0] for c in calls] == ["GET"]

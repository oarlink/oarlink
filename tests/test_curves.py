"""How the force curve changes over a session (curves.py), for the Sessions page and the MCP server."""

from test_coach_page import rowed_session
from test_web import run

from oarlink import curves

SHAPE = [0, 200, 350, 450, 500, 480, 400, 330, 260, 160, 60, 0, 0, 0]


def strokes(n, early=lambda i: 1.0, start=0.0, wobble=True):
    """n strokes of 3 s; `early` scales the first half of the drive of stroke i."""
    out = []
    for i in range(n):
        w = 1.0 + (0.02 if wobble and i % 2 else -0.02 if wobble else 0)
        force = [round(v * w * (early(i) if k <= 5 else 1.0)) for k, v in enumerate(SHAPE)]
        out.append({"t": start + 3.0 * i, "power_w": 120, "spm": 20, "force_n": force})
    return out


def test_a_stroke_that_loses_its_early_force_is_said_so():
    d = curves.for_page(strokes(240, early=lambda i: 1.0 - 0.2 * i / 239), [])
    assert d["rowing"] == "easy" and d["strokes"] == 200  # after the first two minutes
    first, last = d["quarters"][0], d["quarters"][-1]
    assert len(d["quarters"]) == 4 and len(first["curve_n"]) == curves.POINTS
    assert last["curve_n"][5] < 0.9 * first["curve_n"][5]
    assert "less early in the drive" in d["text"] and "late in it" not in d["text"]
    assert d["text"].startswith("In your Easy rowing, the last quarter against the first (120 W, then 120 W)")
    assert [len(r["n"]) for r in d["series"]] == [len(curves.PLACES)] * 200


def test_a_steady_stroke_is_not_called_a_change():
    d = curves.for_page(strokes(240), [])
    assert "kept its force" in d["text"]
    # nor a difference within the strokes' own spread: every other stroke half as strong
    noisy = strokes(160, early=lambda i: 1.0 if (i * 7) % 5 else 0.4)
    assert "kept its force" in curves.for_page(noisy, [])["text"]


def test_efforts_are_left_out_of_the_quarters():
    row = strokes(300)
    for s in row[150:180]:
        s["force_n"] = [2 * v for v in s["force_n"]]
    effort = [{"index": 1, "started_at_s": 450.0, "duration_s": 90.0}]
    d = curves.for_page(row, effort)
    assert max(q["peak_n"] for q in d["quarters"]) < 520 and not any(
        445 <= r["t"] <= 575 for r in d["series"]
    )
    assert curves.for_page(strokes(70), effort) is None  # efforts and too little Easy rowing: nothing said


def test_a_short_row_is_taken_whole_and_no_curves_give_nothing():
    d = curves.for_page(strokes(60), [])
    assert d["rowing"] == "all" and d["text"].startswith("Over the session your stroke")
    assert curves.for_page([{"t": 3.0 * i, "power_w": 100, "spm": 20} for i in range(100)], []) is None
    assert curves.for_page([], []) is None
    many = curves.for_page(strokes(1200), [])
    assert len(many["series"]) == curves.MAX_SERIES


def test_the_page_gets_them(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    session_id, _ = rowed_session(sessions)

    async def scenario(client, _origin):
        d = await (await client.get(f"/curves/{session_id}.json")).json()
        assert d["rowing"] == "easy" and len(d["quarters"]) == 4 and d["text"]
        assert (await client.get("/curves/2020-01-01T000000.json")).status == 404
        assert (await client.get("/curves/..%2f..%2fetc.json")).status == 404

    run(scenario, tmp_path, sessions_dir=sessions, logged_in=True)


def test_drills_are_not_compared(tmp_path, monkeypatch):
    from oarlink.session_views import SessionViews

    sessions = tmp_path / "sessions"
    sessions.mkdir()
    session_id, _ = rowed_session(sessions)
    whole = SessionViews.session
    monkeypatch.setattr(SessionViews, "session", lambda self, i: {**whole(self, i), "drill": True})

    async def scenario(client, _origin):
        r = await client.get(f"/curves/{session_id}.json")
        assert r.status == 200 and await r.json() is None

    run(scenario, tmp_path, sessions_dir=sessions, logged_in=True)


def test_the_assistant_can_ask_for_the_easy_rowing(tmp_path):
    import pytest

    from oarlink.session_index import SessionIndex

    session_id, _ = rowed_session(tmp_path)
    index = SessionIndex(tmp_path)
    every, easy = (index.curves_by_quarter(session_id, rowing=r)["quarters"] for r in ("all", "easy"))
    assert sum(q["strokes"] for q in easy) < sum(q["strokes"] for q in every)
    with pytest.raises(ValueError):
        index.curves_by_quarter(session_id, rowing="hard")

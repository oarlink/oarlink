"""Claude's session reports (claude_report.py) with a fake API client: no network, no key."""

import asyncio
import json
import time
from types import SimpleNamespace as NS

import pytest

from oarlink import claude_report, coach_report, recording, session_views, uploads
from oarlink.claude_report import ClaudeReporter

REPLY = {
    "summary": "A steady row with one hard minute.",
    "went_well": ["Your rhythm stayed calm."],
    "to_watch": ["The finish faded in the effort."],
    "next_session": "30 minutes easy at 20 spm, focus on legs stopped.",
}


class FakeMessages:
    def __init__(self, reply=REPLY, stop="end_turn", fail=None):
        self.calls, self.reply, self.stop, self.fail = [], reply, stop, fail

    async def create(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise self.fail
        content = [NS(type="thinking", thinking=""), NS(type="text", text=json.dumps(self.reply))]
        usage = NS(input_tokens=1200, output_tokens=300, cache_read_input_tokens=0)
        return NS(stop_reason=self.stop, content=content, usage=usage, model="claude-opus-5-5")


def client(**kw):
    messages = FakeMessages(**kw)
    return NS(beta=NS(messages=messages)), messages


def save(directory, session_id, started, intervals=(), **extra):
    record = {
        "version": 2,
        "id": session_id,
        "source": "SmartRow",
        "started_at": started,
        "ended_at": started + 1800,
        "complete": True,
        "totals": {"distance_m": 6000, "strokes": 600, "avg_power_w": 120, "avg_heart_rate": 135},
        "columns": recording.COLUMNS,
        "rows": [[0, 0, 1, 20, 120, 125, 135, 140]],
        "coach": {
            "strokes": 600,
            "steady_curve": list(range(24)),
            "intervals": list(intervals),
            "findings": ["Finish faded in I1."],
            "rhythm": {"easy": {"ratio": 1.9}},
        },
        **extra,
    }
    recording.write_json(recording.session_path(directory, session_id), record)
    return record


def test_a_report_is_written_once_and_kept_beside_the_session(tmp_path):
    now = time.time()
    save(tmp_path, "2026-12-10T090000", now - 2 * 86400)
    save(
        tmp_path,
        "2026-12-12T090000",
        now,
        intervals=[{"index": 1, "finish_pct": -7, "curve": list(range(24))}],
    )
    fake, messages = client()
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake, language="Dutch")
    report = asyncio.run(rep.ensure("2026-12-12T090000"))
    assert report["summary"] == REPLY["summary"] and report["tokens"]["input"] == 1200
    assert claude_report.read_report(tmp_path, "2026-12-12T090000")["next_session"] == REPLY["next_session"]
    assert asyncio.run(rep.ensure("2026-12-12T090000"))["summary"] == REPLY["summary"]
    assert len(messages.calls) == 1  # from the file the second time

    call = messages.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default"
    assert (
        call["output_config"]["format"]["type"] == "json_schema"
        and call["output_config"]["effort"] == "medium"
    )
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    text = call["messages"][0]["content"]
    assert text.startswith("Language: Dutch")
    data = json.loads(text.split("\n\n", 1)[1])
    assert "steady_curve" not in data["session"]["coach"]  # no curves leave the Pi
    assert "curve" not in data["session"]["coach"]["intervals"][0]
    assert "rows" not in data["session"]
    assert data["earlier_sessions"][0]["easy_rhythm_ratio"] == 1.9


def test_no_report_for_drills_without_a_coach_or_when_the_api_fails(tmp_path):
    now = time.time()
    save(tmp_path, "2026-12-12T080000", now, drill=True)
    save(tmp_path, "2026-12-12T081000", now, coach=None)
    save(tmp_path, "2026-12-12T082000", now)
    fake, messages = client(fail=RuntimeError("no network"))
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    assert asyncio.run(rep.ensure("2026-12-12T080000")) is None
    assert asyncio.run(rep.ensure("2026-12-12T081000")) is None
    assert asyncio.run(rep.ensure("2026-12-12T082000")) is None and "no report" in rep.last
    assert (
        asyncio.run(rep.ensure("2026-12-12T082000")) is None and len(messages.calls) == 1
    )  # not again within the hour
    save(tmp_path, "2026-12-12T083000", now)
    declined, calls = client(stop="refusal")
    assert (
        asyncio.run(ClaudeReporter(tmp_path, tmp_path / "k", client=declined).ensure("2026-12-12T083000"))
        is None
    )
    assert len(calls.calls) == 1 and claude_report.read_report(tmp_path, "2026-12-12T083000") is None


def test_not_configured_without_a_key(tmp_path):
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json")
    assert not rep.configured()
    uploads.save_secret(tmp_path / "claude.json", {"api_key": "sk-test"})
    assert rep.configured()


def test_the_report_goes_into_the_description_and_the_session_page(tmp_path):
    now = time.time()
    record = save(tmp_path, "2026-12-12T090000", now)
    fake, _ = client()
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    report = asyncio.run(rep.ensure("2026-12-12T090000"))
    text = coach_report.report({**record, "claude": report})
    assert "Claude's view (AI" in text and "Next session: 30 minutes easy" in text
    assert "- The finish faded in the effort." in text
    page = session_views.SessionViews(tmp_path).session("2026-12-12T090000")
    assert page["claude"]["went_well"] == REPLY["went_well"]


def test_uploads_ask_for_the_report_before_sending(tmp_path):
    now = time.time()
    save(tmp_path, "2026-12-12T090000", now)
    sent = []

    class Dest:
        key, title = "fake", "Fake"

        def configured(self):
            return True

        def since(self):
            return 0.0

        async def send(self, http, record, data):
            sent.append(uploads._description(record)["description"])
            return {"activity_id": "1"}

    fake, _ = client()
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    up = uploads.Uploader(tmp_path, [Dest()], prepare=rep.ensure)
    pytest.importorskip("aiohttp")
    asyncio.run(up.send(None, Dest(), "2026-12-12T090000"))
    assert "Claude's view" in sent[0]


class BadRequestError(Exception):
    """As the Anthropic SDK names it; the message as the API gives it when the credit is used up."""


def test_credit_used_up_is_said_plainly_and_the_report_follows_once_topped_up(tmp_path, monkeypatch):
    now = time.time()
    save(tmp_path, "2026-12-13T090000", now)
    fake, messages = client(
        fail=BadRequestError("Your credit balance is too low to access the Anthropic API.")
    )
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    assert asyncio.run(rep.ensure("2026-12-13T090000")) is None
    why = rep.failures["2026-12-13T090000"]
    assert "credit is used up" in why and "console.anthropic.com" in why
    assert rep.status()["problem"] == why
    # topped up: opening the page tries again after RETRY_ASKED_S, not the full hour
    messages.fail = None
    assert asyncio.run(rep.ensure("2026-12-13T090000", asked=True)) is None  # too soon
    rep._failed["2026-12-13T090000"] -= claude_report.RETRY_ASKED_S + 1
    assert asyncio.run(rep.ensure("2026-12-13T090000")) is None  # not asked: still the hour
    assert asyncio.run(rep.ensure("2026-12-13T090000", asked=True))["summary"] == REPLY["summary"]
    assert rep.status()["problem"] is None and "2026-12-13T090000" not in rep.failures


def test_failures_in_plain_words():
    d = claude_report.describe_failure
    assert "API key" in d(type("AuthenticationError", (Exception,), {})("invalid x-api-key"))
    assert "no connection" in d(TimeoutError())
    assert "busy" in d(type("OverloadedError", (Exception,), {})("overloaded"))
    assert d(RuntimeError("declined")) == "Claude's reply was declined"


def test_the_session_page_tries_again_and_shows_the_report_once_written(tmp_path):
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    from oarlink import settings as settings_mod
    from oarlink.web import WebServer

    now = time.time()
    save(tmp_path, "2026-12-13T100000", now)
    fake, messages = client(fail=BadRequestError("Your credit balance is too low"))
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    asyncio.run(rep.ensure("2026-12-13T100000"))
    from oarlink.web import hash_pin

    s = settings_mod.Settings()
    s.web.pin_hash = hash_pin("123456")
    server = WebServer(
        status=lambda: {"source": {}, "outputs": {}, "metrics": None},
        settings=s,
        settings_path=tmp_path / "s.toml",
        restart=lambda: None,
        sessions_dir=tmp_path,
        claude=lambda: rep,
    )
    messages.fail = None  # topped up
    rep._failed["2026-12-13T100000"] -= claude_report.RETRY_ASKED_S + 1

    async def go():
        async with TestClient(TestServer(server.app)) as c:
            assert (await c.get("/session/2026-12-13T100000.json")).status == 401
            await asyncio.sleep(0.2)
            assert len(messages.calls) == 1, "an anonymous request must not start a (paid) report"
            origin = str(c.make_url("")).rstrip("/")
            await c.post("/api/login", json={"pin": "123456"}, headers={"Origin": origin})
            first = await (await c.get("/session/2026-12-13T100000.json")).json()
            assert first["claude_pending"] and "credit" in first["claude_problem"]
            await asyncio.sleep(0.2)  # the second try runs beside the answer
            again = await (await c.get("/session/2026-12-13T100000.json")).json()
            assert again["claude"]["summary"] == REPLY["summary"] and "claude_pending" not in again

    asyncio.run(go())


def test_claude_gets_the_curves_shape_and_the_background_to_explain_it(tmp_path):
    curve = [0, 120, 300, 520, 700, 800, 820, 780, 700, 600, 480, 360, 240, 120, 40, 0]
    effort = {"index": 1, "power_w": 220, "curve": curve, "steady_curve": curve}
    record = save(tmp_path, "2026-12-13T090000", time.time(), intervals=[effort])
    record["coach"]["steady_curve"] = curve
    facts = claude_report.session_facts(record)["coach"]
    assert facts["easy_shape"]["rise70_pct"] is not None
    assert facts["intervals"][0]["rise70_pct"] is not None and "curve" not in facts["intervals"][0]
    assert "steady_curve" not in facts and "curve" in effort  # the record itself is left as it was
    system = claude_report.SYSTEM
    assert "Kleshnev" in system and "rise70_pct" in system and "with its source" in system
    assert "Quiske" not in system


def test_the_averages_are_the_pages_and_the_quarters_go_in_as_a_sentence(tmp_path, monkeypatch):
    """22 Dec 2026: two reports of one row gave 136 and 137 bpm, and neither knew how the stroke changed."""
    from oarlink import session_views

    record = save(tmp_path, "2026-12-13T090000", time.time())
    record["totals"].update(avg_power_w=143, avg_heart_rate=136)
    record["coach"].update(avg_power_w=144, heart_rate={"avg": 137})
    shape = [0, 200, 350, 450, 500, 480, 400, 330, 260, 160, 60, 0]
    rows = [{"t": 3.0 * i, "power_w": 120, "spm": 20, "force_n": shape} for i in range(120)]
    monkeypatch.setattr(session_views, "strokes", lambda _record: rows)
    facts = claude_report.session_facts(record)
    assert facts["totals"]["avg_power_w"] == 144 and facts["totals"]["avg_heart_rate"] == 137
    assert record["totals"]["avg_heart_rate"] == 136  # the record itself is left as it was
    assert "kept its force" in facts["coach"]["quarters"]


def test_the_plan_and_the_load_go_in_and_a_workout_comes_back(tmp_path):
    """Open point 12 (21 Dec 2026): the goal, sessions a week and the last weeks' load go to Claude;
    the next session comes back as steps that can be put ready."""
    now = time.time()
    save(tmp_path, "2026-12-12T090000", now)
    workout = {
        "name": "Easy 30",
        "steps": [{"minutes": 30, "zone": "Easy", "spm": 20, "note": "legs stopped"}],
    }
    fake, messages = client(reply={**REPLY, "next_workout": workout})
    rep = ClaudeReporter(
        tmp_path, tmp_path / "claude.json", client=fake, goal="2k under 7:30", sessions_per_week=4
    )
    report = asyncio.run(rep.ensure("2026-12-12T090000"))
    assert report["next_workout"] == workout
    data = json.loads(messages.calls[0]["messages"][0]["content"].split("\n\n", 1)[1])
    assert data["plan"] == {"goal": "2k under 7:30", "sessions_per_week": 4}
    assert "next_workout" in messages.calls[0]["output_config"]["format"]["schema"]["required"]


def test_intervals_icu_load_goes_in_when_there(tmp_path):
    now = time.time()
    save(tmp_path, "2026-12-12T090000", now)

    class Icu:
        def configured(self):
            return True

        async def training_load(self, http, day):
            return {"fitness_ctl": 41.0, "fatigue_atl": 55.0, "form": -14.0}

    fake, messages = client()
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake, intervals=Icu())
    asyncio.run(rep.ensure("2026-12-12T090000"))
    data = json.loads(messages.calls[0]["messages"][0]["content"].split("\n\n", 1)[1])
    assert data["intervals_icu_load"]["form"] == -14.0


def test_a_report_that_failed_without_a_connection_comes_by_itself(tmp_path, monkeypatch):
    """Test day 6 (22 Dec 2026): the upload went through 3 minutes later without it, and nothing
    tried it again, though the message said "tried again later"."""
    sid = "2026-12-22T075444"
    save(tmp_path, sid, time.time())
    fake, messages = client(fail=TimeoutError())
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    assert asyncio.run(rep.ensure(sid)) is None and sid in rep.waiting
    assert rep.failures[sid].endswith("tried again by itself")
    messages.fail = None
    assert asyncio.run(rep.ensure(sid)) is None  # not at once
    rep._failed[sid] -= claude_report.RETRY_SOON_S + 1
    assert asyncio.run(rep.ensure(sid)) and not rep.waiting  # the uploads' next try has it

    # Oarlink restarted in between: still known, and written by run() on its own.
    save(tmp_path, "2026-12-22T081013", time.time())
    messages.fail = TimeoutError()
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    asyncio.run(rep.ensure("2026-12-22T081013"))
    messages.fail = None
    again = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    assert "2026-12-22T081013" in again.waiting

    async def one_round():
        task = asyncio.create_task(again.run())
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(one_round())
    assert claude_report.read_report(tmp_path, "2026-12-22T081013") and not again.waiting


def test_used_up_credit_does_not_wait_in_the_queue(tmp_path):
    save(tmp_path, "2026-12-22T090000", time.time())
    fake, _ = client(fail=BadRequestError("Your credit balance is too low to access the Anthropic API."))
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake)
    asyncio.run(rep.ensure("2026-12-22T090000"))
    assert not rep.waiting


def test_turning_the_reports_on_does_not_load_the_sdk(tmp_path, monkeypatch):
    """25 Dec 2026: loading it held the Pi up for ten seconds, at every start and change of settings."""
    import argparse
    import sys

    from oarlink import __main__ as main_mod
    from oarlink import settings as settings_mod

    for name in [m for m in sys.modules if m.split(".")[0] == "anthropic"]:
        monkeypatch.delitem(sys.modules, name)
    (tmp_path / claude_report.KEY_FILE).write_text('{"api_key": "not-a-real-one"}')
    monkeypatch.setattr(main_mod.importlib.util, "find_spec", lambda name: object())
    s = settings_mod.Settings()
    s.claude.enabled, s.sessions.directory = True, str(tmp_path)
    made = main_mod.claude_reporter(argparse.Namespace(config=str(tmp_path / "settings.toml")), s)
    assert made is not None and "anthropic" not in sys.modules


def test_the_report_is_in_the_language_of_the_pages(tmp_path):
    """27 Dec 2026: Dutch headings around an English report. One from before says it is in another
    language, and is only written again when asked; until then, and when that fails, it stays."""
    session = "2026-12-12T090000"
    save(tmp_path, session, time.time())
    recording.write_json(claude_report.report_path(tmp_path, session), {**REPLY, "summary": "Old"})
    fake, messages = client()
    rep = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake, pages=lambda: "nl")
    old = asyncio.run(rep.ensure(session))
    assert old["summary"] == "Old" and not messages.calls
    assert not rep.right_language(old, "nl") and rep.right_language(old, "en")
    messages.fail = RuntimeError("no network")
    assert asyncio.run(rep.ensure(session, language="nl", again=True)) is None
    assert claude_report.read_report(tmp_path, session)["summary"] == "Old" and rep.failures[session]
    messages.fail = None
    new = asyncio.run(rep.ensure(session, language="nl", again=True))
    assert new["language"] == "nl" and new["summary"] == REPLY["summary"]
    assert messages.calls[-1]["messages"][0]["content"].startswith("Language: Nederlands (nl)")
    asyncio.run(rep.ensure(session, language="nl", again=True))  # pressed on two devices
    assert len(messages.calls) == 2
    own = ClaudeReporter(tmp_path, tmp_path / "claude.json", client=fake, language="German")
    assert own.right_language(old, "nl")  # a language of one's own goes before the pages'


def test_an_upload_speaks_the_language_of_the_pages(tmp_path):
    record = save(tmp_path, "2026-12-12T090000", time.time())
    record["coach"]["findings"] = ["Heart rate averaged 134 bpm and peaked at 147."]
    said = coach_report.report(
        {**record, "language": "nl", "claude": {**REPLY, "summary": "Een rustige rit."}}
    )
    assert said.startswith("Geroeid met Oarlink\n") and "Wat de coach zag:\n- " in said
    assert "Een rustige rit." in said and "Ging goed:" in said and "Heart rate" not in said
    assert uploads.activity_name(
        {**record, "totals": {"distance_m": 6000, "elapsed_s": 1800}, "language": "nl"}
    ) == ("Indoor roeien, 6000 m in 30 min")
    assert coach_report.report(record).startswith("Rowed with Oarlink\n")

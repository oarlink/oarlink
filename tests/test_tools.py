"""The one-off commands (python -m oarlink --set-pin, --setup-..., --upload, --fit): what they ask, what they
save, and what is left as it was when something is wrong. Nothing here reaches the internet."""

import contextlib
import json
import sys
import types
from pathlib import Path

import pytest
from test_uploads import save_session

from oarlink import __main__ as main_mod
from oarlink import settings, tools, uploads, web
from oarlink.peloton import auth, plans
from oarlink.people import People

SESSION = "2026-12-28T100000"


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "etc" / "settings.toml"
    path.parent.mkdir()
    s = settings.Settings()
    s.sessions.directory = str(tmp_path / "state" / "sessions")
    settings.save(s, path)
    return path


@pytest.fixture
def typed(monkeypatch):
    """What the user types, in turn, hidden or not."""
    lines = []
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": lines.pop(0))
    monkeypatch.setattr("builtins.input", lambda _prompt="": lines.pop(0))
    return lines.extend


def run(config, *argv):
    return tools.run(main_mod.parse_args(["--config", str(config), *argv]))


def change(config, section, **values):
    s = settings.load(config)
    for key, value in values.items():
        setattr(getattr(s, section), key, value)
    settings.save(s, config)


def saved(config, name):
    path = config.parent / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def a_session(config):
    directory = Path(settings.load(config).sessions.directory)
    directory.mkdir(parents=True)
    save_session(directory, SESSION)
    return directory


def test_a_normal_run_is_no_command(config):
    assert run(config) is None


def test_a_command_ends_with_its_code(config, typed):
    typed(["1"] * tools.PIN_TRIES)
    with pytest.raises(SystemExit) as ended:
        main_mod.main(["--config", str(config), "--set-pin"])
    assert ended.value.code == 1


# ---------------------------------------------------------------------- the PIN


def test_a_pin_is_asked_until_it_is_right_and_logs_everyone_out(config, typed, capsys):
    logins = config.parent / web.LOGINS_FILE
    logins.write_text("{}")
    typed(["12", "270391", "270392", "270391", "270391"])  # too short; typed differently; right
    assert run(config, "--set-pin") == 0
    assert web.verify_pin("270391", settings.load(config).web.pin_hash)
    assert not logins.exists()
    out, err = capsys.readouterr()
    assert "Try again" in err and "270391" not in out + err


def test_a_pin_that_never_fits_changes_nothing(config, typed):
    before = config.read_text(encoding="utf-8")
    typed(["abc"] * tools.PIN_TRIES)
    assert run(config, "--set-pin") == 1
    assert config.read_text(encoding="utf-8") == before


# ---------------------------------------------------------------------- intervals.icu, Strava, MQTT


def intervals_says(monkeypatch, answer):
    async def athlete_name(self, _http):
        assert self.configured()
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(uploads.IntervalsIcu, "athlete_name", athlete_name)


def test_intervals_is_checked_and_saved(config, typed, monkeypatch, capsys):
    intervals_says(monkeypatch, "A. Rower")
    typed([" new-key "])
    assert run(config, "--setup-intervals") == 0
    assert saved(config, "intervals.json")["api_key"] == "new-key"
    out = capsys.readouterr().out
    assert "A. Rower" in out and "new-key" not in out


def test_a_wrong_intervals_key_leaves_the_old_one(config, typed, monkeypatch, capsys):
    """Until 28 Dec 2026 it said "nothing saved", and threw away the key that worked."""
    old = {"api_key": "old-key", "since": 5.0}
    uploads.save_secret(config.parent / "intervals.json", old)
    intervals_says(monkeypatch, uploads.AccountTrouble("HTTP 403"))
    typed(["wrong"])
    assert run(config, "--setup-intervals") == 1
    assert saved(config, "intervals.json") == old
    assert not list(config.parent.glob("*new*"))
    assert "nothing saved" in capsys.readouterr().err


def test_no_intervals_key_saves_nothing(config, typed):
    typed([""])
    assert run(config, "--setup-intervals") == 1
    assert saved(config, "intervals.json") is None


BACK = "http://localhost/exchange?state=&code=abc&scope="


def strava_says(monkeypatch, name="A. Rower", exchange=None):
    async def strava_exchange(_http, client_id, client_secret, code):
        assert (client_id, client_secret, code) == ("123", "shh", "abc")
        if exchange:
            raise exchange
        return {"access_token": "at", "refresh_token": "rt", "expires_at": 9e9}

    async def athlete_name(_self, _http):
        if isinstance(name, Exception):
            raise name
        return name

    monkeypatch.setattr(uploads, "strava_exchange", strava_exchange)
    monkeypatch.setattr(uploads.Strava, "athlete_name", athlete_name)


@pytest.mark.parametrize("name", ["A. Rower", uploads.Unreachable("HTTP 500")])
def test_strava_is_saved(config, typed, monkeypatch, capsys, name):
    strava_says(monkeypatch, name)
    typed(["123", "shh", BACK + "read,activity:write"])
    assert run(config, "--setup-strava") == 0
    kept = saved(config, "strava.json")
    assert kept["refresh_token"] == "rt" and kept["client_id"] == "123" and kept["since"] > 0
    out = capsys.readouterr().out
    assert "client_id=123" in out and "shh" not in out
    assert ("go to Strava as A. Rower." if isinstance(name, str) else "go to Strava.") in out


@pytest.mark.parametrize(
    ("address", "exchange", "said"),
    [
        ("http://localhost/exchange?error=access_denied", None, "No code"),
        (BACK + "read", None, "no permission to upload"),
        (BACK + "read,activity:write", uploads.Rejected("HTTP 400"), "did not accept"),
    ],
)
def test_strava_that_goes_wrong_saves_nothing(config, typed, monkeypatch, capsys, address, exchange, said):
    strava_says(monkeypatch, exchange=exchange)
    typed(["123", "shh", address])
    assert run(config, "--setup-strava") == 1
    assert said in capsys.readouterr().err
    assert saved(config, "strava.json") is None


def test_the_mqtt_password_is_saved_unseen(config, typed, capsys):
    typed(["shh"])
    assert run(config, "--setup-mqtt") == 0
    assert saved(config, "mqtt.json") == {"password": "shh"}
    assert "shh" not in capsys.readouterr().out


# ---------------------------------------------------------------------- Claude


@pytest.fixture
def anthropic(monkeypatch):
    """The SDK, whether it is installed or not: `answer` is what its check of a key does."""

    class APIError(Exception):
        pass

    class AuthenticationError(APIError):
        pass

    module = types.SimpleNamespace(APIError=APIError, AuthenticationError=AuthenticationError, answer=None)

    class Anthropic:
        def __init__(self, api_key):
            assert api_key == "sk-1"
            self.models = self

        def retrieve(self, model):
            assert model == settings.Settings().claude.model
            if module.answer:
                raise module.answer

    module.Anthropic = Anthropic
    monkeypatch.setitem(sys.modules, "anthropic", module)
    return module


def test_a_claude_key_is_checked_and_saved(config, typed, anthropic, capsys):
    typed([" sk-1 "])
    assert run(config, "--setup-claude") == 0
    from oarlink.claude_report import KEY_FILE

    assert saved(config, KEY_FILE) == {"api_key": "sk-1"}
    out = capsys.readouterr().out
    assert "Turn the reports on" in out and "sk-1" not in out


@pytest.mark.parametrize("fault", ["AuthenticationError", "APIError", "empty", "no SDK"])
def test_a_claude_key_that_can_not_be_checked_is_not_saved(config, typed, anthropic, monkeypatch, fault):
    typed(["" if fault == "empty" else "sk-1"])
    if fault == "no SDK":
        monkeypatch.setitem(sys.modules, "anthropic", None)
    elif fault != "empty":
        anthropic.answer = getattr(anthropic, fault)("no")
    assert run(config, "--setup-claude") == 1
    assert [p.name for p in config.parent.iterdir()] == ["settings.toml"]


# ---------------------------------------------------------------------- Peloton


def test_peloton_is_signed_in_to_and_forgotten(config, typed, monkeypatch, capsys):
    def set_up(path, pasted):
        if pasted == "nonsense":
            raise ValueError("Expected two values")
        path.write_text("{}")
        return "token"

    monkeypatch.setattr(auth, "set_up", set_up)
    monkeypatch.setattr(auth, "username", lambda token: "rower" if token == "token" else "?")
    kept = config.parent / "peloton-auth.json"

    typed(["nonsense", "client refresh"])
    assert run(config, "--setup-peloton") == 1 and not kept.exists()
    assert run(config, "--setup-peloton") == 0 and kept.exists()
    out, err = capsys.readouterr()
    assert "as rower" in out and "Turn it on" in out and "Expected two values" in err

    monkeypatch.setattr(auth, "access_token", lambda _path: "token")
    assert run(config, "--peloton", "test") == 0
    assert "works: rower" in capsys.readouterr().out
    assert run(config, "--peloton", "forget") == 0 and not kept.exists()
    assert run(config, "--peloton", "forget") == 0  # nothing left to forget


def test_peloton_without_a_sign_in_says_so(config, capsys):
    assert run(config, "--peloton", "test") == 1
    assert capsys.readouterr().err.strip()


def test_peloton_classes_and_history_end_in_the_index(config, monkeypatch, capsys):
    done = []
    monkeypatch.setattr(plans, "signed_in", lambda _path: "client")
    monkeypatch.setattr(plans, "fetch", lambda client, _cache, **_kw: done.append("classes") or 3)
    monkeypatch.setattr(plans, "fetch_history", lambda client, _cache: done.append("history") or 7)
    assert run(config, "--peloton", "update") == 0
    assert done == ["classes", "history"]
    assert run(config, "--peloton", "history") == 0
    assert done == ["classes", "history", "history"]
    index = Path(settings.load(config).sessions.directory).parent / "peloton" / "classes.json"
    index.unlink()
    assert run(config, "--peloton", "index") == 0
    assert done == ["classes", "history", "history"]  # the index asks Peloton nothing
    assert json.loads(index.read_text())["classes"] == []
    assert "3 classes downloaded" in capsys.readouterr().out


def test_peloton_that_refuses_is_said(config, monkeypatch, capsys):
    def refuse(*_a, **_kw):
        raise plans.Refused("401")

    monkeypatch.setattr(plans, "signed_in", lambda _path: "client")
    monkeypatch.setattr(plans, "fetch_history", refuse)
    assert run(config, "--peloton", "history") == 1
    assert "Peloton: 401" in capsys.readouterr().err


def test_the_peloton_calendar_only_shows(config, monkeypatch, capsys):
    from oarlink.peloton import calendar

    async def add_skylines(_http, intervals, _cache, _today, dry_run=False):
        assert dry_run and intervals.configured()
        return ["Mon: a class"]

    monkeypatch.setattr(calendar, "add_skylines", add_skylines)
    assert run(config, "--peloton", "calendar") == 1
    assert "--setup-intervals" in capsys.readouterr().err
    uploads.save_secret(config.parent / "intervals.json", {"api_key": "k", "since": 1.0})
    assert run(config, "--peloton", "calendar") == 0
    assert "Mon: a class" in capsys.readouterr().out


# ---------------------------------------------------------------------- a saved session


def test_a_session_becomes_a_fit_and_a_tcx_file(config, tmp_path):
    a_session(config)
    assert run(config, "--fit", SESSION, str(tmp_path / "a.fit")) == 0
    assert (tmp_path / "a.fit").read_bytes()[8:12] == b".FIT"
    assert run(config, "--tcx", SESSION, str(tmp_path / "a.tcx")) == 0
    assert b"<TrainingCenterDatabase" in (tmp_path / "a.tcx").read_bytes()


@pytest.mark.parametrize("session_id", ["2020-01-01T000000", "../settings"])
@pytest.mark.parametrize("command", ["--fit", "--tcx", "--upload"])
def test_a_session_that_is_not_there_is_said(config, tmp_path, capsys, command, session_id):
    out = [] if command == "--upload" else [str(tmp_path / "out")]
    assert run(config, command, session_id, *out) == 1
    assert "There is no session" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_a_session_is_sent_where_it_is_set_up(config, monkeypatch, capsys):
    a_session(config)
    change(config, "uploads", intervals=True, strava=True)
    assert run(config, "--upload", SESSION) == 1
    assert "No destination" in capsys.readouterr().err

    sent = []

    async def send(_self, _http, record, data):
        sent.append((record["id"], data[8:12]))
        return {"id": "i1"}

    monkeypatch.setattr(uploads.IntervalsIcu, "send", send)
    uploads.save_secret(config.parent / "intervals.json", {"api_key": "k", "since": 1.0})
    assert run(config, "--upload", SESSION) == 0
    assert sent == [(SESSION, b".FIT")]
    assert f"session {SESSION} sent" in capsys.readouterr().out


def test_a_session_of_someone_else_goes_to_their_own_account(config, tmp_path, monkeypatch, capsys):
    """Until 28 Dec 2026 these looked only in the first person's folder."""
    s = settings.load(config)
    people = People(Path(s.sessions.directory), config.parent)
    two = people.add("Bo", own="Ann")
    folder = people.folder(two)
    folder.mkdir(parents=True)
    save_session(folder, SESSION)
    assert run(config, "--fit", SESSION, str(tmp_path / "a.fit")) == 0

    uploads.save_secret(config.parent / "intervals.json", {"api_key": "Ann's", "since": 1.0})
    assert run(config, "--upload", SESSION) == 1  # not to the first person's
    assert "No destination" in capsys.readouterr().err

    s = people.switch(two, s)
    s.uploads.intervals = True
    settings.save(s, config)
    sent = []

    async def send(self, _http, record, _data):
        sent.append((record["id"], self.path))
        return {"id": "i1"}

    monkeypatch.setattr(uploads.IntervalsIcu, "send", send)
    uploads.save_secret(people.secrets(two) / "intervals.json", {"api_key": "Bo's", "since": 1.0})
    assert run(config, "--upload", SESSION) == 0
    assert sent == [(SESSION, people.secrets(two) / "intervals.json")]
    assert run(config, "--upload", "2020-01-01T000000") == 1
    assert "of anybody here" in capsys.readouterr().err


def test_a_link_is_for_who_rows_now(config, typed, monkeypatch, capsys):
    s = settings.load(config)
    people = People(Path(s.sessions.directory), config.parent)
    two = people.add("Bo", own="Ann")
    settings.save(people.switch(two, s), config)
    intervals_says(monkeypatch, "Bo R.")
    typed(["key"])
    assert run(config, "--setup-intervals") == 0
    assert (people.secrets(two) / "intervals.json").exists() and saved(config, "intervals.json") is None
    out = capsys.readouterr().out
    assert "for Bo, who rows now" in out and "still switched off" in out  # off for someone new


# ---------------------------------------------------------------------- the start itself


def test_a_replay_needs_its_recording(capsys):
    with pytest.raises(SystemExit):
        main_mod.parse_args(["--source", "replay"])
    assert "needs --replay" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("ends", "code"),
    [
        (0, 0),
        (main_mod.RESTART_EXIT_CODE, main_mod.RESTART_EXIT_CODE),
        (KeyboardInterrupt(), 0),
        (OSError(), 1),
    ],
)
def test_the_process_ends_for_sure_with_the_right_code(config, monkeypatch, ends, code):
    """systemd starts Oarlink again by this code, also after a crash with a thread still stuck."""

    async def fake(_args):
        if isinstance(ends, BaseException):
            raise ends
        return ends

    class Ended(BaseException):
        pass

    def leave(with_code):
        raise Ended(with_code)

    import logging

    root, before = logging.getLogger(), list(logging.getLogger().handlers)
    monkeypatch.setattr(main_mod, "run", fake)
    monkeypatch.setattr(main_mod.os, "_exit", leave)
    monkeypatch.setattr(main_mod.logging, "shutdown", lambda: None)
    monkeypatch.setattr(main_mod.faulthandler, "enable", lambda: None)
    try:
        with pytest.raises(Ended) as ended:
            main_mod.main(["--config", str(config)])
    finally:
        for handler in set(root.handlers) - set(before):
            with contextlib.suppress(ValueError):
                root.removeHandler(handler)
    assert ended.value.args == (code,)

"""Linking the services from the web page (connections.py): each key is checked with its service first, and
one that is refused leaves the link that works. Nothing here reaches the internet."""

import asyncio
import json
import sys
import types

import pytest

from oarlink import connections, uploads
from oarlink.claude_report import KEY_FILE
from oarlink.connections import LinkError
from oarlink.peloton import auth


def kept(folder, name):
    path = folder / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def answers(monkeypatch, service, answer):
    async def athlete_name(self, _http):
        assert self.configured()
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(service, "athlete_name", athlete_name)


def test_intervals_is_linked_with_its_name(tmp_path, monkeypatch):
    answers(monkeypatch, uploads.IntervalsIcu, "A. Rower")
    assert asyncio.run(connections.link_intervals(tmp_path, " key ")) == "A. Rower"
    saved = kept(tmp_path, "intervals.json")
    assert (saved["api_key"], saved["name"]) == ("key", "A. Rower") and saved["since"] > 0
    assert connections.linked(tmp_path)["intervals"] == {"linked": True, "name": "A. Rower"}
    assert names(tmp_path) == ["intervals.json"]


@pytest.mark.parametrize("key", ["", "wrong"])
def test_a_wrong_intervals_key_leaves_the_old_one(tmp_path, monkeypatch, key):
    old = {"api_key": "old", "since": 1.0, "name": "A. Rower"}
    uploads.save_secret(tmp_path / "intervals.json", old)
    answers(monkeypatch, uploads.IntervalsIcu, uploads.AccountTrouble("HTTP 403"))
    with pytest.raises(LinkError):
        asyncio.run(connections.link_intervals(tmp_path, key))
    assert kept(tmp_path, "intervals.json") == old and names(tmp_path) == ["intervals.json"]


# ---------------------------------------------------------------------- Strava

OLD = {"client_id": "1", "client_secret": "s", "refresh_token": "old", "name": "A. Rower"}
PAGE = "http://raspberrypi.local/strava/callback"


@pytest.fixture
def strava(monkeypatch):
    async def exchange(_http, client_id, client_secret, code):
        assert (client_id, client_secret) == ("123", "shh")
        if code != "good":
            raise uploads.Rejected("HTTP 400")
        return {"access_token": "at", "refresh_token": "new", "expires_at": 9e9}

    monkeypatch.setattr(uploads, "strava_exchange", exchange)
    answers(monkeypatch, uploads.Strava, "A. Rower")


def test_strava_is_linked_by_its_own_way_back(tmp_path, strava):
    linker = connections.StravaLinker(tmp_path)
    url = linker.start(" 123 ", "shh", PAGE)
    (state,) = linker._pending
    assert f"state={state}" in url and "client_id=123" in url and linker.pending_for(state)
    assert asyncio.run(linker.finish(state, "good", "read,activity:write")) == "A. Rower"
    saved = kept(tmp_path, "strava.json")
    assert saved["refresh_token"] == "new" and saved["name"] == "A. Rower"
    assert names(tmp_path) == ["strava.json"]
    with pytest.raises(LinkError):  # once only
        asyncio.run(linker.finish(state, "good", "activity:write"))


def test_strava_that_refuses_leaves_the_link_that_works(tmp_path, strava, monkeypatch):
    """Until 28 Dec 2026 linking it again with a wrong code took the old link away."""
    uploads.save_secret(tmp_path / "strava.json", OLD)
    linker = connections.StravaLinker(tmp_path)

    def pasted(address):
        with pytest.raises(LinkError) as said:
            asyncio.run(linker.finish_pasted("123", "shh", address))
        assert kept(tmp_path, "strava.json") == OLD and names(tmp_path) == ["strava.json"]
        return str(said.value)

    assert "did not accept" in pasted("http://localhost/?code=bad&scope=activity:write")
    assert "no permission" in pasted("http://localhost/?code=good&scope=read")
    assert "no code" in pasted("http://localhost/?error=access_denied")
    answers(monkeypatch, uploads.Strava, uploads.Unreachable("HTTP 500"))
    assert "did not accept" in pasted("http://localhost/?code=good&scope=activity:write")


def test_strava_needs_its_id_and_secret_and_an_answer_in_time(tmp_path, strava):
    now = [0.0]
    linker = connections.StravaLinker(tmp_path, clock=lambda: now[0])
    for client_id, secret in (("me", "shh"), ("123", " ")):
        with pytest.raises(LinkError):
            linker.start(client_id, secret, PAGE)
    linker.start("123", "shh", PAGE)
    (state,) = linker._pending
    now[0] = connections.PENDING_S
    assert not linker.pending_for(state) and not linker.pending_for("another")
    with pytest.raises(LinkError, match="too old"):
        asyncio.run(linker.finish(state, "good", ""))
    linker.start("123", "shh", PAGE)
    assert state not in linker._pending  # the old one is forgotten


def test_strava_never_ends_up_with_another_person(tmp_path, strava):
    """Someone else is chosen on Live between the page and Strava's answer."""
    one, two = tmp_path / "one", tmp_path / "two"
    linker = connections.StravaLinker(one)
    linker.start("123", "shh", PAGE)
    (state,) = linker._pending
    linker.directory = two
    assert not linker.pending_for(state)
    with pytest.raises(LinkError):
        asyncio.run(linker.finish(state, "good", "activity:write"))
    assert not one.exists() and not two.exists()


# ---------------------------------------------------------------------- Peloton, Claude, MQTT


def test_peloton_is_signed_in_to(tmp_path, monkeypatch):
    def set_up(path, pasted):
        if pasted == "nonsense":
            raise ValueError("Expected two values")
        auth.save(path, {"client_id": "c", "refresh_token": "r"})
        return "token"

    monkeypatch.setattr(auth, "set_up", set_up)
    monkeypatch.setattr(auth, "username", lambda _token: "rower")
    for pasted in (" ", "nonsense"):
        with pytest.raises(LinkError):
            asyncio.run(connections.link_peloton(tmp_path, pasted))
    assert asyncio.run(connections.link_peloton(tmp_path, "c r")) == "rower"
    assert connections.linked(tmp_path)["peloton"] == {"linked": True, "name": "rower"}

    def offline(_path, _pasted):
        raise OSError("x" * 500)

    monkeypatch.setattr(auth, "set_up", offline)
    with pytest.raises(LinkError) as said:
        asyncio.run(connections.link_peloton(tmp_path, "c r"))
    assert "could not check" in str(said.value) and len(str(said.value)) < 200
    assert connections.linked(tmp_path)["peloton"]["linked"]


def test_a_claude_key_is_checked_first(tmp_path, monkeypatch):
    class AuthenticationError(Exception):
        pass

    faults = {"wrong": AuthenticationError(), "offline": OSError("no route")}

    class Anthropic:
        def __init__(self, api_key, timeout):
            self.key, self.models = api_key, self

        def retrieve(self, model):
            assert model == "a-model"
            if self.key in faults:
                raise faults[self.key]

    sdk = types.SimpleNamespace(Anthropic=Anthropic, AuthenticationError=AuthenticationError)
    monkeypatch.setitem(sys.modules, "anthropic", sdk)

    def link(key):
        asyncio.run(connections.link_claude(tmp_path, key, "a-model"))

    link(" good ")
    assert kept(tmp_path, KEY_FILE) == {"api_key": "good"}
    for key, said in (("", "please"), ("wrong", "did not accept"), ("offline", "could not check")):
        with pytest.raises(LinkError, match=said):
            link(key)
    monkeypatch.setitem(sys.modules, "anthropic", None)
    with pytest.raises(LinkError, match="not installed"):
        link("good")
    assert kept(tmp_path, KEY_FILE) == {"api_key": "good"}


def test_links_are_forgotten_one_by_one(tmp_path):
    with pytest.raises(LinkError):
        connections.save_mqtt_password(tmp_path, "")
    connections.save_mqtt_password(tmp_path, "shh")
    uploads.save_secret(tmp_path / "strava.json", OLD)
    connections.forget(tmp_path, "mqtt")
    connections.forget(tmp_path, "mqtt")  # nothing left to forget
    assert not connections.linked(tmp_path)["mqtt"]["linked"]
    assert connections.linked(tmp_path)["strava"]["linked"]
    with pytest.raises(LinkError):
        connections.forget(tmp_path, "../settings")

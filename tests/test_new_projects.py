# SPDX-License-Identifier: GPL-3.0-or-later
"""The weekly search for new projects (.github/scripts/new_projects.py), without asking GitHub."""

import datetime as dt
import importlib.util
import io
import json
import sys
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / ".github" / "scripts" / "new_projects.py"
SINCE, TODAY = dt.date(2026, 12, 9), dt.date(2026, 12, 24)


@pytest.fixture(scope="module")
def np():
    spec = importlib.util.spec_from_file_location("new_projects", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def repo(name, stars=0, **more):
    return {"full_name": name, "stargazers_count": stars, "license": None, "language": None, **more}


def test_known_from_links_and_bare_names(np):
    names = np.known(
        [
            "[a](https://github.com/Some-One/Rower.App) and https://github.com/x/y.git, or `Else/thing`.",
            "Seen: foo/bar, foo/baz.",
        ]
    )
    assert {"some-one/rower.app", "x/y", "else/thing", "foo/bar", "foo/baz"} <= names


def test_the_projects_followed_now_are_known(np):
    names = np.known([(np.ROOT / file).read_text(encoding="utf-8") for file in np.KNOWN_IN])
    assert {"inonoob/pirowflo", "madooroy/smartrowbridge", "cagnulein/qdomyos-zwift"} <= names


def test_new_once_most_found_first_without_known_and_own(np):
    found = {
        "one": [repo("A/known"), repo("b/twice"), repo("oarlink/oarlink"), repo("c/stars", 9)],
        "two": [repo("B/Twice"), repo("Davidver1/x"), repo("d/plain")],
    }
    assert [(r["full_name"], by) for r, by in np.new(found, {"a/known"})] == [
        ("B/Twice", ["one", "two"]),
        ("c/stars", ["one"]),
        ("d/plain", ["two"]),
    ]


def test_a_description_stays_one_harmless_cell(np):
    text = "Row | row\n<!-- x --> [click](https://evil.example/a) `rm` @someone " + "long " * 60
    cell = np.plain(text)
    assert not set("|<>[]`@\n") & set(cell) and "evil" not in cell
    assert len(cell) <= 200 and cell.endswith("...")
    assert np.plain(None) == ""


def test_the_list(np):
    one = repo("a/b", 3, license={"spdx_id": "MIT"}, description="A | B")
    text = np.report([(one, ["one"])], SINCE, TODAY)
    assert text.startswith("# New projects, 2026-12-24\n")
    assert "| https://github.com/a/b | MIT | - | 3 | one | A B |\n" in text
    assert text.count("\n|") == 3
    assert np.report([], SINCE, TODAY).endswith("None.\n")


def test_search_asks_again_and_then_gives_up(np, monkeypatch):
    waits, asked = [], []
    answers = [urllib.error.URLError("busy"), io.BytesIO(json.dumps({"items": [repo("a/b")]}).encode())]

    def urlopen(request, timeout):
        asked.append(request.full_url)
        answer = answers.pop(0) if answers else urllib.error.URLError("busy")
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(np.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(np.time, "sleep", waits.append)
    assert np.search("rower ftms", SINCE)[0]["full_name"] == "a/b"
    assert waits == [20] and "rower+ftms+pushed%3A%3E%3D2026-12-09" in asked[0]
    with pytest.raises(OSError):
        np.search("rower ftms", SINCE)


def test_code_search_names_each_repository_once_and_no_forks(np, monkeypatch):
    def hit(name, fork=False):
        return {"repository": {"full_name": name, "fork": fork}}

    pages = [[hit("a/b")] * 99 + [hit("c/fork", fork=True)], [hit("a/b"), hit("d/e")]]
    waits, asked = [], []
    monkeypatch.setattr(np, "ask", lambda path: asked.append(path) or {"items": pages[len(asked) - 1]})
    monkeypatch.setattr(np.time, "sleep", waits.append)
    assert np.search_code('rower "2ad1"') == {"a/b", "d/e"}
    assert len(asked) == 2 and "page=2" in asked[1]
    assert waits == [np.CODE_WAIT_S] * 2


def test_code_finds_only_new_projects_pushed_to_lately(np, monkeypatch):
    def answer(pushed, **more):
        node = {"pushedAt": pushed, "description": "Row", "stargazerCount": 4}
        return {**node, "licenseInfo": {"spdxId": "MIT"}, "primaryLanguage": None, **more}

    bodies = []

    def ask(path, body):
        bodies.append((path, body["query"]))
        # in the order of the names: late/one, old/two, gone/three is sorted first
        return {
            "data": {"r0": None, "r1": answer("2026-12-20T08:00:00Z"), "r2": answer("2024-01-01T00:00:00Z")}
        }

    monkeypatch.setattr(np, "ask", ask)
    monkeypatch.setattr(np, "CODE_SEARCHES", ("x",))
    monkeypatch.setattr(np, "search_code", lambda query: {"late/one", "old/two", "gone/three", "Known/One"})
    found, failed = np.in_code({"known/one"}, SINCE)
    assert failed == []
    assert [r["full_name"] for r in found["code: x"]] == ["late/one"]
    assert len(bodies) == 1 and bodies[0][0] == "graphql" and "Known" not in bodies[0][1]
    assert "| https://github.com/late/one | MIT | - | 4 | code: x | Row |" in np.report(
        np.new(found, set()), SINCE, TODAY
    )
    assert len(np.in_code({"known/one"}, None)[0]["code: x"]) == 2


def test_a_code_search_without_an_answer_costs_only_itself(np, monkeypatch):
    def search_code(query):
        if query == "busy":
            raise urllib.error.URLError("busy")
        return {"a/b"}

    monkeypatch.setattr(np, "CODE_SEARCHES", ("busy", "fine"))
    monkeypatch.setattr(np, "search_code", search_code)
    monkeypatch.setattr(np, "details", lambda names, since: {n: repo(n) for n in names})
    found, failed = np.in_code(set(), SINCE)
    assert list(found) == ["code: fine"] and failed == ["busy"]
    text = np.report(np.new(found, set()), SINCE, TODAY, failed)
    assert "Not searched this time, as GitHub didn't answer: code: busy.\n" in text and "a/b" in text


def test_a_refused_code_search_gets_a_second_round(np, monkeypatch):
    asked = []

    def search_code(query):
        asked.append(query)
        if asked == ["busy"]:
            raise urllib.error.URLError("busy")
        return {"a/b"}

    monkeypatch.setattr(np, "CODE_SEARCHES", ("busy", "fine"))
    monkeypatch.setattr(np, "search_code", search_code)
    monkeypatch.setattr(np, "details", lambda names, since: {n: repo(n) for n in names})
    found, failed = np.in_code(set(), SINCE)
    assert asked == ["busy", "fine", "busy"] and failed == []
    assert set(found) == {"code: busy", "code: fine"}


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"Retry-After": "45"}, 46),
        ({"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1030"}, 31),
        ({"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9000"}, 120),
        ({"X-RateLimit-Remaining": "5", "X-RateLimit-Reset": "1030"}, 1),
        ({}, 1),
    ],
)
def test_waits_as_long_as_github_says(np, monkeypatch, headers, seconds):
    monkeypatch.setattr(np.time, "time", lambda: 1000.0)
    message = Message()
    for name, value in headers.items():
        message[name] = value
    assert np.wait_asked(urllib.error.HTTPError("u", 429, "busy", message, None)) == seconds
    assert np.wait_asked(urllib.error.URLError("no network")) == 0


@pytest.mark.parametrize("option", [[], ["--all"]])
def test_main_writes_the_file(np, monkeypatch, tmp_path, option):
    asked = []
    monkeypatch.setattr(np, "search", lambda query, since: asked.append(since) or [repo("a/b")])
    monkeypatch.setattr(np, "in_code", lambda names, since: ({"code: x": [repo("c/d")]}, []))
    monkeypatch.setattr(sys, "argv", ["new_projects.py", *option, str(tmp_path / "list.md")])
    np.main()
    text = (tmp_path / "list.md").read_text(encoding="utf-8")
    assert "https://github.com/a/b" in text and "https://github.com/c/d" in text
    assert (asked[0] is None) == bool(option) == ("pushed to since" not in text)

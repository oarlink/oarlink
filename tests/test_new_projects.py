# SPDX-License-Identifier: GPL-3.0-or-later
"""The weekly search for new projects (.github/scripts/new_projects.py), without asking GitHub."""

import datetime as dt
import importlib.util
import io
import json
import sys
import urllib.error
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


def test_main_writes_the_file(np, monkeypatch, tmp_path):
    monkeypatch.setattr(np, "search", lambda query, since: [repo("a/b")])
    monkeypatch.setattr(sys, "argv", ["new_projects.py", str(tmp_path / "list.md")])
    np.main()
    assert "https://github.com/a/b" in (tmp_path / "list.md").read_text(encoding="utf-8")

# SPDX-License-Identifier: GPL-3.0-only
"""The coach's texts in the language of the pages, for what leaves without a page: the description of
an upload to intervals.icu or Strava, and the language Claude writes its report in (27 Dec 2026).

The pages translate themselves (web/lang.js); this is the same lookup in Python, with the same
catalogs (web/lang/<code>.json), and tests/test_lang.py holds the two to the same answers. What has
no translation stays in English.
"""

from __future__ import annotations

import functools
import json
import logging
import re
from importlib import resources
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

LANGUAGE_FILE = "language.json"  # beside the sessions' folder: the pages' language, over a restart

_HOLE = re.compile(r"(\{\d\})")
_LETTERS = re.compile(r"[^\W\d_]{2,}")
_SENTENCE = re.compile(r"(?<=[.!?:]) (?=[^\W_])")
_NUMBER = re.compile(r"(?<![^\W_])(?<![.,:])(?<!\d[-/])(\d{1,3},\d{3}|\d+)(\.\d+)?(?![.,]?\d|\.\w)")
_TIME = re.compile(r"(?<![\d.:])(\d+:\d+)\.(\d+)(?!\d|\.\d)")
_SAME = re.compile(
    r"(?<![^\W\d_])(km|cm|mm|kg|kJ|spm|bpm|min|ms|GB|MB|am|pm|PM\d|Easy|Moderate|Challenging|Max|Recovery|"
    r"Endurance|FTP|HRV|ANT|USB|Oarlink|Bluetooth)(?![^\W\d_])"
)
_FILL = re.compile(r"\{(\d)(?:\?([^:}]*):([^}]*))?\}")
_END = re.compile(r"(.+)([.:])", re.S)
_BRACKETS = re.compile(r"\((.+)\)", re.S)
_LEAD = re.compile(r"([\u00b7,;:] ?)(.+)", re.S)
_LONG = 9  # a pattern with fewer letters of its own only fits when all in its holes is known


def _sentences(text: str) -> list[str]:
    """Cut where a new sentence starts, with a capital or a digit."""
    parts, start = [], 0
    for m in _SENTENCE.finditer(text):
        following = text[m.end()]
        if following.isupper() or following.isdigit():
            parts.append(text[start : m.start()])
            start = m.end()
    return [*parts, text[start:]]


class Words:
    """One language's catalog. Called with an English text, it gives that text in the language."""

    def __init__(self, catalog: dict[str, Any]) -> None:
        self.name: str = catalog["name"]
        self.terms: str = catalog.get("terms", "")
        self.decimal: str = catalog["decimal"]
        self.thousands: str = catalog["thousands"]
        self.words: dict[str, str] = {k: v for k, v in catalog["words"].items() if v.strip()}
        words = self.words
        for key, out in list(words.items()):  # a paragraph is also known by its sentences
            a, b = _sentences(key), _sentences(out)
            if len(a) > 1 and len(a) == len(b) and not re.search(r"[{<]", key):
                for x, y in zip(a, b, strict=True):
                    words.setdefault(x, y)
        for key, out in list(words.items()):
            if key.endswith(").") and out.endswith("."):
                words.setdefault(key[:-1], out[:-1])
        for key, out in list(words.items()):
            lead = re.match(r"[\u00b7,;:] ?", key)
            if lead and key[lead.end() :] and out.startswith(lead[0]):
                words.setdefault(key[lead.end() :], out[lead.end() :])
        found = []
        for key in words:
            if not _HOLE.search(key) or not _LETTERS.search(re.sub(r"\{\d\}|</?\d+/?>", " ", key)):
                continue
            parts = _HOLE.split(key)
            source = "".join("(.*?)" if _HOLE.fullmatch(p) else re.escape(p) for p in parts)
            order = [p[1] for p in parts if _HOLE.fullmatch(p)]
            weight = len(_HOLE.sub("", key))
            found.append((weight, key, order, re.compile(source, re.S)))
        self._patterns = sorted(found, key=lambda p: -p[0])
        self._looked: dict[tuple[str, bool], str | None] = {}

    def __call__(self, text: str) -> str:
        return self._look(" ".join(text.split()), False) or text

    def lines(self, text: str) -> str:
        """A text of several lines, some with a dash in front."""
        out = []
        for line in text.split("\n"):
            dash = "- " if line.startswith("- ") else ""
            out.append(dash + self(line[len(dash) :]))
        return "\n".join(out)

    def _number(self, text: str) -> str:
        text = _TIME.sub(lambda m: f"{m[1]}{self.decimal}{m[2]}", text)
        return _NUMBER.sub(
            lambda m: m[1].replace(",", self.thousands) + (self.decimal + m[2][1:] if m[2] else ""), text
        )

    def _look(self, text: str, whole: bool) -> str | None:
        """The text translated; None when there is nothing for it (whole: not for all of it)."""
        key = (text, whole)
        if key not in self._looked:
            if len(self._looked) > 5000:
                self._looked.clear()
            self._looked[key] = None  # a text is no part of itself
            self._looked[key] = self._look_up(text, whole)
        return self._looked[key]

    def _splits(self, text: str) -> list[tuple[list[str], str]]:
        return [
            (_sentences(text), " "),
            (text.split(" \u00b7 "), " \u00b7 "),
            (text.split("; "), "; "),
            (text.split(", "), ", "),
            (re.split(r" (?=\([^()]*\)$)", text), " "),
            (text.split(" and "), f" {self.words.get('and', 'and')} "),
            (text.split(" or "), f" {self.words.get('or', 'or')} "),
        ]

    def _look_up(self, text: str, whole: bool) -> str | None:
        known = self.words.get(text)
        if known is not None:
            return known
        if not _LETTERS.search(_SAME.sub(" ", text)):
            return self._number(text)
        splits = self._splits(text)
        for parts, join in splits:
            if len(parts) < 2:
                continue
            got = [self._look(x, True) for x in parts]
            if None not in got:
                return join.join(x for x in got if x is not None)
        fitted = self._fit(text, True) or (None if whole else self._fit(text, False))
        if fitted is not None:
            return fitted
        if (end := _END.fullmatch(text)) and (inner := self._look(end[1], True)):
            return inner + end[2]
        if (end := _BRACKETS.fullmatch(text)) and (inner := self._look(end[1], True)):
            return f"({inner})"
        if (lead := _LEAD.fullmatch(text)) and (rest := self._look(lead[2], True)):
            return lead[1] + rest
        if not whole:
            for parts, join in splits[:3]:
                got = [self._look(x, False) for x in parts]
                if len(parts) > 1 and any(x is not None for x in got):
                    return join.join(x if x is not None else p for x, p in zip(got, parts, strict=True))
        return None

    def _fit(self, text: str, whole: bool) -> str | None:
        """The first pattern that fits, the one with the most words of its own first."""
        for weight, key, order, pattern in self._patterns:
            m = pattern.fullmatch(text)
            held = self._held(order, m.groups(), whole or weight < _LONG) if m else None
            if held is not None:
                return _filled(self.words[key], held)
        return None

    def _held(self, order: list[str], parts: tuple[str, ...], strict: bool) -> dict[str, str] | None:
        """What the holes hold, translated; None when strict and one of them isn't known."""
        held = {}
        for name, part in zip(order, parts, strict=True):
            core = part.strip()
            said = self._look(core, strict) if core else ""
            if said is None:
                if strict:
                    return None
                said = core
            held[name] = part.replace(core, said, 1) if core else part
        return held


def _filled(text: str, held: dict[str, str]) -> str:
    def one(m: re.Match[str]) -> str:
        if m[2] is None:
            return held.get(m[1], "")
        return m[2] if held.get(m[1]) else m[3]

    return _FILL.sub(one, text)


def codes() -> list[str]:
    """The languages the pages have beside English."""
    folder = resources.files(__package__).joinpath("web/lang")
    return sorted(p.name.removesuffix(".json") for p in folder.iterdir() if p.name.endswith(".json"))


@functools.lru_cache(maxsize=2)
def words(code: str) -> Words | None:
    """The language's catalog, read at its first use; None for English, or one Oarlink hasn't got."""
    if code not in codes():
        return None
    file = resources.files(__package__).joinpath(f"web/lang/{code}.json")
    return Words(json.loads(file.read_text(encoding="utf-8")))


def describe(code: str) -> str:
    """A language for Claude: its name, and the words Oarlink's pages use for rowing in it."""
    found = words(code)
    if found is None:
        return "English"
    return f"{found.name} ({code})" + (f"; Oarlink's words for rowing: {found.terms}" if found.terms else "")


class PagesLanguage:
    """The language of the page that a logged-in device opened last: what is written without a page
    (Claude's report, an upload's description) is written in it. Kept over a restart."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.code = "en"
        if path is not None:
            try:
                code = json.loads(path.read_text(encoding="utf-8")).get("pages")
            except (OSError, ValueError, AttributeError):
                code = None
            if isinstance(code, str) and code in codes():
                self.code = code

    def seen(self, code: str) -> None:
        if code == self.code:
            return
        self.code = code
        if self.path is None:
            return
        from . import recording

        try:
            recording.write_json(self.path, {"pages": code})
        except OSError as exc:  # still known until a restart
            log.warning("Could not note the pages' language: %s", exc)

# SPDX-License-Identifier: GPL-3.0-only
"""The English texts the pages can show, as the keys of a language's catalog (web/lang/nl.json): from the
HTML, the scripts' strings and the Python that writes for the pages. The same keys as web/lang.js makes from
the page itself: spaces as one, {0} for what is filled in, <0>...</0> for a tag inside a sentence.

    python tests/lang_keys.py                       what each language still lacks
    python tests/lang_keys.py --new de Deutsch de-DE    start a language: every text, still to translate
    python tests/lang_keys.py --fill                put what is lacking in each language's file, empty

An empty translation counts as none: the page shows the English until it is there. Some texts are put
together while Oarlink runs and can't be read from the sources; those are known from the other languages'
files, so a new language gets them too.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SRC = Path(__file__).resolve().parent.parent / "src" / "oarlink"
LANGS = SRC / "web" / "lang"
NOT_TEXT = Path(__file__).parent / "lang_not_text.txt"
# Python that writes what a page shows; the rest writes for the log, a file or another program
PYTHON = [
    "battery.py",
    "coach.py",
    "connections.py",
    "curves.py",
    "deleted.py",
    "devices_view.py",
    "early_late.py",
    "fitness.py",
    "handle.py",
    "kleshnev.py",
    "known_devices.py",
    "live_settings.py",
    "outputs/coach.py",
    "peloton/auth.py",
    "peloton/plans.py",
    "people.py",
    "pi_health.py",
    "radio_layout.py",
    "rhythm.py",
    "seat.py",
    "selfupdate.py",
    "runtime.py",
    "session_backup.py",
    "session_control.py",
    "session_views.py",
    "settings.py",
    "sources/__init__.py",
    "steps.py",
    "system_files.py",
    "system_updates.py",
    "technique.py",
    "uploads.py",
    "waiting.py",
    "web/access.py",
    "web/assistants.py",
    "web/base.py",
    "web/devices.py",
    "web/handle.py",
    "web/links.py",
    "web/live.py",
    "web/people.py",
    "web/security.py",
    "web/sessions.py",
    "web/settings.py",
    "web/pin_guard.py",
    "workout.py",
]
INLINE = {"a", "b", "strong", "em", "i", "small", "span", "br", "code", "kbd", "label"}
FIELDS = {"input", "button", "select", "svg", "img", "output"}
VOID = {"input", "img", "br", "meta", "link", "hr", "source", "path", "circle", "rect", "line"}
ATTRIBUTES = ("title", "placeholder", "aria-label", "alt", "aria-valuetext", "data-empty", "data-title")
LETTERS = re.compile(r"[^\W\d_]{2,}")
HOLE = re.compile(r"\{\d+\}")


def tidy(key: str) -> str:
    """Spaces as one, and the holes numbered from 0 in the order they come."""
    key = re.sub(r"\s+", " ", key).strip()
    seen: dict[str, str] = {}
    return HOLE.sub(lambda m: seen.setdefault(m[0], f"{{{len(seen)}}}"), key)


class Node:
    def __init__(self, tag: str, attrs: dict[str, str | None]) -> None:
        self.tag, self.attrs = tag, attrs
        self.kids: list[Node | str] = []

    def text(self) -> str:
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids)


class Tree(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.top = Node("template", {})
        self.open = [self.top]
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, dict(attrs))
        self.open[-1].kids.append(node)
        if tag not in VOID:
            self.open.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.open[-1].kids.append(Node(tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        if tag in [n.tag for n in self.open[1:]]:
            while self.open.pop().tag != tag:
                pass

    def handle_data(self, data: str) -> None:
        self.open[-1].kids.append(data)


def apart(n: Node) -> bool:
    return (
        "id" in n.attrs
        or n.tag not in INLINE
        or n.tag in ("code", "kbd")
        or n.attrs.get("translate") == "no"
        or any(isinstance(k, Node) for k in n.kids)
        or not n.text().strip()
    )


def keys_of(n: Node) -> Iterator[str]:
    if n.attrs.get("translate") == "no":
        return
    for name in ATTRIBUTES:
        if LETTERS.search(HOLE.sub("", n.attrs.get(name) or "")):
            yield tidy(n.attrs[name] or "")
    if n.tag in ("script", "style", "code", "kbd", "textarea"):
        return
    nodes = [k for k in n.kids if isinstance(k, Node)]
    words = [k for k in n.kids if isinstance(k, str) and k.strip()]
    own = any(LETTERS.search(HOLE.sub("", w)) for w in words)
    inside = all(k.tag in INLINE | FIELDS for k in nodes)
    whole = own and nodes and inside and not (len(words) == 1 and all(map(apart, nodes)))
    if whole:
        out, i = "", 0
        for k in n.kids:
            if isinstance(k, str):
                out += k
            else:
                out += f"<{i}/>" if apart(k) else f"<{i}>{k.text()}</{i}>"
                i += 1
        yield tidy(out)
        nodes = [k for k in nodes if apart(k)]
    else:
        yield from (tidy(w) for w in words if LETTERS.search(HOLE.sub("", w)))
    for k in nodes:
        yield from keys_of(k)


def html_keys(html: str) -> list[str]:
    return list(keys_of(Tree(html).top))


# ---------------------------------------------------------------------------- scripts


def js_strings(src: str) -> list[str]:
    """Every string of a script, "..." + `...` as one, with {0}, {1}... for what a template fills in."""
    found: list[str] = []

    def string(i: int) -> tuple[str, int]:
        quote, i, out, n = src[i], i + 1, "", 0
        while src[i] != quote:
            if src[i] == "\\":
                m = re.compile(r"\\u([0-9a-fA-F]{4})").match(src, i)
                if m:
                    out, i = out + chr(int(m[1], 16)), i + 6
                else:
                    out, i = out + {"n": "\n", "t": "\t", "\n": ""}.get(src[i + 1], src[i + 1]), i + 2
            elif quote == "`" and src.startswith("${", i):
                out, n = out + f"{{{n}}}", n + 1
                i = code(i + 2, "}")
            else:
                out, i = out + src[i], i + 1
        return out, i + 1

    def code(i: int, until: str | None) -> int:
        depth, before, joined = 0, "(", None
        while i < len(src):
            c = src[i]
            if src.startswith("//", i):
                i = src.find("\n", i) if "\n" in src[i:] else len(src)
            elif src.startswith("/*", i):
                i = src.index("*/", i) + 2
            elif c == "/" and (before in "(,=:[!&|?{};+" or src[:i].rstrip().endswith("return")):  # a RegExp
                inside = False
                i += 1
                while src[i] != "/" or inside:
                    inside = (inside or src[i] == "[") and src[i] != "]"
                    i += 2 if src[i] == "\\" else 1
                i, before = i + 1, "/"
            elif c in "\"'`":
                text, i = string(i)
                if joined is not None and before == "+":
                    shift = len(HOLE.findall(found[joined]))
                    text = HOLE.sub(lambda m, s=shift: f"{{{int(m[0][1:-1]) + s}}}", text)  # type: ignore[misc]
                    found[joined] += text
                else:
                    found.append(text)
                    joined = len(found) - 1
                before = "s"
            elif until and c == until and depth == 0:
                return i + 1
            else:
                if not c.isspace():
                    depth += (c == "{") - (c == "}")
                    if not (c == "+" and before == "s"):
                        joined = None
                    before = c
                i += 1
        return i

    code(0, None)
    return found


def python_strings(src: str) -> Iterator[str]:
    """The strings of a module but its docstrings, its log lines and the keys of its dicts."""
    tree = ast.parse(src)
    skip: set[int] = set()
    for n in ast.walk(tree):
        body = getattr(n, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
            skip.add(id(body[0].value))
        if isinstance(n, ast.Call) and re.match(
            r"(log|logging|re)\.|print$|RuntimeError", ast.unparse(n.func)
        ):
            skip |= {id(x) for x in ast.walk(n)}
        if isinstance(n, ast.Dict):
            skip |= {id(k) for k in n.keys}
        if isinstance(n, ast.Subscript):
            skip.add(id(n.slice))
        if isinstance(n, ast.JoinedStr):
            skip |= {id(v) for v in n.values if isinstance(v, ast.Constant)}
    for n in ast.walk(tree):
        if id(n) in skip:
            continue
        if isinstance(n, ast.JoinedStr):
            out, k = "", 0
            for v in n.values:
                out += str(v.value) if isinstance(v, ast.Constant) else f"{{{k}}}"
                k += not isinstance(v, ast.Constant)
            yield out
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n.value


# ---------------------------------------------------------------------------- all of them


def reads(key: str) -> bool:
    """Whether a string from code looks like words for a person, not a name, a style or a path."""
    bare = re.sub(r"<[^>]*>|\{\d+\}", " ", key)
    if not LETTERS.search(bare):
        return False
    if re.search(
        r"^[#.@/]|[{};=]\s*$|^\S*[_/=]\S*$|\bvar\(|\dpx|https?:|\(--|^[a-z]+(-[a-z]+)+$|=>|&&|\\", bare
    ):
        return False
    return " " in bare.strip() or bool(re.fullmatch(r"[A-Z][\w'\u2026.?!:-]+", bare.strip()))


def of_code(strings: Iterator[str] | list[str]) -> Iterator[str]:
    for s in strings:
        if re.search(r"</?[a-z][\w]*[^<]*>", s):
            yield from (k for k in html_keys(s) if LETTERS.search(re.sub(r"</?\d+/?>|\{\d+\}", " ", k)))
        elif reads(s):
            yield tidy(s)


def texts() -> dict[str, list[str]]:
    """Each source file's keys, in the order they stand in it."""
    out: dict[str, list[str]] = {}
    for p in sorted((SRC / "web").glob("*.html")):
        out[p.name] = html_keys(p.read_text(encoding="utf-8"))
    for p in sorted((SRC / "web").glob("*.js")):
        if p.name not in ("lang.js", "sw.js"):
            out[p.name] = list(of_code(js_strings(p.read_text(encoding="utf-8"))))
    for name in PYTHON:
        p = SRC / name
        if p.exists():
            out[name] = list(of_code(python_strings(p.read_text(encoding="utf-8"))))
    return {name: list(dict.fromkeys(k)) for name, k in out.items()}


def not_text() -> set[str]:
    if not NOT_TEXT.exists():
        return set()
    lines = NOT_TEXT.read_text(encoding="utf-8").splitlines()
    return {line for line in lines if line and not line.startswith("# ")}


def codes() -> list[str]:
    return sorted(p.stem for p in LANGS.glob("*.json"))


def catalog(code: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((LANGS / f"{code}.json").read_text(encoding="utf-8"))
    return found


def missing(code: str) -> dict[str, list[str]]:
    """The texts without a translation: by source file, then those that another language has."""
    known = {key for key, out in catalog(code)["words"].items() if out.strip()} | not_text()
    left = {name: [k for k in keys if k not in known] for name, keys in texts().items()}
    listed = {k for keys in left.values() for k in keys}
    for other in codes():
        more = [k for k in catalog(other)["words"] if k not in known and k not in listed]
        left[f"put together while it runs (from {other}.json)"] = more
        listed |= set(more)
    return {name: keys for name, keys in left.items() if keys}


# Oarlink's rowing words, for Claude's report (translate.py): a language gives its own for each
TERMS = ("stroke", "catch", "drive", "finish", "recovery", "seat", "handle", "stall", "effort", "row")


def write(code: str, found: dict[str, Any]) -> None:
    words = dict(sorted(found["words"].items(), key=lambda x: (x[0].lower(), x[0])))
    text = json.dumps({**found, "words": words}, ensure_ascii=False, indent=1)
    (LANGS / f"{code}.json").write_text(text + "\n", encoding="utf-8", newline="\n")


def fill(code: str) -> int:
    """What a language lacks goes into its file with an empty translation; how many texts are empty."""
    found = catalog(code)
    for keys in missing(code).values():
        for key in keys:
            found["words"].setdefault(key, "")
    write(code, found)
    return sum(not out.strip() for out in found["words"].values())


def new(code: str, name: str, locale: str) -> int:
    if not re.fullmatch(r"[a-z]{2,3}", code) or code == "en" or code in codes():
        raise SystemExit(f"{code}: a new language's own code, two or three small letters")
    terms = ", ".join(f"{t} = " for t in TERMS)
    head = {"code": code, "name": name, "locale": locale, "terms": terms, "decimal": ",", "thousands": "."}
    write(code, {**head, "words": {}})
    return fill(code)


def main(args: list[str]) -> None:
    if args[:1] == ["--new"] and len(args) == 4:
        print(f"{LANGS / args[1]}.json: {new(*args[1:])} texts to translate; see CONTRIBUTING.md, Languages")
    elif args == ["--fill"]:
        for code in codes():
            print(f"{code}: {fill(code)} texts to translate")
    elif args:
        raise SystemExit(__doc__)
    else:
        for code in codes():
            for name, keys in missing(code).items():
                print(f"\n== {code} {name}")
                print("\n".join(keys))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main(sys.argv[1:])

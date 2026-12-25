"""The pages' languages: every text translated, every translation whole, and which one a device gets."""

import gzip
import json
import re
import shutil
import subprocess

import lang_keys
import pytest

from oarlink.web import page_language

CODES = sorted(p.stem for p in lang_keys.LANGS.glob("*.json"))
HOLES = re.compile(r"\{(\d+)[?}]")
PLURAL = re.compile(r"(?<=\w)\{(\d+)\}")
TAGS = re.compile(r"</?\d+/?>")


def words(code):
    return json.loads((lang_keys.LANGS / f"{code}.json").read_text(encoding="utf-8"))["words"]


@pytest.mark.parametrize("code", CODES)
def test_every_text_is_translated(code):
    """A new text on a page needs its line in web/lang/<code>.json: see CONTRIBUTING.md."""
    assert lang_keys.missing(code) == {}


@pytest.mark.parametrize("code", CODES)
def test_a_translation_has_the_holes_and_the_tags_of_its_text(code):
    wrong = []
    for key, out in words(code).items():
        if key != lang_keys.tidy(key):
            wrong.append(f"key: {key}")
        left_out = set(HOLES.findall(key)) ^ set(HOLES.findall(out))
        if left_out - set(PLURAL.findall(key)):  # "3 stroke{1}": the other language may need no ending
            wrong.append(f"holes: {key} -> {out}")
        if sorted(TAGS.findall(key)) != sorted(TAGS.findall(out)):
            wrong.append(f"tags: {key} -> {out}")
        if not out.strip() or ("\u2014" in out and "\u2014" not in key):
            wrong.append(f"text: {key} -> {out}")
    assert wrong == []


@pytest.mark.parametrize(
    ("chosen", "accept", "language"),
    [
        ("", "", "en"),
        ("", "nl-NL,nl;q=0.9,en;q=0.8", "nl"),
        ("", "en-US,en;q=0.9,nl;q=0.8", "en"),
        ("", "fr-FR,fr;q=0.9,nl;q=0.5", "nl"),
        ("", "nl;q=0, en;q=0.1", "en"),
        ("", "nl;q=0.2, en;q=0.9", "en"),
        ("", "*, ;q=,,", "en"),
        ("nl", "en-US", "nl"),
        ("en", "nl-NL", "en"),
        ("../x", "nl", "nl"),
    ],
)
def test_the_language_of_a_page(chosen, accept, language):
    assert page_language(chosen, accept, {"en", "nl"}) == language


SAMPLES = {
    "Settings": "Instellingen",
    "2:05.3": "2:05,3",
    "1,234.5 m": "1.234,5 m",
    "3 strokes": "3 halen",
    "1 stroke": "1 haal",
    "2026-12-25": "2026-12-25",
    "125,140,155,170,185": "125,140,155,170,185",
    "Nobody wrote this sentence before.": "Nobody wrote this sentence before.",
}


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_engine_on_its_own():
    """web/lang.js without a browser: words, numbers, and a text it doesn't know left as it is."""
    script = """
    const read = require("fs").readFileSync;
    globalThis.window = globalThis;
    const root = { style: {} };
    globalThis.document = { cookie: "", readyState: "loading", documentElement: root, addEventListener() {} };
    globalThis.MutationObserver = class { observe() {} };
    globalThis.CanvasRenderingContext2D = class { fillText() {} strokeText() {} measureText() {} };
    globalThis.confirm = globalThis.alert = () => {};
    globalThis.oarlinkCatalog = JSON.parse(read(process.argv[2], "utf8"));
    require("vm").runInThisContext(read(process.argv[1], "utf8"));
    console.log(JSON.stringify(JSON.parse(read(0, "utf8")).map((x) => tr(x))));
    """
    files = [str(lang_keys.SRC / "web" / "lang.js"), str(lang_keys.LANGS / "nl.json")]
    out = subprocess.run(
        ["node", "-e", script, *files],
        input=json.dumps(list(SAMPLES)),
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    assert dict(zip(SAMPLES, json.loads(out.stdout), strict=True)) == SAMPLES


def test_a_catalog_goes_out_packed():
    """What the page weighs with a language in it: the Pi's Wi-Fi carries it at each page."""
    size = len(gzip.compress(json.dumps(words("nl"), ensure_ascii=False).encode()))
    assert size < 80_000


def test_the_server_gives_each_device_its_language(tmp_path):
    pytest.importorskip("aiohttp")
    from test_login import make, visit

    async def scenario(client, _h):
        got = []
        for headers in (
            {"Accept-Language": "nl-NL"},
            {"Accept-Language": "nl-NL", "Cookie": "oarlink-lang=en"},
            {"Accept-Language": "de", "Cookie": "oarlink-lang=nl", "Accept-Encoding": "identity"},
        ):
            r = await client.get("/lang.js", headers=headers)
            text = await r.text()
            got.append((r.status, '"Settings":"Instellingen"' in text, "window.tr" in text))
        return got

    assert visit(make(tmp_path), scenario) == [(200, True, True), (200, False, True), (200, True, True)]

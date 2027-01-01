"""The pages' languages: every text translated, every translation whole, and which one a device gets."""

import gzip
import itertools
import json
import re
import shutil
import subprocess
from pathlib import Path

import lang_keys
import pytest

from oarlink import curves, devices_view, fitness, radio, radio_layout, session_views, settings, translate
from oarlink.web import page_language

CODES = lang_keys.codes()
HOLES = re.compile(r"\{(\d+)[?}]")
PLURAL = re.compile(r"(?<=\w)\{(\d+)\}")
TAGS = re.compile(r"</?\d+/?>")


def words(code):
    return lang_keys.catalog(code)["words"]


@pytest.mark.parametrize("code", CODES)
def test_every_text_is_translated(code):
    """A new text on a page needs its line in web/lang/<code>.json: see CONTRIBUTING.md."""
    assert lang_keys.missing(code) == {}


@pytest.mark.parametrize("code", CODES)
def test_a_catalog_says_which_language_it_is(code):
    found = lang_keys.catalog(code)
    assert found["code"] == code and found["locale"].startswith(code) and found["name"]
    assert found["decimal"] and found["decimal"] != found["thousands"]
    terms = dict(pair.split(" = ") for pair in found["terms"].split(";")[0].split(", "))
    assert set(lang_keys.TERMS) <= set(terms) and all(x.strip() for x in terms.values())


def test_a_new_language_starts_with_every_text(tmp_path, monkeypatch):
    """27 Dec 2026: a third language, complete from one command; those that only run-time makes too."""
    (tmp_path / "nl.json").write_bytes((lang_keys.LANGS / "nl.json").read_bytes())
    monkeypatch.setattr(lang_keys, "LANGS", tmp_path)
    lang_keys.main(["--new", "de", "Deutsch", "de-DE"])
    german = lang_keys.catalog("de")
    assert set(german["words"]) >= set(words("nl")) and not any(german["words"].values())
    assert {k for keys in lang_keys.missing("de").values() for k in keys} == set(german["words"])
    lang_keys.write("de", {**german, "words": {key: "x" for key in german["words"]}})
    assert lang_keys.missing("de") == {} and lang_keys.fill("de") == 0
    found = lang_keys.catalog("de")
    del found["words"]["{0} strokes"]
    lang_keys.write("de", found)
    assert "{0} strokes" in str(lang_keys.missing("de")) and lang_keys.fill("de") == 1
    for bad in ("en", "nl", "../x", "DE"):
        with pytest.raises(SystemExit):
            lang_keys.new(bad, "X", "x")


def test_a_text_not_translated_yet_stays_english():
    half = {"name": "Deutsch", "decimal": ",", "thousands": ".", "words": {"Settings": "", "Stop": "Halt"}}
    say = translate.Words(half)
    assert (say("Settings"), say("Stop")) == ("Settings", "Halt")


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


def quarters():
    """Every shape of the sentence under the quarters' curves (curves.py)."""
    first, last = {"power_w": 146}, {"power_w": 135}
    for kind in ("easy", "all"):
        for early in (12, -7, None):
            for middle in (9, -6, None):
                for late in (11, -5, None):
                    yield curves.sentence(kind, [first, last], {20: early, 50: middle, 80: late})


def coach_texts():
    """What the coach says, one of each shape, from real sessions and the coach's tests."""
    lines = (Path(__file__).parent / "data" / "coach_texts.txt").read_text(encoding="utf-8")
    return [*lines.splitlines(), *quarters()]


def on_the_page(texts, code="nl"):
    """web/lang.js without a browser: the texts in a language, and the English left in or between them."""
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
    const out = JSON.parse(read(0, "utf8")).map((x) => tr(x));
    console.log(JSON.stringify([out, [...oarlinkLang.missed, ...oarlinkLang.half]]));
    """
    files = [str(lang_keys.SRC / "web" / "lang.js"), str(lang_keys.LANGS / f"{code}.json")]
    out = subprocess.run(
        ["node", "-e", script, *files],
        input=json.dumps(list(texts)),
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_engine_on_its_own():
    """Words, numbers, and a text it doesn't know left as it is."""
    out, _ = on_the_page(SAMPLES)
    assert dict(zip(SAMPLES, out, strict=True)) == SAMPLES


@pytest.mark.parametrize("code", CODES)
@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_no_english_is_left_in_what_the_coach_says(code):
    """27 Dec 2026: "kracht 15% less early in the drive": a sentence half translated, and no test saw it."""
    _, left = on_the_page(coach_texts(), code)
    assert left == []


@pytest.mark.parametrize("code", CODES)
@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_uploads_say_it_as_the_pages_do(code):
    """translate.py, for what leaves without a page, against web/lang.js."""
    texts = [*SAMPLES, *coach_texts()]
    out, _ = on_the_page(texts, code)
    say = translate.words(code)
    assert [say(x) for x in texts] == out


def test_the_pages_language_is_kept_over_a_restart(tmp_path):
    path = tmp_path / "language.json"
    assert translate.PagesLanguage(path).code == "en"
    translate.PagesLanguage(path).seen("nl")
    assert translate.PagesLanguage(path).code == "nl"
    path.write_text('{"pages": "../x"}', encoding="utf-8")
    assert translate.PagesLanguage(path).code == "en"
    path.write_text("[]", encoding="utf-8")
    assert translate.PagesLanguage(path).code == "en"
    assert translate.words("en") is None and translate.describe("en") == "English"
    assert translate.describe("nl").startswith("Nederlands (nl)") and "haal" in translate.describe("nl")


@pytest.mark.parametrize("code", CODES)
def test_a_catalog_goes_out_packed(code):
    """What the page weighs with a language in it: the Pi's Wi-Fi carries it at each page."""
    size = len(gzip.compress(json.dumps(words(code), ensure_ascii=False).encode()))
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


def test_every_tablet_can_read_the_scripts():
    """One pattern a browser doesn't know and the whole script is gone: Safari before iOS 16.4 has no
    lookbehind, and the pages stayed empty there."""
    for path in sorted((lang_keys.SRC / "web").rglob("*.js")):
        assert not re.search(r"\(\?<[=!]", path.read_text(encoding="utf-8")), path.name


def progress_texts():
    """Every shape of the sentences on Progress (28 Dec 2026: one of them stood there in English)."""
    ways = ({"up": 1.2, "down": 0.8, "flat": 1.0}[w] for w in itertools.cycle(("up", "down", "flat")))
    numbers = {
        "steady_power_w": 100, "watts_per_beat": 1.0, "finish_long": -8, "interval_power_w": 160,
        "easy_length_cm": 115, "easy_back_pct": 45, "easy_peak_pct": 40, "hr_recovery": 25,
        "effort_peak_n": 600,
        "rhythm_ratio": 1.6, "rhythm_parked_s": 0.2, "rhythm_drive_s": 1.1, "steadiness": 60,
    }  # fmt: skip
    found = {session_views.progress_findings([], 12)[0]}
    for way, weeks, n in itertools.product(range(3), (None, 12), (1, 2, 8)):
        for _ in range(way):
            next(ways)
        last = {key: value * next(ways) for key, value in numbers.items()}
        points = []
        for i in range(n):
            part = i / max(1, n - 1)
            bests = {
                "time_s": {"500": 130.0 - i, "2000": 640.0 - i, "21097": 6000.0 - i, "42195": 12600.0 - i},
                "power_w": {"60": 200 + i, "1200": 150 + i},
            }
            point = {k: v + (last[k] - v) * part for k, v in numbers.items()}
            points.append({**point, "id": str(i), "started_at": 1_800_000_000 + i * 86400, "distance_m": 5000,
                           "rowing_s": 1800, "finish_long_n": 3, "bests": bests})  # fmt: skip
        found.update(session_views.progress_findings(points, weeks, 1_800_000_000 + n * 86400))
        fit = fitness.fitter(points, session_views._trend) or {"verdict": "", "lines": []}
        found.update(x for x in (fit["verdict"], *fit["lines"]) if x)
    hard = [{"started_at": 0, "bests": {"power_w": {"1200": 200}}, "steady_power_w": 100, "hr_high": 190}]
    for ftp, source in itertools.product((None, 150), ("settings", "intervals.icu")):
        numbers = {"ftp_w": ftp, "ftp_from": source, "max_hr": 180, "max_hr_from": source}
        for p in fitness.proposals(hard, numbers, 0):
            found.update(x for x in (p["text"], p["note"], p["button"]) if x)
    return sorted(found)


@pytest.mark.parametrize("code", CODES)
@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_no_english_is_left_on_progress(code):
    texts = progress_texts()
    assert len(texts) > 30
    out, left = on_the_page(texts, code)
    assert left == [], "\n".join(out)


def device_texts():
    """Every shape of the tiles on Devices, as the page joins them (28 Dec 2026: "Via de built-in radio")."""
    found = set()
    dongle = radio.Adapter(1, "hci1", "A8:29:DC:00:00:01", True)
    own = radio.Adapter(0, "hci0", "B8:27:EB:00:00:01", False)
    adapters = [[], [dongle, own], [own]]
    names = ("Seat pod", "Temperature sensor", "Motion sensor", "ANT+ strap 50392", "Polar H10 07C4D837")
    battery = {"percent": 19, "level": "low", "time": 1000.0}
    batteries = [[], [{**battery, "name": n} for n in names]]
    batteries.append([{**b, "stale": True, "time": 0.0} for b in batteries[1]])
    sources = (None, "ant_strap", "ble_strap", "pm5_app", "rower")
    kinds, seats = settings.SOURCE_KINDS, ("auto", "pod", "/dev/ttyUSB0")
    for n in range(4 * len(kinds)):
        s = settings.Settings()
        s.source.kind, s.source.rower_address = kinds[n % len(kinds)], "E1:2B:3C:4D:5E:6F"
        s.coach.seat_sensor, s.witmotion.enabled = seats[n % 3], True
        s.heart_rate.ant_strap, s.heart_rate.ble_strap = n % 4 < 2, n % 4 in (1, 2)
        s.outputs.heart_rate_sensor = s.outputs.ftms_bike = s.outputs.cps = True
        beat, dbm, on = sources[n % 5], (-60, -73, -92)[n // 3 % 3], n % 2 == 0
        status = {
            "time": 1010.0,
            "source": {"connected": on, "name": "SmartRow (chosen automatically)"},
            "metrics": {
                "heart_rate_bpm": 140 if beat else None,
                "heart_rate_source": beat,
                "stroke_rate_spm": 24.2,
                "temperature_c": 16.2 if on else None,
            },
            "outputs": {
                "ble": {
                    "devices": [
                        {"name": "Oarlink", "label": "FTMS rower", "apps": n % 3},
                        {"label": "copy of the pulley", "state": "no place"},
                    ]
                },
                "ANT+": {"failed": "no answer"} if n % 3 == 0 else {},
            },
        }
        rows = radio_layout.capacity(s, adapters[n % 3])
        signals = {"rower": dbm, "strap": dbm, "seat_pod": dbm}
        view = devices_view.build(status, s, batteries[n % 3], rows, [], signals)
        for t in view["devices"]:
            found.update((t["role"], t["name"], t["state"], " · ".join(t["facts"])))
            found.update([t["fix"]["label"]] if t["fix"] else [])
        for a in view["apps"]:
            found.update((a["what"], a["state"]))
        for r in rows:
            found.update([r["label"], *(r.get("missing") or [])])
            for part in (r.get("apps"), r.get("reads")):
                found.update(part["items"] if part else [])
    return sorted(found - {""})


@pytest.mark.parametrize("code", CODES)
@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_no_english_is_left_on_devices(code):
    texts = device_texts()
    assert len(texts) > 80
    out, left = on_the_page(texts, code)
    left = [x for x in left if not x.startswith("Polar H10")]  # a name
    assert left == [], "\n".join(out)

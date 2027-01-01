"""The pages in a real browser, on a phone, on a tablet and on a computer: every script runs without an
error, nothing sticks out sideways, and axe finds no breach of WCAG 2.2 AA (25 Dec 2026).

Runs where Playwright and a browser are (CI has a job for it); set OARLINK_BROWSER_TESTS=1 to fail
rather than skip without them."""

import json
import math
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import lang_keys
import pytest
from test_coach_page import rowed_session

from oarlink import settings
from oarlink.web import COOKIE, hash_pin, token_hash, verify_pin

REQUIRED = os.environ.get("OARLINK_BROWSER_TESTS") == "1"
try:
    from axe_playwright_python.sync_playwright import Axe
    from playwright.sync_api import Error, sync_playwright
except ImportError:
    if REQUIRED:
        raise
    pytest.skip("needs playwright and axe-playwright-python", allow_module_level=True)

SMARTROW = Path(__file__).parent / "data" / "smartrow_sniff2.log"
SIZES = {"phone": (375, 812), "tablet": (1280, 626), "computer": (1440, 900)}
RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
TOKEN = "a-login-for-this-test-only"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        for channel in (None, "chrome", "msedge"):  # Playwright's own, or the one on this computer
            try:
                b = p.chromium.launch(channel=channel)
                break
            except Error as exc:
                why = exc
        else:
            if REQUIRED:
                raise why
            pytest.skip("no browser for Playwright")
        yield b
        b.close()


class Oarlink:
    """Oarlink as its own process, with one saved session and this browser logged in."""

    def __init__(self, folder: Path, *argv: str, change=lambda s: None) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        sessions = folder / "state" / "sessions"
        sessions.mkdir(parents=True)
        with ThreadPoolExecutor(
            1
        ) as pool:  # it runs a loop of its own, which Playwright's thread has already
            self.session_id, _ = pool.submit(rowed_session, sessions).result()
        s = settings.Settings()
        s.web.port = port
        s.web.pin_hash = "set"  # no PIN fits it; the login below does
        s.source.kind = "smartrow"  # without a radio: the pages stay where they are, nobody rows
        s.sessions.directory = str(sessions)
        s.outputs.ant = s.heart_rate.ant_strap = s.temperature.ant = False
        change(s)
        path = folder / "settings.toml"
        settings.save(s, path)
        logins = {token_hash(TOKEN): time.time() + 3600}
        (folder / "web-logins.json").write_text(json.dumps(logins))
        self.url = f"http://127.0.0.1:{port}"
        self.log = (folder / "log.txt").open("wb")
        status = ["--status-file", str(folder / "status.json")]
        self.process = subprocess.Popen(
            [sys.executable, "-m", "oarlink", "--config", str(path), *status, *argv],
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        for _ in range(200):
            try:
                with urllib.request.urlopen(f"{self.url}/api/health", timeout=2):
                    return
            except (urllib.error.URLError, OSError):
                time.sleep(0.1)
        self.stop()
        raise AssertionError((folder / "log.txt").read_text(errors="replace"))

    def stop(self) -> None:
        self.process.kill()
        self.process.wait(10)
        self.log.close()


@pytest.fixture(scope="module")
def waiting(tmp_path_factory):
    oarlink = Oarlink(tmp_path_factory.mktemp("waiting"))
    yield oarlink
    oarlink.stop()


@pytest.fixture(scope="module")
def rowing(tmp_path_factory):
    replay = ["--source", "replay", "--replay", str(SMARTROW), "--loop"]
    oarlink = Oarlink(tmp_path_factory.mktemp("rowing"), *replay)
    yield oarlink
    oarlink.stop()


def opened(browser, oarlink, size, theme="dark", login=True, locale="en-US", **more):
    width, height = SIZES[size]
    context = browser.new_context(
        viewport={"width": width, "height": height},
        has_touch=size != "computer",
        color_scheme=theme,
        locale=locale,
        **more,
    )
    if login:
        context.add_cookies([{"name": COOKIE, "value": TOKEN, "url": oarlink.url}])
    page = context.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    return context, page, errors


def until(page, script, arg=None, seconds=10):
    """Waits until the script says true. Playwright's wait_for_function needs eval once it has to ask twice,
    and the pages' policy forbids that."""
    for _ in range(int(seconds * 10)):
        if page.evaluate(script, arg):
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"not true within {seconds} s: {script} {arg or ''}")


def check(page, errors):
    assert errors == []
    wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert wide <= 0, f"{wide} px too wide"
    assert page.locator("main").count() == 1  # a screen reader's way past the menu
    found = Axe().run(page, options={"runOnly": {"type": "tag", "values": RULES}}).response["violations"]
    said = [f"{v['id']}: {n['target']} {n['failureSummary']}" for v in found for n in v["nodes"]]
    assert not said, "\n".join(said)


PLACES = {
    "live": ("/", "#tiles, main"),
    "sessions": ("/#sessions", "main section.on"),
    "session": ("/#sessions/{id}", "#session.on, main section.on"),
    "progress": ("/#progress", "main section.on"),
    "devices": ("/devices", "main h1"),
    "settings": ("/settings", "#settings:not([hidden])"),
    "uploads": ("/settings#uploads", "#backup"),
}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("place", PLACES)
def test_a_page(browser, waiting, place, size):
    context, page, errors = opened(browser, waiting, size)
    path, there = PLACES[place]
    page.goto(waiting.url + path.format(id=waiting.session_id))
    page.locator(there).first.wait_for()
    page.wait_for_timeout(600)
    check(page, errors)
    context.close()


# A name, a date already in the language, and the device's own words: what may stand there untranslated
NAMES = re.compile(r"^(replay:|\w{2} \d+ \w+\.?$|\d+ \w+\.?$|SmartRow|smartrow|Nederlands$|Deutsch$)")


@pytest.mark.parametrize("code", lang_keys.codes())
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("place", PLACES)
def test_a_page_in_another_language(browser, waiting, place, size, code):
    context, page, errors = opened(browser, waiting, size, locale=lang_keys.catalog(code)["locale"])
    path, there = PLACES[place]
    page.goto(waiting.url + path.format(id=waiting.session_id))
    page.locator(there).first.wait_for()
    page.wait_for_timeout(600)
    assert page.evaluate("document.documentElement.lang") == code
    missed = page.evaluate("[...oarlinkLang.missed, ...oarlinkLang.half]")
    assert [m for m in missed if not NAMES.match(m)] == []
    check(page, errors)
    context.close()


def longer(text):
    """A text as long as German makes it: each word of four letters or more about a third longer."""
    parts = re.split(r"(</?\d+/?>|\{\d+\})", text)
    word = re.compile(r"[^\W\d_]{4,}")
    grown = (word.sub(lambda m: m[0] + "nungen"[: max(1, round(len(m[0]) * 0.3))], x) for x in parts[::2])
    return "".join(x for pair in zip(grown, [*parts[1::2], ""], strict=True) for x in pair)


def test_the_pages_have_room_for_a_language_with_longer_words(browser, waiting):
    """27 Dec 2026: before somebody translates everything into German and finds that it doesn't fit."""
    dutch = lang_keys.catalog("nl")
    catalog = {**dutch, "code": "de", "locale": "de-DE", "words": {k: longer(k) for k in dutch["words"]}}
    script = (lang_keys.SRC / "web" / "lang.js").read_text(encoding="utf-8")
    body = f"window.oarlinkCatalog={json.dumps(catalog)};\n{script}"
    context, page, errors = opened(browser, waiting, "phone", service_workers="block")
    page.route("**/lang.js", lambda r: r.fulfill(body=body, content_type="text/javascript; charset=utf-8"))
    for path, there in PLACES.values():
        page.goto("about:blank")
        page.goto(waiting.url + path.format(id=waiting.session_id))
        page.locator(there).first.wait_for()
        page.wait_for_timeout(300)
        assert page.evaluate("document.documentElement.lang") == "de"
        check(page, errors)
    context.close()


@pytest.mark.parametrize("locale", ["en-US", *(lang_keys.catalog(c)["locale"] for c in lang_keys.codes())])
def test_all_six_pages_fit_in_a_phones_bar(browser, waiting, locale):
    context, page, _ = opened(browser, waiting, "phone", locale=locale)
    page.set_viewport_size({"width": 320, "height": 640})
    page.goto(waiting.url + "/")
    page.locator(".site a").first.wait_for()
    # as wide as a phone's own letters, and the same on every computer; Linux has a much wider one
    page.add_style_tag(content=".site a { font-family: Arial, 'Liberation Sans' !important }")
    page.evaluate("document.querySelector('.site a[data-view=classes]').hidden = false")  # with Peloton on
    wide = "[...document.querySelectorAll('.site a')].filter((a) => a.scrollWidth > a.clientWidth).length"
    assert page.evaluate(wide) == 0
    context.close()


def test_the_language_is_chosen_on_the_device(browser, waiting):
    context, page, errors = opened(browser, waiting, "phone", login=False)
    page.goto(waiting.url + "/login")
    assert page.locator("h1").inner_text() == "Log in to Oarlink"
    page.locator("select[data-lang]").select_option("nl")
    page.get_by_role("heading", name="Inloggen bij Oarlink").wait_for()
    page.locator("select[data-lang]").select_option("en")
    page.get_by_role("heading", name="Log in to Oarlink").wait_for()
    check(page, errors)
    context.close()


@pytest.mark.parametrize("place", ["session", "uploads"])
def test_a_page_in_light(browser, waiting, place):
    context, page, errors = opened(browser, waiting, "tablet", theme="light")
    page.add_init_script("localStorage.setItem('oarlink-theme', 'light')")
    path, there = PLACES[place]
    page.goto(waiting.url + path.format(id=waiting.session_id))
    page.locator(there).first.wait_for()
    page.wait_for_timeout(600)
    assert page.evaluate("document.documentElement.dataset.theme") == "light"
    check(page, errors)
    context.close()


@pytest.mark.parametrize("size", SIZES)
def test_the_live_page_while_rowing(browser, rowing, size):
    context, page, errors = opened(browser, rowing, size)
    page.goto(rowing.url)
    until(page, "!!(state && state.rowing)")
    page.wait_for_timeout(1500)
    check(page, errors)
    context.close()


def test_the_login_comes_first(browser, waiting):
    context, page, errors = opened(browser, waiting, "phone", login=False)
    page.goto(f"{waiting.url}/settings")
    assert "/login" in page.url
    page.wait_for_timeout(400)
    check(page, errors)
    context.close()


def test_the_bar_goes_from_view_to_view(browser, waiting):
    context, page, errors = opened(browser, waiting, "phone")
    page.goto(waiting.url)
    for name, address in (("Sessions", "#sessions"), ("Progress", "#progress"), ("Settings", "/settings")):
        page.get_by_role("link", name=name).first.click()
        page.wait_for_timeout(300)
        assert address in page.url
    assert errors == []
    context.close()


@pytest.mark.parametrize("size", SIZES)
def test_a_session_is_chosen_deleted_and_put_back(browser, tmp_path, size):
    oarlink = Oarlink(tmp_path)
    try:
        context, page, errors = opened(browser, oarlink, size)
        page.on("dialog", lambda d: d.accept())
        page.goto(f"{oarlink.url}/#sessions")
        page.locator("#ssDelete").click()
        page.get_by_text("No sessions yet").wait_for()
        page.locator("#msgList").click()
        page.wait_for_timeout(300)
        check(page, errors)
        page.get_by_role("button", name="Put back").click()
        page.get_by_text("The session is back.").wait_for()
        assert not page.locator("#listDeleted").is_visible()
        page.locator("#listMonths li button").first.click()
        page.locator("#session.on").wait_for()
        page.locator("#sessPick").click()
        page.locator("#listMonths [aria-current]").wait_for()
        page.get_by_role("button", name="Drills").click()
        page.get_by_text("No such sessions.").wait_for()
        page.keyboard.press("Escape")
        assert not page.locator("#sessDlg").is_visible() and errors == []
        context.close()
    finally:
        oarlink.stop()


def test_another_pin_from_settings(browser, tmp_path):
    oarlink = Oarlink(tmp_path, change=lambda s: setattr(s.web, "pin_hash", hash_pin("135790")))
    try:
        context, page, errors = opened(browser, oarlink, "phone")
        page.goto(f"{oarlink.url}/settings#pi-actions")
        page.get_by_text("Change the PIN", exact=True).first.click()
        page.locator("#pin-now").fill("111111")
        page.locator("#pin-new").fill("246810")
        page.locator("#pin-again").fill("246811")
        page.locator("#pin-save").click()
        page.get_by_text("The two new PINs differ.").wait_for()
        page.locator("#pin-again").fill("246810")
        page.locator("#pin-save").click()
        page.get_by_text("Your current PIN is not right.").wait_for()
        check(page, errors)
        page.locator("#pin-now").fill("135790")
        page.locator("#pin-save").click()
        page.get_by_text("The PIN is changed.").first.wait_for()
        context.close()
    finally:
        oarlink.stop()
    assert verify_pin("246810", settings.load(tmp_path / "settings.toml").web.pin_hash)


def test_all_sessions_are_downloaded_and_put_back(browser, waiting, tmp_path):
    context, page, errors = opened(browser, waiting, "tablet")
    page.goto(f"{waiting.url}/settings#uploads")
    with page.expect_download() as got:
        page.get_by_role("link", name="Download all sessions").click()
    saved = tmp_path / got.value.suggested_filename
    got.value.save_as(saved)
    assert saved.name.startswith("oarlink-sessions-") and saved.suffix == ".zip"
    page.locator("#backup-file").set_input_files(saved)
    page.get_by_text("1 session already on the Pi, left as it was.").wait_for()
    assert errors == []
    context.close()


@pytest.fixture
def new_oarlink(tmp_path):
    def change(s):
        s.source.kind = "auto"

    oarlink = Oarlink(tmp_path, change=change)
    yield oarlink
    oarlink.stop()


def at_the_coach(browser, oarlink, size="tablet", locale="en-US"):
    context, page, errors = opened(browser, oarlink, size, locale=locale)
    page.route("**/api/restart", lambda route: route.fulfill(json={"ok": True}))
    page.goto(oarlink.url + "/setup")
    page.locator("#s-rower").wait_for()
    for _ in range(3):
        page.click("#next")
    page.locator("#s-coach").wait_for()
    return context, page, errors


def coach_settings(page):
    return page.evaluate("fetch('/api/settings').then((r) => r.json()).then((d) => d.settings.coach)")


def test_the_coachs_numbers_may_stay_empty(browser, new_oarlink):
    context, page, errors = at_the_coach(browser, new_oarlink)
    assert page.locator("#restart-note").is_visible()
    page.click("#next")
    page.locator("#s-links").wait_for()
    saved = coach_settings(page)
    assert (saved["weight_kg"], saved["max_hr"], saved["ftp_w"]) == (0, 0, 0)
    check(page, errors)
    context.close()


@pytest.mark.parametrize("size", SIZES)
def test_a_wrong_number_is_said_at_its_field(browser, new_oarlink, size):
    context, page, errors = at_the_coach(browser, new_oarlink, size, locale="nl-NL")
    page.fill("#w-weight", "82,5")
    page.fill("#w-maxhr", "18")
    page.click("#next")
    assert "Van 100 tot 230 bpm, of laat het leeg." in page.locator("#coach-numbers").text_content()
    assert page.evaluate("document.activeElement.id") == "w-maxhr"
    bottom = "(s) => document.querySelector(s).getBoundingClientRect().bottom"
    top = page.evaluate("document.querySelector('.setup-actions').getBoundingClientRect().top")
    assert page.evaluate(bottom, "#w-maxhr") <= top  # not behind the buttons
    assert page.locator("#s-coach").is_visible() and coach_settings(page)["weight_kg"] == 0
    check(page, errors)
    page.fill("#w-maxhr", "181")
    assert page.locator(".field-error:visible").count() == 0
    page.click("#next")
    page.locator("#s-links").wait_for()
    saved = coach_settings(page)
    assert (saved["weight_kg"], saved["max_hr"], saved["ftp_w"]) == (82.5, 181, 0)
    context.close()


@pytest.mark.parametrize("typed, kept", [("82", 82), ("82.5", 82.5), ("82,55", 82.6)])
def test_a_weight_with_and_without_a_decimal(browser, new_oarlink, typed, kept):
    context, page, _ = at_the_coach(browser, new_oarlink)
    page.fill("#w-weight", typed)
    page.click("#next")
    page.locator("#s-links").wait_for()
    assert coach_settings(page)["weight_kg"] == kept
    context.close()


def test_the_coach_off_asks_for_no_numbers(browser, new_oarlink):
    context, page, _ = at_the_coach(browser, new_oarlink)
    page.fill("#w-maxhr", "18")
    page.uncheck("#w-coach")
    assert not page.locator("#coach-numbers").is_visible()
    page.click("#next")
    page.locator("#s-links").wait_for()
    context.close()


@pytest.mark.parametrize("size", SIZES)
def test_full_screen_goes_on_and_off_on_every_page(browser, waiting, size):
    """27 Dec 2026, David: every page could leave it, only Live could go into it."""
    context, page, errors = opened(browser, waiting, size, locale="nl-NL")
    page.goto(waiting.url)
    page.add_style_tag(content="button { font-family: Verdana, 'DejaVu Sans' !important }")  # wide letters
    page.evaluate("document.documentElement.requestFullscreen()")
    for place in ("sessions", "progress", "devices", "settings"):
        page.wait_for_timeout(300)
        assert page.evaluate("!!document.fullscreenElement"), place
        at = page.frame_locator("#over") if page.locator("#over").count() else page
        at.locator(f".site a[data-view={place}]").click()
        page.wait_for_timeout(700)
        at = page.frame_locator("#over") if page.locator("#over").count() else page
        for on in (
            False,
            True,
        ):  # out of it, and in again, also from the frame that holds Devices and Settings
            at.get_by_role("button", name="Volledig scherm" if on else "Volledig scherm verlaten").click()
            until(page, "on => !!document.fullscreenElement === on", on)
            at.get_by_role("button", name="Volledig scherm verlaten" if on else "Volledig scherm").wait_for()
            assert page.evaluate("localStorage.getItem('fullScreen')") == ("on" if on else "off")
            assert at.locator("html").evaluate("e => e.scrollWidth <= e.clientWidth"), (place, on)
    assert errors == []
    context.close()


@pytest.mark.parametrize("place", ["devices", "settings"])
def test_full_screen_from_a_page_opened_by_itself(browser, waiting, place):
    context, page, errors = opened(browser, waiting, "tablet")
    page.goto(f"{waiting.url}/{place}")
    page.locator("#siteFull").click()
    until(page, "!!document.fullscreenElement")
    page.locator(
        ".site a[data-view=live]"
    ).click()  # a new page: the browser leaves it, the first tap brings it back
    page.locator("#menuBtn").click()
    until(page, "!!document.fullscreenElement")
    assert errors == []
    context.close()


@pytest.mark.parametrize("width, height", [(620, 900), (800, 1180), (812, 375)])
def test_the_full_screen_button_stays_in_the_page(browser, waiting, width, height):
    """Between the phone's bar below and a wide screen the row runs out of room: then on a second line."""
    context, page, errors = opened(browser, waiting, "tablet", locale="nl-NL")
    page.set_viewport_size({"width": width, "height": height})
    for place in ("", "#sessions", "devices", "settings"):
        page.goto(f"{waiting.url}/{place}")
        page.add_style_tag(content="* { font-family: Verdana, 'DejaVu Sans' !important }")  # wide letters
        page.wait_for_timeout(300)
        for on in (False, True):
            if place and on:
                page.locator("#siteFull").evaluate("b => { b.textContent = 'Volledig scherm verlaten'; }")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (place, on)
    assert errors == []
    context.close()


def test_the_hidden_picture_rests_until_the_floating_window_opens(browser, waiting):
    """27 Dec 2026, David: his tablet never went dark. Chrome keeps the screen on while a live video plays,
    also a hidden one of 2 pixels, and the floating window's picture always played."""
    context, page, errors = opened(browser, waiting, "tablet")
    page.goto(waiting.url)
    until(page, "pipVideo.readyState >= 1 && pipVideo.paused")  # it did load, for a quick start
    page.goto(waiting.url + "/#sessions")
    page.wait_for_timeout(700)  # longer than its redraw
    assert page.evaluate("pipVideo.paused && awakeVideo.paused && !wakeLock")
    # stands in for the browser's window, which a test browser may not open
    page.evaluate("pipVideo.requestPictureInPicture = () => Promise.resolve(); togglePip()")
    until(page, "!pipVideo.paused")
    page.evaluate("pipVideo.dispatchEvent(new Event('leavepictureinpicture'))")
    assert page.evaluate("pipVideo.paused")
    said = []
    page.on("dialog", lambda d: (said.append(d.message), d.accept()))
    page.evaluate("pipVideo.requestPictureInPicture = () => Promise.reject(new Error('no')); togglePip()")
    page.wait_for_timeout(300)
    assert said and page.evaluate("pipVideo.paused && !pipOn")  # refused: at rest again
    assert errors == []
    context.close()


STROKE = {
    "handle": [round(1.4 * math.sin(i / 60 * 2 * math.pi), 2) for i in range(61)],
    "seat": [None if 40 < i < 45 else round(math.sin(i / 60 * 2 * math.pi), 2) for i in range(61)],
    "easy_handle": [round(1.2 * math.sin(i / 60 * 2 * math.pi), 2) for i in range(61)],
    "easy_seat": None,
}
# The newest Chrome asks before it gives motion, as an iPhone does
ALLOWED = """window.DeviceMotionEvent ??= class extends Event {};
DeviceMotionEvent.requestPermission = async () => "granted";"""
# Keeping the screen on: a phone that saves its battery can refuse, and so does Chrome in CI
LOCK = """window.locks = { refuse: %s, held: 0 };
Object.defineProperty(navigator, "wakeLock", { value: { request: async () => {
  if (locks.refuse) throw new DOMException("refused", "NotAllowedError");
  const lock = new EventTarget();
  lock.release = async () => { locks.held--; lock.dispatchEvent(new Event("release")); };
  locks.held++; locks.last = lock;
  return lock;
} } });"""
MOTION = """setInterval(() => { if (window.still) return; const e = new Event("devicemotion");
  Object.defineProperty(e, "acceleration", { value: { x: 1, y: 0.1, z: 0.1 } }); dispatchEvent(e); }, 40)"""


@pytest.mark.parametrize("size", [(740, 290), (360, 740), (568, 250)])
def test_the_phone_on_the_handle_draws_your_strokes(browser, waiting, size):
    """The handle's page through a row: ready, a stroke, the network gone, no motion, stopped."""
    context, page, errors = opened(browser, waiting, "phone", locale="nl-NL")
    page.set_viewport_size({"width": size[0], "height": size[1]})
    oarlink = {"strokes": 7, "drawing": STROKE, "away": False}  # 7: of before this page was opened

    def samples(route):
        if oarlink["away"]:
            return route.abort()
        return route.fulfill(json={"taken": 1, "strokes": oarlink["strokes"], "drawing": oarlink["drawing"]})

    page.route("**/api/handle/samples", samples)
    page.add_init_script(ALLOWED)
    page.add_init_script(LOCK % "false")
    page.goto(waiting.url + "/handle")
    check(page, errors)
    page.evaluate(MOTION)
    page.locator("#go").click()

    def shows(title, text=None):
        until(page, "(t) => document.querySelector('#title').textContent === t", title)
        if text:
            page.get_by_text(text).wait_for()
        assert page.evaluate("[...oarlinkLang.missed, ...oarlinkLang.half]") == []
        check(page, errors)
        box = page.locator("#go").bounding_box()
        assert box["height"] >= 44 and box["x"] + box["width"] <= size[0]

    shows("Klaar om te roeien", "Je eerste haal verschijnt hier vanzelf.")
    until(page, "!!document.fullscreenElement")  # Start fills the screen
    full = page.locator("#full")
    until(page, "document.querySelector('#full').title === 'Volledig scherm verlaten'")
    box = full.bounding_box()
    assert min(box["width"], box["height"]) >= 44
    assert not page.locator("#stroke").is_visible()
    oarlink["strokes"] = 8
    page.locator("#stroke").wait_for()
    shows("Meet", "boven de lijn: doorhaal, eronder: terug")
    assert page.locator("#legend-seat").is_visible() and page.locator("#legend-easy").is_visible()
    assert page.locator("#now-seat").get_attribute("d").count("M") == 2  # the gap in its readings
    assert page.locator("#stroke").bounding_box()["height"] > size[1] * 0.45
    oarlink["away"] = True
    shows("Geen verbinding", "Roei door: je metingen worden bewaard.")
    assert not page.locator("#stroke").is_visible()
    oarlink.update(away=False, strokes=9, drawing={**STROKE, "seat": None})
    page.locator("#stroke").wait_for()
    assert not page.locator("#legend-seat").is_visible()
    # a new stroke is drawn from left to right, and seen to be new
    width = "Number(document.querySelector('#drawn-box').getAttribute('width'))"
    until(page, f"{width} === 640")
    page.evaluate(f"""() => {{ window.widths = [];
      new MutationObserver(() => widths.push({width}))
        .observe(document.querySelector("#drawn-box"), {{ attributes: true }}); }}""")
    before = page.locator("#now-handle").get_attribute("d")
    oarlink.update(strokes=10, drawing={**STROKE, "handle": [v * 0.9 for v in STROKE["handle"]]})
    until(page, "widths.length > 3 && widths.at(-1) === 640")
    assert page.evaluate("widths[0] < 200 && widths.every((w, i) => !i || w >= widths[i - 1])")
    assert page.locator("#before-handle").get_attribute("d") == before
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("() => { widths.length = 0; }")
    oarlink.update(strokes=11, drawing=STROKE)
    until(page, "widths.length > 0")
    assert page.evaluate("widths") == [640]
    page.evaluate("window.still = true")
    shows("Gestopt met meten")
    page.locator("#go").click()
    page.get_by_role("heading", name="Telefoon aan de hendel").wait_for()
    until(page, "!document.fullscreenElement")
    assert not full.is_visible()
    # left by the button: the next Start leaves the bars, until the button is used again
    for before, after in ((True, False), (False, True)):
        page.locator("#go").click()
        page.wait_for_timeout(300)
        assert page.evaluate("!!document.fullscreenElement") == before
        full.click()
        until(page, "(on) => !!document.fullscreenElement === on", after)
        page.locator("#go").click()
        until(page, "!document.fullscreenElement")
    assert errors == []
    context.close()


def test_the_handle_page_without_full_screen(browser, waiting):
    """An iPhone's browser has none: no button, and Start works as before."""
    context, page, errors = opened(browser, waiting, "phone")
    page.add_init_script(ALLOWED)
    page.add_init_script(LOCK % "false")
    page.add_init_script("""for (const name of ["fullscreenEnabled", "webkitFullscreenEnabled"])
      Object.defineProperty(document, name, { value: false });""")
    page.goto(waiting.url + "/handle")
    page.evaluate(MOTION)
    page.locator("#go").click()
    page.get_by_text("Stop", exact=True).wait_for()
    assert not page.locator("#full").is_visible()
    assert not page.evaluate("!!document.fullscreenElement")
    check(page, errors)
    context.close()


def test_claudes_report_in_another_language_can_be_written_again(browser, waiting):
    """27 Dec 2026: an English report between Dutch headings."""
    context, page, errors = opened(browser, waiting, "tablet", locale="nl-NL", service_workers="block")
    asked = []
    report = {"summary": "A calm row.", "went_well": ["The rhythm."], "to_watch": [], "next_session": "Easy."}
    steps = [
        {"minutes": 5, "zone": "Easy", "spm": 18, "note": "Relaxed"},
        {"minutes": 9, "zone": "Easy", "spm": 0},
    ]
    report["next_workout"] = {"name": "A calm half hour", "steps": steps}

    def session(route):
        data = route.fetch().json()
        done = len(asked) > 1
        data["claude"] = {**report, "summary": "Een rustige rit."} if done else report
        route.fulfill(json={**data, "claude_other_language": not done})

    def again(route):
        asked.append(route.request.post_data_json)
        if len(asked) == 1:
            return route.fulfill(status=502, json={"error": "Claude did not answer"})
        return route.fulfill(json={"ok": True})

    page.route(f"**/session/{waiting.session_id}.json", session)
    page.route("**/api/session/report", again)
    page.goto(f"{waiting.url}/#sessions/{waiting.session_id}")
    button = page.get_by_role("button", name="Schrijf het in het Nederlands (een paar cent)")
    assert page.get_by_text("A calm row.").get_attribute("lang") == "en"
    button.click()
    page.get_by_text("Het schrijven lukte niet: Claude gaf geen antwoord").wait_for()
    check(page, errors)
    button.click()
    page.get_by_text("Een rustige rit.").wait_for()
    left = page.evaluate("[...oarlinkLang.missed, ...oarlinkLang.half]")
    assert [m for m in left if not NAMES.match(m)] == []
    assert asked == [{"session": waiting.session_id}] * 2 and button.count() == 0
    sizes = page.evaluate(
        "[...document.querySelectorAll('#ssClaude p, #ssClaude h3, #ssClaude li')]"
        ".map((e) => getComputedStyle(e).fontSize)"
    )
    assert len(sizes) >= 5 and len(set(sizes)) == 1
    check(page, errors)
    context.close()


@pytest.mark.parametrize("locale", ["en-US", "nl-NL"])
@pytest.mark.parametrize("size", ["phone", "tablet"])
def test_every_choice_fits_its_list(browser, waiting, size, locale):
    """A choice longer than its list was cut off in the middle of a word (David's iPad, 27 Dec 2026)."""
    context, page, _ = opened(browser, waiting, size, locale=locale)
    for path in ("/settings", "/setup"):
        page.goto(waiting.url + path)
        page.wait_for_timeout(500)
        cut = page.evaluate("""() => {
          const pen = document.createElement("canvas").getContext("2d"), cut = [];
          for (const e of document.querySelectorAll("[hidden]"))
            if (!e.querySelector("#source-kind")) e.hidden = false;
          for (const e of document.querySelectorAll("details")) e.open = true;
          for (const s of document.querySelectorAll("select[id]")) {
            if (s.id === "source-kind") continue;  // never on the screen: the page's own two lists set it
            const c = getComputedStyle(s);
            const arrow = 18, sides = parseFloat(c.paddingLeft) + parseFloat(c.paddingRight);
            const room = s.clientWidth - sides - arrow;
            pen.font = c.font;
            for (const o of s.options)
              if (s.offsetWidth && pen.measureText(o.text).width > room) cut.push(o.text);
          }
          return cut;
        }""")
        assert cut == [], path
    context.close()


@pytest.mark.parametrize("size", SIZES)
def test_who_rows_is_chosen_with_a_tile(browser, tmp_path, size):
    oarlink = Oarlink(tmp_path)
    try:
        context, page, errors = opened(browser, oarlink, size)
        page.goto(oarlink.url)
        page.locator("#msgTitle").wait_for()
        page.wait_for_timeout(500)
        assert not page.locator("#who").is_visible() and not page.locator("#personBtn").is_visible()  # alone
        page.goto(f"{oarlink.url}/settings#people")
        page.get_by_label("Your own name").fill("Ann")
        page.get_by_label("Name of the other").fill("Bo")
        page.get_by_role("button", name="Add", exact=True).click()
        page.get_by_text("Added.").first.wait_for()
        check(page, errors)
        page.goto(oarlink.url)
        page.get_by_role("heading", name="Who is rowing?").wait_for()
        assert page.locator("#whoTiles .person").count() == 3
        check(page, errors)
        page.locator("#whoTiles .person", has_text="Bo").click()
        page.locator("#message.on").wait_for()
        page.goto(f"{oarlink.url}/#sessions")
        page.get_by_text("No sessions yet").wait_for()  # his own, not Ann's
        page.locator("#personBtn").click()
        page.wait_for_timeout(200)
        check(page, errors)
        page.locator("#whoDlgTiles .person", has_text="Ann").click()
        page.locator("#session.on").wait_for()
        context.close()
    finally:
        oarlink.stop()


@pytest.mark.parametrize("size", ["phone", "tablet"])
def test_progress_proposes_an_ftp_and_takes_it(browser, waiting, size):
    """30 Dec 2026: a tap puts it in the settings; "Not now" keeps it away on this device."""
    context, page, errors = opened(browser, waiting, size, service_workers="block")

    def more(route):
        data = route.fetch().json()
        data["fitter"] = {
            "verdict": "You are getting fitter.",
            "lines": ["Best 20 minutes: 180 W, now 200 W"],
        }
        data["proposals"] = [
            {"key": "ftp_w", "value": 190, "text": "FTP may be higher.", "note": None, "button": "Use 190 W"},
            {"key": "max_hr", "value": 186, "text": "Too low.", "note": "Change it there.", "button": None},
        ]
        route.fulfill(json=data)

    page.route("**/progress.json*", more)
    try:
        page.goto(waiting.url + "/#progress")
        page.get_by_text("You are getting fitter.").wait_for()
        assert page.locator("#pTips .tip").count() == 2 and page.locator("#pTips .use").count() == 1
        check(page, errors)
        page.locator("#pTips .use").click()
        page.locator("#pTips").get_by_text("Saved").wait_for()
        answer = page.evaluate("fetch('/api/settings').then((r) => r.json())")
        assert answer["settings"]["coach"]["ftp_w"] == 190
        page.locator("#pTips .tip").nth(1).locator(".later").click()
        page.reload()
        page.get_by_text("FTP may be higher.").wait_for()
        assert page.locator("#pTips .tip").count() == 1
        assert errors == []
    finally:
        context.close()


@pytest.mark.parametrize("size", ["phone", "tablet"])
def test_best_times_link_to_a_table_and_say_nothing_about_you(browser, waiting, size):
    """1 Jan 2027: each best time has its table on Rowing Level; the link holds only the distance."""
    context, page, errors = opened(browser, waiting, size, service_workers="block")

    def more(route):
        data = route.fetch().json()
        times = {"500": 110.5, "10000": 2579.6, "21097": 5939.7, "42195": 12245.0}
        data["bests"]["time_s"] = {
            k: {"value": v, "id": "x", "started_at": 1_798_000_000} for k, v in times.items()
        }
        route.fulfill(json=data)

    page.route("**/progress.json*", more)
    try:
        page.goto(waiting.url + "/#progress")
        page.locator("#pBestsNote").wait_for()
        assert page.locator("#pBests .v").all_inner_texts()[:4] == ["1:50.5", "43:00", "1:39:00", "3:24:05"]
        links = page.locator("#pBests a")
        assert [links.nth(i).get_attribute("href") for i in range(links.count())] == [
            f"https://rowinglevel.com/rowing-times/{p}-times"
            for p in ("500m", "10000m", "half-marathon", "marathon")
        ]
        check(page, errors)
    finally:
        context.close()

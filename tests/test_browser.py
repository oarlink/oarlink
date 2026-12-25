"""The pages in a real browser, on a phone, on a tablet and on a computer: every script runs without an
error, nothing sticks out sideways, and axe finds no breach of WCAG 2.2 AA (25 Dec 2026).

Runs where Playwright and a browser are (CI has a job for it); set OARLINK_BROWSER_TESTS=1 to fail
rather than skip without them."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from test_coach_page import rowed_session

from oarlink import settings
from oarlink.web import COOKIE, _token_hash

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

    def __init__(self, folder: Path, *argv: str) -> None:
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
        path = folder / "settings.toml"
        settings.save(s, path)
        logins = {_token_hash(TOKEN): time.time() + 3600}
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


def opened(browser, oarlink, size, theme="dark", login=True):
    width, height = SIZES[size]
    context = browser.new_context(
        viewport={"width": width, "height": height}, has_touch=size != "computer", color_scheme=theme
    )
    if login:
        context.add_cookies([{"name": COOKIE, "value": TOKEN, "url": oarlink.url}])
    page = context.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    return context, page, errors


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
    "session": ("/#session/{id}", "#session.on, main section.on"),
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
    for _ in range(40):  # (wait_for_function needs eval, which the page's policy forbids)
        if page.evaluate("!!(state && state.rowing)"):
            break
        page.wait_for_timeout(250)
    else:
        raise AssertionError("the page never saw the rowing")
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

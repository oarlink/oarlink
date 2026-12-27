"""The page of the phone on the handle in a real browser: made-up rowing goes in as the browser's own motion
events, and Oarlink times the strokes (25 Dec 2026). test_handle_strokes.py checks the timing itself."""

import json
import re
import socket
import time
import urllib.request

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect
from test_browser import COOKIE, SIZES, TOKEN, Oarlink, browser  # noqa: F401 (a fixture)
from test_browser import until as until_true
from test_handle_strokes import rowing

from oarlink.handle_strokes import HandleStrokes

# Motion events with their own time, as a phone gives them
FEED = """([samples, last]) => {
  window.fedAt ??= performance.now();  // the whole row ends here, whatever is given later
  for (const [t, x, y, z] of samples) {
    const e = new Event("devicemotion");
    Object.defineProperty(e, "acceleration", { value: { x, y, z } });
    Object.defineProperty(e, "timeStamp", { value: window.fedAt - 1000 * (last - t) });
    window.dispatchEvent(e);
  }
}"""
# The question an iPhone asks, and Chrome's newest versions too (161 in CI, 25 Dec 2026): answered here
ANSWER = """window.DeviceMotionEvent ??= class extends Event {};
DeviceMotionEvent.requestPermission = async () => "%s";"""
# Keeping the screen on: a phone that saves its battery can refuse, and so does Chrome in CI
LOCK = """window.locks = { refuse: %s, held: 0 };
Object.defineProperty(navigator, "wakeLock", { value: { request: async () => {
  if (locks.refuse) throw new DOMException("refused", "NotAllowedError");
  const lock = new EventTarget();
  lock.release = async () => { locks.held--; lock.dispatchEvent(new Event("release")); };
  locks.held++; locks.last = lock;
  return lock;
} } });"""
# A clock that stood still while the phone slept
SLEPT = "(lag) => { const real = performance.now.bind(performance); performance.now = () => real() - lag; }"


@pytest.fixture(scope="module")
def oarlink(tmp_path_factory):
    def on(s):
        s.handle.enabled = True
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            s.handle.https_port = free.getsockname()[1]

    o = Oarlink(tmp_path_factory.mktemp("phone"), change=on)
    yield o
    o.stop()


@pytest.fixture
def phone(browser, oarlink, request):  # noqa: F811
    width, height = SIZES["phone"]
    context = browser.new_context(viewport={"width": width, "height": height}, has_touch=True, locale="en-US")
    context.add_cookies([{"name": COOKIE, "value": TOKEN, "url": oarlink.url}])
    page = context.new_page()
    page.set_default_timeout(8000)
    page.add_init_script(ANSWER % getattr(request, "param", "granted"))
    page.add_init_script(LOCK % "false")
    page.goto(oarlink.url + "/handle")
    yield page
    context.close()


def at_oarlink(oarlink):
    asked = urllib.request.Request(oarlink.url + "/api/handle", headers={"Cookie": f"{COOKIE}={TOKEN}"})
    with urllib.request.urlopen(asked, timeout=5) as r:
        return json.load(r)


def until(oarlink, samples):
    """What Oarlink has, once that many samples have come."""
    for _ in range(80):
        if (now := at_oarlink(oarlink))["samples"] >= samples:
            break
        time.sleep(0.1)
    return now


def says(page, title):
    expect(page.locator("#title")).to_have_text(title, timeout=8000)


def test_a_row_with_the_network_gone_for_a_while(phone, oarlink):
    before = at_oarlink(oarlink)
    row = [[t, *(round(v, 3) for v in xyz)] for t, *xyz in rowing(20)]
    first, second = row[: len(row) // 2], row[len(row) // 2 :]
    phone.get_by_role("button", name="Start").click()
    says(phone, "Starting")
    phone.evaluate(FEED, [first, row[-1][0]])
    says(phone, re.compile("Ready to row|Measuring"))
    until(oarlink, before["samples"] + len(first))
    phone.context.set_offline(True)
    phone.evaluate(FEED, [second, row[-1][0]])
    says(phone, "No connection")
    assert at_oarlink(oarlink)["samples"] == before["samples"] + len(first)
    phone.context.set_offline(False)
    after = until(oarlink, before["samples"] + len(row))
    assert after["samples"] == before["samples"] + len(row)  # nothing lost, nothing twice
    timer = HandleStrokes()
    timed = sum(len(timer.add(*s)) for s in row)
    assert timed > 12 and abs(after["strokes"] - before["strokes"] - timed) <= 1
    expect(phone.locator("#now-handle")).to_have_attribute("d", re.compile("^M.*L"))  # a stroke drawn
    says(phone, "Stopped measuring")  # the phone gives nothing any more
    phone.get_by_role("button", name="Stop").click()
    says(phone, "Not measuring")


@pytest.mark.parametrize("phone", ["denied"], indirect=True)
def test_a_phone_that_says_no(phone):
    phone.get_by_role("button", name="Start").click()
    says(phone, "Not measuring")
    expect(phone.locator("#msg")).to_contain_text("didn't allow motion")
    expect(phone.get_by_role("button", name="Start")).to_be_visible()  # to try again


def test_a_phone_that_slept_first(phone, oarlink):
    """Chrome's clock can stand still while the phone sleeps: the samples are still of now."""
    before, lag = at_oarlink(oarlink)["samples"], 600_000
    phone.evaluate(SLEPT, lag)
    phone.get_by_role("button", name="Start").click()
    row = rowing(3)
    phone.evaluate(FEED, [row, row[-1][0]])
    now = until(oarlink, before + len(row) // 4)  # its start lies before the end of the row above
    assert now["samples"] > before
    assert now["connected"], "the samples were put ten minutes back"


STILL = """() => setInterval(() => {
  const e = new Event("devicemotion");
  Object.defineProperty(e, "acceleration", { value: { x: 0, y: 0, z: 0 } });
  window.dispatchEvent(e);
}, 100)"""


def test_the_screen_stays_on_or_the_page_says_so(phone):
    phone.evaluate("() => { locks.refuse = true; }")
    phone.evaluate(STILL)
    phone.get_by_role("button", name="Start").click()
    says(phone, "Measuring, but the screen may go off")
    phone.evaluate("() => { locks.refuse = false; }")
    says(phone, "Ready to row")  # asked again by itself
    phone.evaluate("() => locks.last.release()")  # the phone takes it back
    until_true(phone, "() => locks.held === 1")
    phone.get_by_role("button", name="Stop").click()
    until_true(phone, "() => locks.held === 0")

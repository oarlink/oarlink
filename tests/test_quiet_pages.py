# SPDX-License-Identifier: GPL-3.0-only
"""The pages that follow the row write only what changes (web/draw.js), for screen readers."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_coach_page import coach_js

import oarlink

WEB = Path(oarlink.__file__).parent / "web"

# Just enough of a page for draw.js: each write is counted
PAGE = """
let writes = 0;
globalThis.tr = (text) => text;  // web/lang.js, in English
const element = () => {
  const el = { _t: "", _h: "", _c: "", _off: false, childElementCount: 0 };
  const field = (name, key, after) => Object.defineProperty(el, name, {
    get: () => el[key], set: (v) => { writes++; el[key] = v; if (after) after(v); } });
  field("textContent", "_t", () => { el.childElementCount = 0; });
  field("innerHTML", "_h", (v) => {
    el._t = v.replace(/<[^>]*>/g, "");
    el.childElementCount = (v.match(/<[a-z]/g) || []).length;
  });
  field("className", "_c"); field("hidden", "_off");
  return el;
};
const count = (what) => { writes = 0; what(); return writes; };
"""

STEPS = """
const a = element(), b = element();
const out = {
  first: count(() => { put(a, "20"); putClass(a, "tile"); hide(a, true); putHtml(b, "<b>95</b>"); }),
  again: count(() => { put(a, 20); putClass(a, "tile"); hide(a, 1); putHtml(b, "<b>95</b>"); }),
  other: count(() => { put(a, "21"); hide(a, false); putHtml(b, "<b>96</b>"); }),
  // the same words without the markup, and the same markup after plain words, are changes
  to_text: count(() => put(b, "96")), to_html: count(() => putHtml(b, "<b>96</b>")),
};
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_the_same_again_is_not_written(tmp_path: Path) -> None:
    script = tmp_path / "draw-test.js"
    script.write_text(PAGE + (WEB / "draw.js").read_text(encoding="utf-8") + STEPS, encoding="utf-8")
    done = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"first": 4, "again": 0, "other": 3, "to_text": 1, "to_html": 1}


def between(file: str, start: str, end: str) -> str:
    text = coach_js() if file == "coach.js" else (WEB / file).read_text(encoding="utf-8")
    at = text.index(start)
    return text[at : text.index(end, at)]


@pytest.mark.parametrize(
    ("file", "start", "end"),
    [
        ("coach.js", "function curveHead(", "// ---------"),
        ("coach.js", "function renderSummary(", "// ---------"),
        ("coach.js", "function setBar(", "// ---------"),
        ("coach.js", "function render()", '$("close").addEventListener'),
        ("coach.js", "async function poll()", "// ---------"),
        ("coach.js", "function sessionButtons(", "// Problems that stay"),
        ("devices.js", "async function refresh()", "setInterval(refresh"),
        ("settings.js", "async function refresh()", "let formFilled"),
        ("settings.js", "function drawUpdate(", "function watchUpdate"),
        ("setup.js", "async function drawChecks()", "function watchChecks"),
    ],
)
def test_what_is_drawn_at_every_look_goes_through_draw_js(file: str, start: str, end: str) -> None:
    """23 Dec 2026, David with TalkBack: the buttons on Live and Devices could not be pressed. Live
    wrote the same words to about 30 places several times a second."""
    direct = re.findall(
        r".*\.(?:textContent|innerHTML|hidden|className) = .*|.*replaceChildren.*", between(file, start, end)
    )
    assert direct == []


def test_nothing_that_is_redrawn_is_read_out_by_itself() -> None:
    devices = (WEB / "devices.html").read_text(encoding="utf-8")
    assert "aria-live" not in devices and 'id="said" class="sr" role="status"' in devices
    for page in ("coach.html", "devices.html", "settings.html", "setup.html"):
        assert '<script src="/draw.js"></script>' in (WEB / page).read_text(encoding="utf-8"), page


def test_the_header_status_is_a_link_for_the_keyboard_and_the_videos_are_not_there_for_a_reader() -> None:
    coach = (WEB / "coach.html").read_text(encoding="utf-8")
    assert "display:contents" not in coach  # such a link can't have the focus
    assert all('aria-hidden="true"' in v for v in re.findall(r"<video[^>]*>", coach))
    assert 'awakeVideo.setAttribute("aria-hidden", "true")' in coach_js()

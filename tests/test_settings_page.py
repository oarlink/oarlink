# SPDX-License-Identifier: GPL-3.0-only
"""The Settings page shows what the Pi has (web/settings-rules.js, run in Node with a stand-in page)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import oarlink
from oarlink.settings import SOURCE_KINDS

WEB = Path(oarlink.__file__).parent / "web"
RULES = WEB / "settings-rules.js"

# Only what settings-rules.js asks of a page: elements by id, each its own label
PAGE = """
const elements = new Map();
const element = (id) => ({
  id, checked: false, value: "", textContent: "", disabled: false, hidden: false, dataset: {},
  classList: { toggle() {} }, matches: () => false, closest() { return this; },
  querySelector() { return this.note || (this.note = element(id + "-note")); },
  append() {}, before() {}, after() {}, addEventListener() {},
});
global.$ = (id) => elements.get(id) || elements.set(id, element(id)).get(id);
global.document = { createElement: () => element("") };
global.showDependents = () => {};
global.window = global;
global.tr = (text) => text;  // web/lang.js, in English
let onPi = {};
global.fillForm = async () => { for (const [id, on] of Object.entries(onPi)) $(id).checked = on; };
global.drawLinks = () => {};
"""

STEPS = """
const switches = () => ({
  raw: $("raw-data").checked, claude: $("claude-on").checked, greyed: $("raw-data").disabled,
});
const fill = async (save, raw, claude) => {
  onPi = { "save-sessions": save, "raw-data": raw, "claude-on": claude };
  await fillForm();
  return switches();
};
(async () => {
  const out = {};
  drawLinks([]);  // the links came in before the settings: the form is still empty
  out.links_first = await fill(true, true, true);
  $("save-sessions").checked = false; applyRules();
  out.save_off = switches();
  $("save-sessions").checked = true; applyRules();
  out.save_on_again = switches();
  $("save-sessions").checked = false; applyRules();
  out.off_on_the_pi = await fill(true, false, false);
  out.save_off_on_the_pi = await fill(false, false, false);
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_switches_show_what_the_pi_has(tmp_path):
    """23 Dec 2026: the raw data was on, and the page showed it as off once the list of links came in
    before the settings."""
    script = tmp_path / "page.js"
    script.write_text(PAGE + RULES.read_text(encoding="utf-8") + STEPS, encoding="utf-8")
    run = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    on = {"raw": True, "claude": True, "greyed": False}
    off = {"raw": False, "claude": False, "greyed": False}
    assert seen["links_first"] == on
    assert seen["save_off"] == {**off, "greyed": True}
    assert seen["save_on_again"] == on  # the page remembers them
    assert seen["off_on_the_pi"] == off  # but what the Pi says goes first
    assert seen["save_off_on_the_pi"] == {**off, "greyed": True}


# What settings-save.js asks of settings.js, on a clock a hundred times as fast. The Pi here can
# leave a save without an answer: `quiet`.
SAVE_PAGE = """
const realTimeout = setTimeout;
global.setTimeout = (f, ms) => realTimeout(f, (ms || 0) / 100);
const listeners = {};
$("settings").addEventListener = (type, f) => { listeners[type] = f; };
$("changes").closest = () => ({ classList: { toggle() {} } });
global.settingsProblem = () => {};
const stored = new Map();
global.sessionStorage = {
  getItem: (k) => (stored.has(k) ? stored.get(k) : null),
  setItem: (k, v) => stored.set(k, v), removeItem: (k) => stored.delete(k),
};
const pi = { outputs: { heart_rate_sensor: true, smartrow_copy: true, ant: true } };
const KEYS = Object.keys(pi.outputs);
let quiet = false;
const copy = () => JSON.parse(JSON.stringify(pi));
const answer = () => ({ settings: copy(), needs_restart: [], session_running: false });
global.api = async (path, body, waitMs) => {
  if (quiet) {
    await new Promise((_, no) => { if (waitMs) setTimeout(() => no(new Error("aborted")), waitMs); });
  }
  if (body) Object.assign(pi.outputs, body.outputs);
  return answer();
};
global.formSettings = () => ({ outputs: Object.fromEntries(KEYS.map((k) => [k, $(k).checked])) });
global.fillForm = async () => { for (const k of KEYS) $(k).checked = pi.outputs[k]; return answer(); };
"""

SAVE_STEPS = """
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const turn = (id, on) => { $(id).checked = on; listeners.change({ target: $(id) }); };
const seen = () => ({
  text: $("changes").textContent, again: !$("save-again").hidden, pi: { ...pi.outputs },
});
(async () => {
  const out = {};
  await fillForm();
  quiet = true;
  turn("smartrow_copy", false);
  await wait(3000);
  out.waiting = seen();
  turn("ant", false);
  // until it says so, not for a set time: a busy computer runs these fast clocks late
  for (let i = 0; i < 1000 && seen().text === "Saving\u2026"; i++) await wait(1000);
  out.gave_up = seen();
  quiet = false;
  saveUnanswered();  // the page's next look at the Pi
  for (let i = 0; i < 1000 && seen().text !== "Saved."; i++) await wait(100);
  out.answered = seen();
  quiet = true;
  turn("ant", true);
  for (let i = 0; i < 1000 && !seen().text.startsWith("Not saved"); i++) await wait(100);
  turn("ant", false);  // put back as it was: nothing left to save
  for (let i = 0; i < 1000 && seen().again; i++) await wait(100);
  out.put_back = seen();
  out.kept = stored.size;
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_a_save_without_an_answer_is_said_and_sent_again(tmp_path):
    """24 Dec 2026: with no answer from the Pi the page waited without end, kept saying "Saved." and
    sent no later change either."""
    script = tmp_path / "save.js"
    save = (WEB / "settings-save.js").read_text(encoding="utf-8")
    script.write_text(PAGE + SAVE_PAGE + save + SAVE_STEPS, encoding="utf-8")
    run = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    before = {"heart_rate_sensor": True, "smartrow_copy": True, "ant": True}
    after = {**before, "smartrow_copy": False, "ant": False}
    assert seen["waiting"] == {"text": "Saving\u2026", "again": False, "pi": before}
    assert seen["gave_up"]["text"].startswith("Not saved: Oarlink does not answer.")
    assert seen["gave_up"]["again"] and seen["gave_up"]["pi"] == before
    assert seen["answered"] == {"text": "Saved.", "again": False, "pi": after}
    assert not seen["put_back"]["again"] and seen["put_back"]["pi"] == after
    assert seen["kept"] == 0


def test_every_kind_of_rower_can_be_chosen_in_settings_and_in_the_first_setup():
    """And the brands stand on the alphabet, the same list on both pages."""
    settings, setup, nav = (
        (WEB / name).read_text(encoding="utf-8")
        for name in ("settings.html", "setup.html", "settings-nav.js")
    )

    def options(page, select):
        part = page.split(f'<select id="{select}">')[1].split("</select>")[0]
        return re.findall(r'<option value="(\w+)">([^<]+)</option>', part)

    kinds = [kind for kind, _ in options(settings, "source-kind")]
    assert sorted(kinds) == sorted(SOURCE_KINDS)
    types = nav.split("const TYPES = {")[1].split("};")[0]
    types = re.sub(r"//.*", "", types)
    assert re.findall(r'"(\w+)"', types) == kinds  # the same order
    groups = re.findall(r"^    (\w+): \[", types, re.M)
    assert groups == [value for value, _ in options(settings, "rower-type")]

    brands = options(setup, "w-brand")
    names = [re.match(r"\w+", name).group().lower() for _, name in brands[1:]]
    assert names == sorted(names)
    assert set(brands) <= set(options(settings, "source-kind"))
    radios = re.findall(r'name="rower" value="(\w+)"', setup)
    assert {*radios, *(kind for kind, _ in brands)} - {"brand"} == set(SOURCE_KINDS)


def test_outputs_without_devices_leave_no_loose_comma():
    """25 Dec 2026, David: "Outputs: , ANT+, coach" while no app device was offered."""
    js = (WEB / "settings.js").read_text(encoding="utf-8")
    assert 'radiosText(value.devices, value.places) || "Bluetooth: nothing offered to apps now"' in js
    assert "value && value.devices && value.devices.length" in js

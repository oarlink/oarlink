# SPDX-License-Identifier: GPL-3.0-only
"""The Settings page shows what the Pi has (web/settings-rules.js, run in Node with a stand-in page)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import oarlink

RULES = Path(oarlink.__file__).parent / "web" / "settings-rules.js"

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

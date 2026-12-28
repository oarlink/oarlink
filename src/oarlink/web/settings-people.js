// SPDX-License-Identifier: GPL-3.0-only
// The people who row here (people.py, 28 Dec 2026): add, rename, remove. Who rows is chosen on Live.
"use strict";

(() => {
  let people = { list: [], current: null };
  /** @returns {[HTMLLabelElement, HTMLInputElement]} */
  const field = (label, value) => {
    const l = document.createElement("label"), i = document.createElement("input");
    l.className = "field";
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = label;
    i.type = "text";
    i.maxLength = 20;
    i.value = value || "";
    i.autocomplete = "off";
    l.append(name, i);
    return [l, i];
  };
  const button = (text, act, cls) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    if (cls) b.className = cls;
    b.addEventListener("click", act);
    return b;
  };
  const say = (text, bad) => { $("people-said").textContent = text; $("people-said").className = bad ? "warn" : "muted"; };

  async function send(path, body, done) {
    try {
      people = await api(path, body);
      draw();
      say(done);
    } catch (e) { say(e.message, true); }
  }

  function row(p) {
    const li = document.createElement("li"), name = document.createElement("b"), two = document.createElement("div");
    name.textContent = p.name;
    name.translate = false;
    two.className = "two";
    two.append(button("Rename", () => {
      const [label, input] = field("Name", p.name);
      const save = () => send("/api/people/rename", { person: p.id, name: input.value }, "Saved.");
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); save(); } });
      li.replaceChildren(label, button("Save", save, "primary"), button("Cancel", draw));
      input.focus();
      input.select();
    }));
    if (p.id !== "1") {
      two.append(button("Remove", () => {
        if (confirm(window.oarlinkLang.keep(tr("Remove {0}? The sessions and links go too, for good after 30 days. Until then, add the same name to have them back.").replace("{0}", p.name)))) {
          send("/api/people/remove", { person: p.id }, "Removed.");
        }
      }, "danger"));
    }
    li.append(name, two);
    return li;
  }

  let own = null, fresh = null;
  function draw() {
    const known = people.list.filter((p) => !p.guest), several = known.length > 1;
    const now = people.list.find((p) => p.id === people.current);
    $("people-list").replaceChildren(...(several ? known.map(row) : []));
    $("people-one").hidden = several;
    $("people-many").hidden = !several;
    const box = $("people-add");
    box.replaceChildren();
    own = null;
    if (known.length === 1 && !known[0].name) {
      const [label, input] = field("Your own name");
      own = input;
      box.append(label);
    }
    const [label, input] = field(several ? "Name of someone new" : "Name of the other");
    fresh = input;
    const add = () => send("/api/people/add", { name: fresh.value, own: own ? own.value : "" }, "Added. The live page now asks who rows.");
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
    box.append(label, button("Add", add, "primary"));
    for (const el of document.querySelectorAll(".whose")) {
      el.hidden = !several || !now;
      if (several && now) {
        el.textContent = window.oarlinkLang.keep(tr(el.dataset.key
          ? "This key is for the sessions of {0}, who rows now. For someone else's: choose them on Live first."
          : "These are the settings of {0}, who rows now. For someone else: choose them on Live first.")
          .replace("{0}", now.guest ? tr("Guest") : now.name));
      }
    }
  }

  async function load() {
    try { people = await api("/api/people"); draw(); } catch (e) { /* Oarlink restarting */ }
  }
  load();
})();

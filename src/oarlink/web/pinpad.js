// SPDX-License-Identifier: GPL-3.0-only
// An on-screen number pad for the PIN (21 Dec 2026): big keys on the tablet on the rower, where the
// system keyboard covered half the screen. Any <div class="pinpad" data-fields="id id" data-ok="id">
// gets keys 1-9, delete, 0 and OK; they type into the PIN field last tapped (the first by default),
// and OK presses the button named in data-ok. On a touch screen the system keyboard stays away for
// these fields; a password manager still works, and so do a real keyboard's keys, wherever the focus
// is on the page (25 Dec 2026: after one click on the pad they went nowhere).
"use strict";

(() => {
  const touch = window.matchMedia("(pointer: coarse)").matches;
  for (const pad of document.querySelectorAll(".pinpad")) {
    const fields = pad.dataset.fields.split(" ").map((id) => document.getElementById(id)).filter(Boolean);
    if (!fields.length) continue;
    let target = fields[0];
    for (const f of fields) {
      if (touch) f.setAttribute("inputmode", "none");
      f.addEventListener("focus", () => { target = f; });
    }
    const type = (k) => {
      const max = Number(target.getAttribute("maxlength")) || 12;
      if (k === "del") target.value = target.value.slice(0, -1);
      else if (target.value.length < max) target.value += k;
      target.dispatchEvent(new Event("input", { bubbles: true }));
    };
    // with two fields (choose, then again): OK or Enter on the first goes on to the second
    const onward = () => {
      const next = fields[fields.indexOf(target) + 1];
      if (!next || next.offsetParent === null || next.value || !target.value) return false;
      next.focus();
      return true;
    };
    const ok = () => { if (!onward()) document.getElementById(pad.dataset.ok)?.click(); };
    for (const f of fields) {
      f.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && onward()) { e.preventDefault(); e.stopImmediatePropagation(); }
      });
    }
    // A press on the pad leaves the focus in the field, so the keyboard goes on typing there.
    pad.addEventListener("mousedown", (e) => e.preventDefault());
    document.addEventListener("keydown", (e) => {
      if (pad.offsetParent === null || e.ctrlKey || e.altKey || e.metaKey) return;
      const at = document.activeElement;
      if (at && at.matches("input, textarea, select")) return;  // it takes the keys itself
      if (/^[0-9]$/.test(e.key)) type(e.key);
      else if (e.key === "Backspace") type("del");
      else if (e.key === "Enter" && (!at || at === document.body)) ok();  // on a button, Enter is that button's
      else return;
      e.preventDefault();
    });
    const keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "del", "0", "ok"];
    pad.setAttribute("role", "group");
    pad.setAttribute("aria-label", "Number pad");
    pad.replaceChildren(...keys.map((k) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = k === "ok" ? "primary" : k === "del" ? "del" : "";
      b.textContent = k === "del" ? "\u232B" : k === "ok" ? "OK" : k;
      if (k === "del") b.setAttribute("aria-label", "Delete");
      b.addEventListener("click", () => {
        if (k === "ok") ok(); else type(k);
      });
      return b;
    }));
  }
})();

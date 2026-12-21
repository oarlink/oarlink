// SPDX-License-Identifier: GPL-3.0-only
// An on-screen number pad for the PIN (21 Dec 2026): big keys on the tablet on the rower, where the
// system keyboard covered half the screen. Any <div class="pinpad" data-fields="id id" data-ok="id">
// gets keys 1-9, delete, 0 and OK; they type into the PIN field last tapped (the first by default),
// and OK presses the button named in data-ok. On a touch screen the system keyboard stays away for
// these fields; a real keyboard and a password manager still work.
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
        if (k === "ok") {
          // with two fields (choose, then again): OK on the first goes on to the second
          const next = fields[fields.indexOf(target) + 1];
          if (next && next.offsetParent !== null && !next.value) { next.focus(); return; }
          const ok = document.getElementById(pad.dataset.ok);
          if (ok) ok.click();
          return;
        }
        const max = Number(target.getAttribute("maxlength")) || 12;
        if (k === "del") target.value = target.value.slice(0, -1);
        else if (target.value.length < max) target.value += k;
        target.dispatchEvent(new Event("input", { bubbles: true }));
      });
      return b;
    }));
  }
})();

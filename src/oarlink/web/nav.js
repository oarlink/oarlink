// SPDX-License-Identifier: GPL-3.0-only
// The bar with Oarlink's pages (nav.css), the same on each page. The live page holds Sessions,
// Progress and Classes itself, so it says which one is open; Classes shows once there are any.
"use strict";

window.oarlinkNav = (() => {
  const links = [...document.querySelectorAll(".site a[data-view]")];
  const link = (view) => links.find((a) => a.dataset.view === view);
  const keep = (key, on) => { try { localStorage.setItem(key, on ? "1" : ""); } catch (e) { /* storage off: fine */ } };
  const kept = (key) => { try { return localStorage.getItem(key) === "1"; } catch (e) { return false; } };
  const nav = {
    here(view) {
      for (const a of links) {
        if (a.dataset.view === view) a.setAttribute("aria-current", "page");
        else a.removeAttribute("aria-current");
      }
    },
    classes(on) { keep("hasClasses", on); link("classes").hidden = !on; },
    fresh(on) {  // a summary not opened yet
      const a = link("sessions");
      a.classList.toggle("fresh", on);
      if (on) a.setAttribute("aria-label", "Sessions, a new summary");
      else a.removeAttribute("aria-label");
    },
  };
  link("classes").hidden = !kept("hasClasses");
  return nav;
})();

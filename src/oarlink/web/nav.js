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
      beside();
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

  // Full screen (23 Dec 2026, David): a browser leaves it at every new page. So from Live in full
  // screen, Settings and Devices open over it in a frame, and a link there comes back to this page.
  const full = () => document.fullscreenElement || document.webkitFullscreenElement;
  const isPage = (url) => url.pathname === "/settings" || url.pathname === "/devices";
  const onLive = location.pathname === "/";
  let over = null, from = null;
  function cover(on) {  // what lies under the frame can't be reached by keyboard or screen reader
    for (const el of document.body.children) if (el !== over) el.inert = on;
  }
  function openOver(url) {
    const was = over;
    over = document.createElement("iframe");
    over.id = "over";
    over.title = url.pathname === "/settings" ? "Settings" : "Devices";
    over.src = url.href;
    if (was) was.replaceWith(over);
    else {
      from = document.activeElement;
      document.body.append(over);
      history.pushState({ over: true }, "");  // Back closes it
      cover(true);
    }
    over.addEventListener("load", () => { if (over) over.contentWindow.focus(); });
  }
  function closeOver() {
    if (!over) return;
    over.remove();
    over = null;
    cover(false);
    if (from && from.focus) from.focus({ preventScroll: true });
  }
  nav.go = (href) => {  // a link in the frame
    const url = new URL(href, location.href);
    if (!full()) { location.href = url.href; return; }
    if (isPage(url)) { openOver(url); return; }
    if (url.pathname !== "/") { location.href = url.href; return; }
    closeOver();
    history.replaceState(null, "");
    if (url.hash && url.hash !== location.hash) location.hash = url.hash;
    else if (!url.hash) link("live").click();
  };
  // An iPad says it is a Mac, but a Mac has no touch screen
  const ipad = /iPad|Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1;
  // In the frame, the page around it is the one in full screen
  const doc = window.parent !== window ? window.parent.document : document;
  // Out of full screen from every page (David, 27 Dec 2026: only Live could); Live has it under Options
  const bar = document.querySelector(".site"), leave = document.createElement("button");
  leave.type = "button";
  leave.id = "leaveFull";
  leave.textContent = "Exit full screen";
  leave.hidden = true;
  if (bar) bar.after(leave);
  leave.addEventListener("click", () => {
    try { localStorage.setItem("fullScreen", "off"); } catch (e) { /* not kept: fine */ }
    const left = (doc.exitFullscreen || doc.webkitExitFullscreen).call(doc);
    if (left) left.catch(() => {});  // left already
    const at = document.querySelector(".site a[aria-current]");
    if (at) at.focus({ preventScroll: true });  // the button goes: don't lose the keyboard's place
  });
  function beside() {
    const on = !!(doc.fullscreenElement || doc.webkitFullscreenElement);
    document.documentElement.classList.toggle("ipad-full", ipad && on);  // room for its close button (nav.css)
    leave.hidden = !on || onLive && link("live").hasAttribute("aria-current");
  }
  const changes = ["fullscreenchange", "webkitfullscreenchange"];
  for (const type of changes) doc.addEventListener(type, beside);
  if (doc !== document) window.addEventListener("pagehide", () => { for (const type of changes) doc.removeEventListener(type, beside); });
  beside();
  const above = window.parent !== window ? window.parent.oarlinkNav : null;
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.button || e.ctrlKey || e.metaKey || e.shiftKey || a.target) return;
    const url = new URL(a.href, location.href);
    if (url.origin !== location.origin) return;
    if (above) {
      if (url.pathname === location.pathname && url.hash) return;  // a section of this page
      e.preventDefault();
      above.go(url.href);
    } else if (onLive && full() && isPage(url)) {
      e.preventDefault();
      openOver(url);
    }
  });
  if (onLive) window.addEventListener("popstate", (e) => { if (!(e.state && e.state.over)) closeOver(); });
  return nav;
})();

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
  // In the frame, the page around it is the one in full screen, and it knows how it was opened: a frame
  // opened in full screen would take itself for an app
  const above = window.parent !== window ? window.parent.oarlinkNav : null;
  const doc = above ? window.parent.document : document;
  const enabled = document.fullscreenEnabled || document.webkitFullscreenEnabled;
  const standalone = window.matchMedia("(display-mode: standalone), (display-mode: fullscreen)").matches;
  // An iPad's own bar stays in an app ("standalone" in navigator), and a computer's window is no screen
  const androidApp = standalone && !("standalone" in navigator) && window.matchMedia("(pointer: coarse)").matches;
  const barsLeft = () => androidApp && !full() && window.innerHeight < screen.height - 8;
  nav.screen = above ? above.screen : {
    on: () => !!full(),
    offered: () => !!enabled && (!standalone || !!full() || barsLeft()),  // an app without bars needs none
    wanted() {  // chosen on this device before, or an app that kept its bars
      try { return standalone ? barsLeft() : localStorage.getItem("fullScreen") === "on"; } catch (e) { return false; }
    },
    async toggle() {
      try {
        if (full()) await (document.exitFullscreen || document.webkitExitFullscreen).call(document);
        else {
          const el = document.documentElement;
          await (el.requestFullscreen ? el.requestFullscreen({ navigationUI: "hide" }) : el.webkitRequestFullscreen());
        }
      } catch (e) { /* refused (not from a tap, or not allowed here): nothing changes */ }
    },
    choose() {  // by a button: remembered on this device
      try { localStorage.setItem("fullScreen", full() ? "off" : "on"); } catch (e) { /* not kept: fine */ }
      nav.screen.toggle();
    },
  };
  // Into and out of full screen on every page (David, 27 Dec 2026: only Live had it); Live has buttons of its own
  const bar = document.querySelector(".site"), fullBtn = document.createElement("button");
  fullBtn.type = "button";
  fullBtn.id = "siteFull";
  fullBtn.hidden = true;
  if (bar) bar.after(fullBtn);
  fullBtn.addEventListener("click", () => nav.screen.choose());
  function beside() {
    const on = nav.screen.on();
    document.documentElement.classList.toggle("ipad-full", ipad && on);  // room for its close button (nav.css)
    const text = on ? "Exit full screen" : "Full screen";
    fullBtn.classList.toggle("full-icon", !on);
    if (fullBtn.dataset.text !== text) fullBtn.textContent = fullBtn.dataset.text = text;
    fullBtn.hidden = !nav.screen.offered() || onLive && link("live").hasAttribute("aria-current");
  }
  const changes = ["fullscreenchange", "webkitfullscreenchange"];
  for (const type of changes) doc.addEventListener(type, beside);
  window.addEventListener("resize", beside);
  if (doc !== document) window.addEventListener("pagehide", () => { for (const type of changes) doc.removeEventListener(type, beside); });
  beside();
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

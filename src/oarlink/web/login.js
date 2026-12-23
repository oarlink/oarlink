// SPDX-License-Identifier: GPL-3.0-only
// The login page: the PIN, then on to the page that was asked for (?next=, on this server only).
"use strict";

const $ = (id) => document.getElementById(id);

function next() {
  let to = new URLSearchParams(location.search).get("next") || "/";
  if (!/^\/(?![/\\])/.test(to)) to = "/";
  let url;
  try { url = new URL(to, location.origin); } catch (e) { url = new URL("/", location.origin); }
  if (url.origin !== location.origin || url.pathname === "/login") url = new URL("/", location.origin);
  if (!url.hash) url.hash = location.hash;  // the browser keeps it over the server's redirect to here
  return url.href;
}

let waiting = null;  // locked after too many wrong PINs: counts down to the next try
function error(text) {
  $("login-error").textContent = text || "";
  $("login-error").hidden = !text;
  $("login-note").hidden = Boolean(text);
  $("pin").setAttribute("aria-invalid", text ? "true" : "false");
}
function lock(seconds) {
  clearInterval(waiting);
  const until = Date.now() + seconds * 1000;
  error("Too many wrong PINs. You can try again in a minute.");  // read out once, not every second
  $("login-button").disabled = true;
  waiting = setInterval(() => {
    if (Date.now() < until) return;
    clearInterval(waiting);
    waiting = null;
    $("login-button").disabled = false;
    error("");
    $("pin").focus();
  }, 500);
}

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (waiting) return;
  const pin = $("pin").value.trim();
  if (!/^\d{4,12}$/.test(pin)) {
    error(pin ? "A PIN has digits only, at least four." : "Enter your PIN.");
    $("pin").focus();
    return;
  }
  $("login-button").disabled = true;
  let done = false;
  try {
    const r = await fetch("/api/login", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pin }),
    });
    const a = await r.json().catch(() => ({}));
    if (r.ok) { done = true; location.replace(next()); return; }
    if (a.no_pin) { location.replace("/setup"); return; }
    $("pin").value = "";
    if (a.wait_s) { lock(a.wait_s); return; }
    if (r.status === 401) {
      error(`That PIN is not right. ${a.tries_left} more ${a.tries_left === 1 ? "try" : "tries"} before a one-minute pause.`);
    } else error(a.error || `Oarlink answered ${r.status}. Try again.`);
    $("pin").focus();
  } catch (e) {
    error("Can't reach Oarlink. Check that the Pi is on and this device is on the same network, then try again.");
  } finally {
    if (!waiting && !done) $("login-button").disabled = false;
  }
});

$("pin").addEventListener("input", () => { if (!waiting && !$("login-error").hidden) error(""); });
$("pin-show").addEventListener("click", () => {
  const show = $("pin").type === "password";
  $("pin").type = show ? "text" : "password";
  $("pin-show").textContent = show ? "Hide" : "Show";
  $("pin-show").setAttribute("aria-pressed", String(show));
});

// Logged in already: on at once. That is the way back from Strava (its redirect carries no cookie,
// but this page's own request does), and a bookmark of this page.
(async () => {
  try {
    const a = await (await fetch("/api/login", { cache: "no-store" })).json();
    if (a.logged_in) location.replace(next());
    else if (!a.pin_set) location.replace("/setup");
  } catch (e) { /* the form says so when it is used */ }
})();
$("pin").focus();

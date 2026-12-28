// SPDX-License-Identifier: GPL-3.0-only
// Oarlink's first-time setup: one question per screen, then the settings are saved (Oarlink restarts when it must)
// and the uploads can be linked. Everything from the server goes in with textContent or esc().
"use strict";

const $ = (id) => document.getElementById(id);
const say = (text, bad = false) => { $("message").textContent = text || ""; $("message").className = bad ? "warn" : ""; };

async function api(path, body) {
  /** @type {RequestInit} */
  const options = body === undefined ? { cache: "no-store" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  if (AbortSignal.timeout) options.signal = AbortSignal.timeout(30000);  // without an answer the button stayed off, unsaid
  let response;
  try { response = await fetch(path, options); }
  catch (e) { throw new Error("Oarlink does not answer. Check that the Pi is on, then try again."); }
  const data = await response.json().catch(() => ({}));
  if (response.status === 401) { toLogin(); return new Promise(() => {}); }  // this page goes
  if (!response.ok) { const e = new Error(data.error || response.statusText); e.status = response.status; throw e; }
  return data;
}

const ORDER = ["s-pin", "s-rower", "s-apps", "s-body", "s-coach", "s-links", "s-done"];
let steps = ORDER.slice(), at = 0, info = null;

function drawSteps() {
  $("steps").replaceChildren(...steps.map((id, i) => {
    const li = document.createElement("li");
    li.textContent = $(id).dataset.title;
    if (i === at) li.setAttribute("aria-current", "step");
    if (i < at) li.className = "done";
    return li;
  }));
}

function go(i) {
  at = Math.max(0, Math.min(steps.length - 1, i));
  for (const id of ORDER) $(id).hidden = id !== steps[at];
  $("restart-note").hidden = steps[at] !== "s-coach";
  $("back").hidden = at === 0 || steps[at] === "s-links" || steps[at] === "s-done";
  const id = steps[at];
  $("next").textContent = id === "s-pin" ? "Choose this PIN"
    : id === "s-coach" ? "Save these settings" : id === "s-links" ? "Next" : id === "s-done" ? "Start rowing" : "Next";
  say("");
  drawSteps();
  const first = $(id).querySelector("input");
  if (first && id === "s-pin") first.focus();
  window.scrollTo(0, 0);
}

function fill(s) {
  const pick = (name, value) => { const el = document.querySelector(`input[name=${name}][value=${value}]`); if (el) el.checked = true; };
  const brand = [...$("w-brand").options].some((o) => o.value === s.source.kind);
  if (brand) $("w-brand").value = s.source.kind;
  pick("rower", brand ? "brand" : s.source.kind);
  if (s.source.kind === "kettler") $("w-address").value = s.source.rower_address;
  $("w-ftms").checked = s.outputs.ftms;
  $("w-pm5").checked = s.outputs.pm5;
  $("w-ant").checked = s.outputs.ant;
  $("w-copy").checked = s.outputs.smartrow_copy;
  $("w-bike").checked = s.outputs.cps || s.outputs.csc || s.outputs.ftms_bike;
  const hr = s.heart_rate;
  pick("strap", hr.ant_strap && hr.ble_strap ? "both" : hr.ble_strap ? "ble" : hr.ant_strap ? "ant" : "none");
  $("w-temp").checked = s.temperature.ant;
  $("w-coach").checked = s.coach.enabled;
  $("w-ftp").value = s.coach.ftp_w || "";
  $("w-weight").value = String(s.coach.weight_kg || "").replace(".", decimal);
  $("w-maxhr").value = s.coach.max_hr || "";
  rowerRows();
  coachRows();
}

const BRAND_NOTES = {  // what else a brand needs before it works
  ble_rower: "Oarlink finds a Domyos, Echelon, Merach, ProForm, Skandika Venn, SportPlus or Sportstech by itself. Is yours another one? Choose it above.",
  fdf: "For a monitor with a USB cable. Does yours have Bluetooth? Then choose Any other Bluetooth rower.",
  kettler: "Pair it with the Pi first (bluetoothctl: pair, trust), which also shows its address.",
  nordictrack: "Needs the QZ Companion app on its tablet, or the tablet's IP address, under Oarlink and the Pi, Advanced in Settings.",
};

function rowerKind() {
  const rower = (document.querySelector("input[name=rower]:checked") || {}).value || "auto";
  return rower === "brand" ? $("w-brand").value : rower;
}

function rowerRows() {
  const kind = rowerKind();
  const brand = Boolean(document.querySelector("input[name=rower][value=brand]:checked"));
  $("w-brand-more").hidden = !brand;
  $("w-brand-note").textContent = (brand && BRAND_NOTES[kind]) || "";
  $("w-brand-note").hidden = !$("w-brand-note").textContent;
  $("w-address-row").hidden = kind !== "kettler";
  $("w-copy-row").hidden = kind !== "auto" && kind !== "smartrow";  // the copy only means something with a SmartRow
}
for (const el of document.querySelectorAll("input[name=rower], #w-brand")) el.addEventListener("change", rowerRows);

// The coach's numbers (26 Dec 2026, David's first visit): all may stay empty, and a wrong one is said at
// its own field. Text fields, as a number field gives the page nothing at all for "82,5" or "180 bpm".
const decimal = window.oarlinkLang.decimal;
const NUMBERS = ["w-weight", "w-maxhr", "w-ftp"];
const typed = (id) => $(id).value.trim().replace(",", ".");
function coachRows() { $("coach-numbers").hidden = !$("w-coach").checked; }
$("w-coach").addEventListener("change", coachRows);

function errorAt(input, text) {
  const holder = input.closest("label");
  let el = holder.querySelector(".field-error");
  if (!el) {
    el = document.createElement("small");
    el.className = "field-error";
    el.setAttribute("role", "alert");
    holder.append(el);
  }
  el.textContent = text;
  el.hidden = !text;
  input.setAttribute("aria-invalid", text ? "true" : "false");
}

function checkNumber(id) {  // true: empty or fine
  const input = $(id), text = typed(id), v = Number(text);
  const { min, max } = input.dataset;
  const unit = input.nextElementSibling.textContent;
  const fine = $("coach-numbers").hidden || text === "" || (v >= Number(min) && v <= Number(max));
  errorAt(input, fine ? "" : `From ${min} to ${max} ${unit}, or leave it empty.`);
  return fine;
}
for (const id of NUMBERS) {
  $(id).addEventListener("change", () => checkNumber(id));
  $(id).addEventListener("input", () => { if ($(id).getAttribute("aria-invalid") === "true") checkNumber(id); });
}

function changes() {
  const kind = rowerKind();
  const strap = (document.querySelector("input[name=strap]:checked") || {}).value || "both";
  const bike = $("w-bike").checked;
  const coach = { enabled: $("w-coach").checked };
  if (coach.enabled) {  // off: its numbers stay as they are
    coach.weight_kg = Math.round(Number(typed("w-weight")) * 10) / 10;
    coach.max_hr = Math.round(Number(typed("w-maxhr")));
    coach.ftp_w = Math.round(Number(typed("w-ftp")));
  }
  return {
    source: kind === "kettler" ? { kind, rower_address: $("w-address").value.trim() } : { kind },
    outputs: {
      ftms: $("w-ftms").checked, pm5: $("w-pm5").checked, ant: $("w-ant").checked,
      smartrow_copy: $("w-copy").checked && !$("w-copy-row").hidden, cps: bike, csc: bike, ftms_bike: bike,
    },
    heart_rate: { ant_strap: strap === "both" || strap === "ant", ble_strap: strap === "both" || strap === "ble" },
    temperature: { ant: $("w-temp").checked },
    coach,
    sessions: { save: true },
  };
}

async function restart() {  // the server says so when somebody rows (setup opened again later)
  try { await api("/api/restart", {}); }
  catch (e) {
    if (e.status !== 409) throw e;
    if (!confirm(`${e.message} Go on?`)) throw new Error("Not restarted. Tap Save these settings again when you are done rowing.");
    await api("/api/restart", { during_session: true });
  }
}

async function backUp() {  // Oarlink restarts after saving: wait until it answers again
  say("Saved. Oarlink restarts now, about 15 seconds. This page goes on by itself.");
  await new Promise((r) => setTimeout(r, 2000));
  for (let i = 0; i < 60; i++) {
    try { info = await api("/api/settings"); say(""); return true; } catch (e) { /* not yet */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  say("Oarlink does not answer. Check that the Pi is on, then reload this page.", true);
  return false;
}

function drawLinks() {
  const l = (info && info.links) || {};
  const state = (id, link, name) => { $(id).textContent = link && link.linked ? `linked${name ? ` as ${name}` : ""}` : ""; };
  state("st-intervals", l.intervals, l.intervals && l.intervals.name);
  state("st-strava", l.strava, l.strava && l.strava.name);
  state("st-claude", l.claude);
  $("cb-domain").textContent = location.hostname;
}

async function link(button, path, body, done) {
  button.disabled = true;
  say("Checking…");
  try {
    const r = await api(path, body);
    if (done) done(r);
    info = await api("/api/settings");
    drawLinks();
    say(r.name ? `Linked as ${r.name}.` : "Linked.");
  } catch (e) {
    say(e.message, true);
  } finally {
    button.disabled = false;
  }
}

$("b-intervals").addEventListener("click", () =>
  link($("b-intervals"), "/api/link/intervals", { api_key: $("k-intervals").value }, () => { $("k-intervals").value = ""; }));
$("b-claude").addEventListener("click", () =>
  link($("b-claude"), "/api/link/claude", { api_key: $("k-claude").value }, () => { $("k-claude").value = ""; }));
$("b-strava").addEventListener("click", async () => {
  try {
    const r = await api("/api/link/strava", { client_id: $("k-strava-id").value, client_secret: $("k-strava-secret").value });
    location.href = r.url;  // to Strava; it sends the browser back to the Settings page
  } catch (e) { say(e.message, true); }
});

// The last step (UX review U1, 21 Dec 2026): does Oarlink find what was chosen? /api/devices,
// every two seconds while this step shows.
let checking = null;

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
function checkRow(level, title, detail) {
  const mark = level === "ok" ? "\u2713" : level === "warn" ? "\u2026" : "\u2013";
  return `<li class="check-${esc(level)}"><span class="mark">${mark}</span><span><b>${esc(title)}</b><small>${esc(detail)}</small></span></li>`;
}

async function drawChecks() {
  try {
    const v = await api("/api/devices");
    const rows = v.devices.map((d) => checkRow(d.level, `${d.role}: ${d.name}`, [d.state, ...d.facts].join(" \u00b7 ")));
    const offered = v.apps.filter((a) => a.what && a.name !== "ANT+ rower");
    if (offered.length) {
      const connected = offered.filter((a) => a.level === "ok");
      rows.push(checkRow(connected.length ? "ok" : "warn", "Apps can see Oarlink",
        `${offered.map((a) => `"${a.name}"`).join(", ")} offered` + (connected.length ? " \u00b7 an app is connected" : " \u00b7 open your app to connect")));
    }
    for (const a of v.apps.filter((a) => a.name === "ANT+ rower")) rows.push(checkRow(a.level, "ANT+ for watches", a.state));
    if (v.radios.missing.length) rows.push(checkRow("warn", "No place on the dongles", v.radios.missing.join(", ")));
    putRows($("checks"), rows);
  } catch (e) { /* Oarlink restarting: the next round shows it */ }
}

function watchChecks() {
  drawChecks();
  if (!checking) checking = setInterval(() => { if (steps[at] === "s-done") drawChecks(); }, 2000);
}

async function next() {
  const id = steps[at];
  const button = $("next");
  button.disabled = true;
  try {
    if (id === "s-pin") {
      const pin = $("pin1").value;
      if (!/^\d{6,12}$/.test(pin)) return say("A PIN is 6 to 12 digits.", true);
      if (pin !== $("pin2").value) return say("The two PINs differ.", true);
      await api("/api/setup/pin", { pin });
      $("pin1").value = $("pin2").value = "";
      info = await api("/api/settings");
      fill(info.settings);
      steps = ORDER.filter((s) => s !== "s-pin");  // logged in now: no way back to the PIN
      return go(0);
    } else if (id === "s-rower") {
      if (rowerKind() === "kettler" && !$("w-address").value.trim()) { $("w-address").focus(); return say("Fill in the Kettler's Bluetooth address.", true); }
    } else if (id === "s-coach") {
      const wrong = NUMBERS.filter((n) => !checkNumber(n));
      if (wrong.length) { $(wrong[0]).focus(); return say("Not saved yet: one of the numbers can't be right.", true); }
      say("Saving…");
      const saved = await api("/api/settings", changes());
      if (saved.needs_restart.length) {
        await restart();
        if (!(await backUp())) return;
      }
      drawLinks();
    } else if (id === "s-done") {
      location.href = "/";
      return;
    }
    go(at + 1);
    if (steps[at] === "s-done") watchChecks();
  } catch (e) {
    say(e.message, true);
  } finally {
    button.disabled = false;
  }
}

$("next").addEventListener("click", next);
$("back").addEventListener("click", () => go(at - 1));
for (const id of ["pin1", "pin2"]) $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") next(); });

(async () => {
  try {
    const login = await api("/api/login");
    if (login.pin_set && !login.logged_in) { toLogin(); return; }
    if (login.logged_in) info = await api("/api/settings");
  } catch (e) {
    say("Oarlink does not answer. Check that the Pi is on, then reload this page.", true);
    return;
  }
  if (info) {
    steps = ORDER.filter((id) => id !== "s-pin");
    fill(info.settings);
  }
  drawLinks();
  go(0);
})();

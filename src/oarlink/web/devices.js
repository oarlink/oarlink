// SPDX-License-Identifier: GPL-3.0-only
// The Devices page: /api/devices (devices_view.py) every two seconds.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function tile(d) {
  const facts = d.facts.length ? `<div class="facts">${d.facts.map(esc).join(" · ")}</div>` : "";
  const fix = d.fix ? `<a class="btn" href="${esc(d.fix.href)}">${esc(d.fix.label)}</a>` : "";
  return `<div class="tile ${esc(d.level)}"><div class="role">${esc(d.role)}</div>` +
    `<div class="name">${esc(d.name)}</div><div class="state">${esc(d.state)}</div>${facts}${fix}</div>`;
}

function app(a) {
  const what = a.what ? `<div class="what">${esc(a.what)}</div>` : "";
  return `<div class="app"><div><div>${esc(a.name)}</div>${what}</div><span class="tag ${esc(a.level)}">${esc(a.state)}</span></div>`;
}

function meter(used, limit) {
  let out = "";
  for (let i = 0; i < Math.max(used, limit); i++) out += `<b class="${i < used ? (i < limit ? "u" : "x") : ""}"></b>`;
  return `<div class="meter" aria-hidden="true">${out}</div>`;
}

function radios(r) {
  const rows = r.rows.filter((x) => x.apps);
  if (!rows.length) return `<p class="muted">No radio offers devices to apps.</p>`;
  let html = `<div class="row"><b>All dongles</b><span>${r.apps_used} of ${r.apps_limit} used</span></div>` + meter(r.apps_used, r.apps_limit);
  for (const x of rows) html += `<div class="row"><span>${esc(x.label)}</span><span>${x.apps.used} of ${x.apps.limit}</span></div>` + meter(x.apps.used, x.apps.limit);
  html += r.missing.length
    ? `<p class="muted" style="color:var(--warn)">No place for ${esc(r.missing.join(", "))}: turn off something you don't use in Settings, or plug in another dongle.</p>`
    : `<p class="muted">Oarlink puts each device on a dongle with room.</p>`;
  return html;
}

function ago(t) {
  if (!t) return "";
  const days = Math.floor((Date.now() / 1000 - t) / 86400);
  return days < 1 ? "used today" : days === 1 ? "used yesterday" : `used ${days} days ago`;
}

function known(list) {
  if (!list.length) return `<p class="muted">Nothing yet: devices show here once Oarlink has used them.</p>`;
  return list.map((d) => {
    const how = d.by === "name" ? "known by its name (its address changes)" : `known by its address ${esc(d.address)}`;
    const only = d.only_this ? " · <b>only this one</b> (Settings)" : "";
    const data = `data-role="${esc(d.role)}" data-key="${esc(d.key)}" data-name="${esc(d.name)}"`;
    const pin = d.by === "address"
      ? `<button class="btn" data-act="only" data-on="${d.only_this ? "" : "1"}" ${data}>${d.only_this ? "Any one" : "Only this one"}</button>`
      : "";
    const button = `${pin}<button class="btn" data-act="forget" data-held="${d.only_this ? "1" : ""}" ${data}>Forget</button>`;
    return `<div class="known"><div class="grow"><div>${esc(d.role_label)}: <b>${esc(d.name)}</b></div>` +
      `<div class="muted">${how} · ${esc(ago(d.last))}${only}</div></div>${button}</div>`;
  }).join("");
}

// For a screen reader: a device that connects or drops out, once, not the whole page at every look
let levels = null;
function announce(devices) {
  const news = levels ? devices.filter((d) => levels.get(d.role) !== d.level) : [];
  if (news.length) put($("said"), news.map((d) => `${d.role}: ${d.name}, ${d.state}`).join(". "));
  levels = new Map(devices.map((d) => [d.role, d.level]));
}

let lastKnown = "";
let rowing = false;
let restartingSince = 0;  // the message stays until Oarlink has been away

$("known").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-key]");
  if (!b) return;
  const forget = b.dataset.act === "forget";
  // A device the settings hold on to: letting go of it, or holding on, restarts Oarlink. Say so first.
  const name = b.dataset.name;
  const restart = "Oarlink restarts for this (about 10 s)." +
    (rowing ? " A session is being rowed: it is saved as it is, and rowing on starts a new one." : "");
  const question = forget
    ? `Forget ${name}? Oarlink then takes it again only like a new device.${b.dataset.held ? ` ${restart}` : ""}`
    : b.dataset.on ? `Use only ${name}? ${restart}` : `Use any device again, not only ${name}? ${restart}`;
  if (!confirm(question)) return;
  b.disabled = true;
  const send = async (during) => {
    const r = await fetch(forget ? "/api/devices/forget" : "/api/devices/only", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: b.dataset.role, key: b.dataset.key, on: b.dataset.on === "1", during_session: during }),
    });
    return [r, await r.json().catch(() => ({}))];
  };
  try {
    let [r, data] = await send(rowing);
    if (r.status === 401) return toLogin();
    if (r.status === 409 && data.session_running) {  // it began after this page last looked
      if (!confirm(`${data.error} Go on?`)) { b.disabled = false; return; }
      [r, data] = await send(true);
    }
    if (!r.ok) throw new Error(data.error || r.statusText);
    lastKnown = "";
    restartingSince = data.restarting ? Date.now() : 0;
    refresh();
  } catch (err) {
    b.disabled = false;
    alert(err.message);
  }
});

async function refresh() {
  try {
    const r = await fetch("/api/devices", { cache: "no-store" });
    if (r.status === 401) return toLogin();
    if (!r.ok) throw new Error(String(r.status));
    const v = await r.json();
    putRows($("tiles"), v.devices.map(tile));
    announce(v.devices);
    putHtml($("apps"), v.apps.length ? v.apps.map(app).join("") : `<p class="muted">Nothing is offered to apps (Settings, Apps and watches).</p>`);
    putHtml($("radios"), radios(v.radios));
    const k = JSON.stringify(v.known);  // redrawn only when it changes: keeps a press
    if (k !== lastKnown) { lastKnown = k; putHtml($("known"), known(v.known || [])); }
    rowing = v.session_running;
    if (Date.now() - restartingSince > 5000) restartingSince = 0;  // it answers: back, or not gone at all
    const problems = restartingSince ? "Oarlink restarts…" : v.problems.join(" ");
    hide($("problems"), !problems);
    put($("problems"), problems);
  } catch (e) {
    hide($("problems"), false);
    put($("problems"), restartingSince ? "Oarlink restarts…" : "Oarlink does not answer; it may be restarting.");
  }
}

refresh();
setInterval(refresh, 2000);

// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page (coach.js says where it comes from): the buttons and notices around a session, the phone on the handle, and the menu.
// The files share one scope and are loaded in the order of coach.html.
"use strict";

// ------------------------------------------------------------------ drills, discard, done (Oarlink)
// SmartRowBridge had these on its screen's buttons; here they are on the page, behind the PIN of the
// login page.

function sessionButtons(st) {
  const s = st && st.session;
  hide($("drillBtn"), !s);
  hide($("discardBtn"), !(s && s.session));
  hide($("doneBtn"), !(s && s.session));
  if (s) {
    $("drillBtn").setAttribute("aria-checked", String(!!s.drill));
  }
  hide($("drillHelp"), !s);
  hide($("drillTag"), !(s && s.drill));  // in sight while it is on: the coach says nothing then
}

// Problems that stay until they are solved (a full SD card, a damaged settings file): a bar
// under the header, not a note that fades.
// Alerts (UX review U4, 21 Dec 2026): what needs attention sits behind one button in the header, with
// a count, instead of bars that push the numbers down. Only what stops the session being kept (it is
// not being saved) also shows as a red bar by itself. Low batteries: before and after rowing every low
// one; while rowing only the nearly empty ones. Sensors not heard for days are left out.
const BLOCKING = /not being saved/i;
let alertsKey = "";

function showAlerts(problems, batteries, rowing) {
  problems = problems || [];
  const blocking = problems.filter((t) => BLOCKING.test(t));
  const bar = $("problems"), barText = blocking.join(" ");
  put(bar, barText);
  hide(bar, !barText);
  const items = problems.map((t) => ({ text: t, bad: BLOCKING.test(t) }));
  for (const b of (batteries || []).filter((b) => !b.stale && (b.level === "critical" || (b.level === "low" && !rowing)))) {
    items.push({
      text: `${b.name} battery${b.percent != null ? ` ${b.percent}%` : ""}: ` +
        (b.level === "critical" ? "nearly empty, replace or charge it." : "low, replace or charge it soon."),
      bad: false,
    });
  }
  const key = JSON.stringify(items);
  if (key === alertsKey) return;
  alertsKey = key;
  const btn = $("alertsBtn");
  btn.hidden = !items.length;
  btn.classList.toggle("bad", items.some((a) => a.bad));
  $("alertsN").innerHTML = `<span>${items.length}</span>`;
  const list = $("alerts");
  list.replaceChildren(...items.map((a) => {
    const row = document.createElement("div");
    row.className = a.bad ? "a bad" : "a";
    const mark = document.createElement("i");
    const text = document.createElement("span");
    text.textContent = a.text;
    row.append(mark, text);
    return row;
  }));
  const more = document.createElement("p");
  more.className = "hint";
  more.innerHTML = '<a href="/devices">Devices</a> shows what Oarlink is connected to, <a href="/settings#details">Settings</a> how the Pi is doing.';
  list.append(more);
  if (!items.length) closeAlerts();
}

function closeAlerts() {
  $("alerts").hidden = true;
  $("alertsBtn").setAttribute("aria-expanded", "false");
}

$("alertsBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  const open = $("alerts").hidden;
  $("alerts").hidden = !open;
  $("alertsBtn").setAttribute("aria-expanded", String(open));
});
document.addEventListener("click", (e) => { if (!e.target.closest("#alerts")) closeAlerts(); });

let noteTimer = null;
function note(text, warn = false) {  // amber only for what went wrong
  const el = $("note");
  el.textContent = text;
  el.className = warn ? "warn" : "";
  el.hidden = !text;
  clearTimeout(noteTimer);
  if (text) noteTimer = setTimeout(() => { el.hidden = true; }, 5000);  // a passing word, gone in 5 s
}

async function sessionAction(action, on = true) {
  try {
    const r = await fetch("/api/session", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, on }),
    });
    const answer = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (!r.ok) return note(answer.error || `Failed (${r.status})`, true);
    if (action === "drill") note("");  // the switch and the word in the header tell
    else if (action === "discard") note(answer.session ? "Session discarded (in the discarded folder)" +
      (answer.uploaded && answer.uploaded.length ? `; already uploaded to ${answer.uploaded.join(" and ")}: delete it there` : "")
      : "No session to discard");
    else if (answer.session && answer.saved === false) note(`Not saved: ${answer.error || "the Pi could not write it"}. Oarlink keeps trying`, true);
    else note(answer.session ? "Session saved" : "Too short to keep");
    await loadSessions();
    // Done: your row's summary at once, not an empty screen (22 Dec 2026)
    if (action === "finish" && answer.session && answer.saved !== false && !reviewing) {
      await openSessionView(answer.session);
      if (reviewing) afterDone = answer.session;
    }
  } catch (e) { note("Can't reach the Pi", true); }
}

$("drillBtn").addEventListener("click", () => sessionAction("drill", !(state && state.session && state.session.drill)));
$("discardBtn").addEventListener("click", () => {
  if (confirm("Discard this session? It is not uploaded; its files go to the discarded folder on the Pi.")) {
    sessionAction("discard");
  }
});
// Done asks for a second tap: one that missed Full screen ended a row (25 Dec 2026), and an upload
// can't be taken back.
let doneTimer = null;
function askDone(on) {
  clearTimeout(doneTimer);
  doneTimer = on ? setTimeout(() => askDone(false), 5000) : null;
  put($("doneBtn"), on ? "Finish?" : "Done");
  $("doneBtn").classList.toggle("ask", on);
}
$("doneBtn").addEventListener("click", () => {
  if (!doneTimer) return askDone(true);
  askDone(false);
  sessionAction("finish");
});

// ------------------------------------------------------------------ the phone on the handle
// The dialog shows the handle page's address as a QR code and whether the phone sends.
(function handlePhone() {
  const btn = $("handleBtn"), dlg = $("handleDlg");
  if (!btn || !dlg || !dlg.showModal) return;
  let timer = null;
  async function refresh() {
    try {
      const h = await (await fetch("/api/handle", { cache: "no-store" })).json();
      hide(btn, !h.enabled);
      if (!dlg.open) return;
      if (h.qr) $("handleQr").src = h.qr;
      $("handleQr").hidden = !h.qr;
      $("handleUrl").textContent = h.url || "No secure address yet: see Oarlink's log.";
      $("handleState").textContent = h.connected
        ? `Sending: ${h.rate} samples a second${h.strokes ? `, ${h.strokes} strokes timed` : ""}.`
        : h.stopped ? "It stopped sending: look at the phone." : "Not sending.";
    } catch (e) { /* the next try */ }
  }
  btn.addEventListener("click", () => {
    dlg.showModal(); refresh();
    timer = setInterval(refresh, 1000);
  });
  $("handleClose").addEventListener("click", () => dlg.close());
  dlg.addEventListener("close", () => { clearInterval(timer); timer = null; });
  $("menuBtn").addEventListener("click", refresh);  // turned on or off in Settings on another device
  refresh();
})();

// ------------------------------------------------------------------ the menu
// Options: how this screen works on this device, and Discard; a choice closes it, as does a tap
// outside it or Escape; a switch leaves it open, to see it change.
(function menu() {
  const btn = $("menuBtn"), nav = $("menu");
  const set = (open) => { nav.hidden = !open; btn.setAttribute("aria-expanded", String(open)); };
  btn.addEventListener("click", (e) => { e.stopPropagation(); set(nav.hidden); });
  nav.addEventListener("click", (e) => {
    const hit = e.target.closest("button") || e.target.closest("a");
    if (hit && !hit.classList.contains("sw")) set(false);
  });
  document.addEventListener("click", (e) => { if (!nav.hidden && !nav.contains(e.target)) set(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") set(false); });
})();

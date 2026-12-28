// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page: choosing a saved session (28 Dec 2026). One long drop-down was all there was:
// with a hundred rows nothing could be found in it. Now a list per month, which kinds to show, and at
// the end what was deleted, to put back or to remove for good.
"use strict";

let listKind = "all";
const LIST_KINDS = { all: () => true, intervals: (x) => x.intervals && !x.drill, drills: (x) => x.drill };
const kindsText = (x) => (x.drill ? " · drills" : x.intervals ? ` · ${x.intervals} interval${x.intervals > 1 ? "s" : ""}` : "") +
  (x.complete ? "" : " · in progress");
const monthOf = (epoch) => window.oarlinkLang.keep(new Date(epoch * 1000)
  .toLocaleDateString(window.oarlinkLang.locale, { month: "long", year: "numeric" }));

// The button with the session that is open, and the ones beside it
function drawPick() {
  const at = openSession ? sessionList.findIndex((x) => x.id === openSession.id) : -1;
  $("sessPick").textContent = at < 0 ? "All sessions" : fmtWhen(sessionList[at].started_at);
  $("sessNewer").disabled = at <= 0;
  $("sessOlder").disabled = at < 0 || at >= sessionList.length - 1;
}
function beside(step) {
  const at = sessionList.findIndex((x) => openSession && x.id === openSession.id);
  const to = sessionList[at + step];
  if (at >= 0 && to) openSessionView(to.id);
}
$("sessNewer").addEventListener("click", () => beside(-1));
$("sessOlder").addEventListener("click", () => beside(1));

function drawList() {
  const months = [];
  for (const x of sessionList.filter(LIST_KINDS[listKind])) {
    const name = monthOf(x.started_at);
    if (!months.length || months[months.length - 1].name !== name) months.push({ name, rows: [] });
    months[months.length - 1].rows.push(x);
  }
  const shown = openSession && months.findIndex((m) => m.rows.some((x) => x.id === openSession.id));
  $("listMonths").innerHTML = months.map((m, n) => {
    const km = fmtKm(m.rows.reduce((sum, x) => sum + x.distance_m, 0));
    return `<details${n === 0 || n === shown ? " open" : ""}><summary><b>${esc(m.name)}</b>` +
      `<span class="sub">${m.rows.length} session${m.rows.length > 1 ? "s" : ""} · ${km}</span></summary><ul>` +
      m.rows.map((x) => `<li><button type="button" data-id="${esc(x.id)}"${openSession && x.id === openSession.id ? ' aria-current="true"' : ""}>` +
        `<b>${fmtWhen(x.started_at)}</b><span class="sub">${fmtTime(x.rowing_s)} · ${fmtKm(x.distance_m)}${kindsText(x)}</span></button></li>`).join("") +
      "</ul></details>";
  }).join("") || '<p class="hint">No such sessions.</p>';
  for (const b of $("listKinds").querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.kind === listKind));
}

let deletedList = [];
async function drawDeleted() {
  try {
    const r = await fetch("/api/sessions/deleted", { cache: "no-store" });
    if (r.status === 401) return toLogin();
    if (r.ok) deletedList = await r.json();
  } catch (e) { return; }
  $("listDeleted").hidden = !deletedList.length;
  $("deletedN").textContent = String(deletedList.length);
  $("deletedRows").innerHTML = deletedList.map((x) =>
    `<li><div><b>${fmtWhen(x.started_at)}</b><span class="sub">${fmtTime(x.rowing_s)} · ${fmtKm(x.distance_m)}</span>` +
    `<span class="sub">${x.days_left > 1 ? `gone in ${x.days_left} days` : "gone within a day"}</span></div>` +
    `<div class="two"><button type="button" data-back="${esc(x.id)}">Put back</button>` +
    `<button type="button" class="danger" data-erase="${esc(x.id)}">Delete for good</button></div></li>`).join("");
}
async function withDeleted(button, path, id, done) {
  button.disabled = true;
  try {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session: id }) });
    const answer = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (!r.ok) throw new Error(answer.error || `Failed (${r.status})`);
    progressData = null;
    await loadSessions();
    drawList();
    await drawDeleted();
    $("listSaid").textContent = done;
    ($("deletedRows").querySelector("button") || $("listClose")).focus();
  } catch (e) {
    $("listSaid").textContent = e.message === "Failed to fetch" ? "Can't reach the Pi" : e.message;
    button.disabled = false;
  }
}
$("deletedRows").addEventListener("click", (e) => {
  const back = e.target.closest("[data-back]"), erase = e.target.closest("[data-erase]");
  if (back) withDeleted(back, "/api/session/put-back", back.dataset.back, "The session is back.");
  else if (erase && confirm("Delete this session for good? Nobody can bring it back.")) {
    withDeleted(erase, "/api/session/erase", erase.dataset.erase, "Deleted for good.");
  }
});

function openList() {
  $("listSaid").textContent = "";
  drawList();
  drawDeleted();
  if (!$("sessDlg").open) $("sessDlg").showModal();
  const here = $("listMonths").querySelector("[aria-current]");
  if (here) { here.focus(); here.scrollIntoView({ block: "center" }); }
}
$("sessPick").addEventListener("click", openList);
$("msgList").addEventListener("click", () => { openList(); $("listDeleted").open = true; });
async function offerDeleted() {  // the only session there was is deleted: still a way to put it back
  await drawDeleted();
  $("msgList").hidden = !(deletedList.length && !sessionList.length && reviewing);
}
$("sessDlg").addEventListener("close", () => { if (reviewing && !openSession && sessionList.length) openSessionView(); });
$("listClose").addEventListener("click", () => $("sessDlg").close());
$("sessDlg").addEventListener("click", (e) => { if (e.target === $("sessDlg")) $("sessDlg").close(); });  // beside it
$("listKinds").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b) { listKind = b.dataset.kind; drawList(); }
});
$("listMonths").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  $("sessDlg").close();
  openSessionView(b.dataset.id);
  $("session").scrollTop = 0;
});

// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page: who rows (people.py, 28 Dec 2026). With more than one person on this rower the
// live page asks it before a row, with a tile for each and one for a guest; the round button in the
// header shows who it is and changes it, also while rowing. With one person nothing of this shows.
"use strict";

const PERSON_COLOURS = ["#1565c0", "#a3341f", "#2e7d32", "#6a3fb5", "#8a5a00", "#00707a", "#a02668", "#4a5568"];
const personName = (p) => (p.guest ? tr("Guest") : p.name);
let peopleDrawn = "", whoRows = null;

function personFace(p, n) {
  const el = document.createElement("span");
  el.className = "face";
  el.style.background = p.guest ? "#5f5f5f" : PERSON_COLOURS[n % PERSON_COLOURS.length];
  el.textContent = p.guest ? "+" : [...p.name][0].toUpperCase();
  el.setAttribute("aria-hidden", "true");
  el.translate = false;
  return el;
}
function drawTiles(box, people) {
  box.replaceChildren(...people.list.map((p, n) => {
    const b = document.createElement("button"), name = document.createElement("b");
    b.type = "button";
    b.className = "person";
    if (p.id === people.current && !people.ask) b.setAttribute("aria-current", "true");
    name.textContent = personName(p);
    name.translate = false;
    b.append(personFace(p, n), name);
    b.addEventListener("click", () => choosePerson(p));
    return b;
  }));
}

function showPeople(people) {  // with every answer of the Pi
  hide($("personBtn"), !people || (people.ask && !reviewing));  // while it asks, nobody rows yet
  if (!people) return;
  if (whoRows !== null && whoRows !== people.current) personChanged();
  whoRows = people.current;
  const key = JSON.stringify(people) + window.oarlinkLang.code;
  if (key === peopleDrawn) return;
  peopleDrawn = key;
  drawTiles($("whoTiles"), people);
  drawTiles($("whoDlgTiles"), people);
  const n = people.list.findIndex((p) => p.id === people.current), now = people.list[n];
  if (!now) return;
  $("personBtn").replaceChildren(personFace(now, n));
  $("personBtn").setAttribute("aria-label", window.oarlinkLang.keep(tr("{0} rows. Choose someone else").replace("{0}", personName(now))));
}
function personChanged() {  // the saved sessions are someone else's now
  sessionList = [];
  openSession = null;
  progressData = null;
  afterDone = null;
  if (reviewing) { history.replaceState(null, "", location.hash.split("/")[0]); route(); }
  loadSessions();
}

async function choosePerson(p, row) {
  try {
    const r = await fetch("/api/people/choose", { method: "POST", headers: { "Content-Type": "application/json" },
                                                  body: JSON.stringify({ person: p.id, row }) });
    const answer = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (r.status === 409 && answer.session_running) return askWhose(p);
    if (!r.ok) throw new Error(answer.error || `Failed (${r.status})`);
    $("whoDlg").close();
    if (state && state.people) state.people = { ...state.people, current: answer.current, ask: answer.ask };
    showPeople(state && state.people);
    render();
  } catch (e) { note(e.message === "Failed to fetch" ? "Can't reach the Pi" : e.message, true); }
}
// Someone rows already: is it this person after all, or did the one before forget Done?
function askWhose(p) {
  const list = state.people.list, before = list.find((x) => x.id === state.people.current);
  const say = (key, ...who) => window.oarlinkLang.keep(who.reduce((t, x, n) => t.replace(`{${n}}`, personName(x)), tr(key)));
  $("whoTitle").textContent = say("This session counts for {0} so far. Whose is it?", before);
  hide($("whoDlgTiles"), true);
  hide($("whoWhose"), false);
  $("whoMine").textContent = say("It is of {0}", p);
  $("whoDone").textContent = say("Save it for {0}, then a new one for {1}", before, p);
  $("whoMine").onclick = () => choosePerson(p, "mine");
  $("whoDone").onclick = () => choosePerson(p, "done");
  if (!$("whoDlg").open) $("whoDlg").showModal();
  $("whoMine").focus();
}
$("personBtn").addEventListener("click", () => {
  $("whoTitle").textContent = "Who is rowing?";
  hide($("whoDlgTiles"), false);
  hide($("whoWhose"), true);
  $("whoDlg").showModal();
});
$("whoClose").addEventListener("click", () => $("whoDlg").close());
$("whoDlg").addEventListener("click", (e) => { if (e.target === $("whoDlg")) $("whoDlg").close(); });

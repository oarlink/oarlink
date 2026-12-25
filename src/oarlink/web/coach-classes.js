// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page (coach.js says where it comes from): Peloton's row classes.
// The files share one scope and are loaded in the order of coach.html.
"use strict";

// ------------------------------------------------------------------ Peloton classes (oarlink.peloton.plans index)

const LEVELS = { "-1": ["Recovery", C.dim], 0: ["Easy", C.blue], 1: ["Moderate", C.green], 2: ["Challenging", C.amber],
                 3: ["Max", C.red] };
const PELOTON_CLASS = (id) => `https://members.onepeloton.com/classes/rowing?modal=classDetailsModal&classId=${id}`;
let pel = null, pelLike = null, pelShown = 100;

async function checkClasses() {
  try { window.oarlinkNav.classes((await fetch("/peloton/classes.json", { method: "HEAD", cache: "no-store" })).ok); }
  catch (e) { /* no index: no button */ }
}

// Peloton's drill classes (Form & Drills, Form Fixer): mostly 10 min, filtered by the part of the stroke
// they work on, and left out of the two-class builder.
const DRILLS = "Form & drills", RATES = "Stroke rate";  // Stroke Rate Rows: one rate for the class, filtered by it
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
const hardShare = (c) => ((c.s["2"] || 0) + (c.s["3"] || 0)) / c.len;
const shares = (c) => [0, 1, 2, 3].map((k) => (c.s[k] || 0) / c.len);

// When the class list and your Peloton history were last updated (the Peloton jobs in the service), or that
// the saved Peloton sign-in needs setting up again.
async function showClassSync() {
  let sync = null;
  try {
    const r = await fetch("/peloton/sync.json", { cache: "no-store" });
    if (r.ok) sync = await r.json();
  } catch (e) { /* not updated yet: nothing to show */ }
  const el = $("cSync");
  el.hidden = !sync;
  if (!sync) return;
  const day = (t) => t ? new Date(t * 1000).toLocaleDateString(window.oarlinkLang.locale, { weekday: "short", month: "short", day: "numeric" }) : "never";
  if (sync.ok === false) {
    el.className = "csync warn";
    el.textContent = "Peloton sign-in needed: on the Pi, run sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --setup-peloton. "
      + `Classes last updated ${day(sync.classes_at)}, your history ${day(sync.history_at)}.`;
  } else {
    el.className = "csync";
    el.textContent = `Classes updated ${day(sync.classes_at)} · your history ${day(sync.history_at)}`
      + (sync.last_error ? " · last try failed, will retry" : "");
  }
}

async function openClassesView() {
  showClassSync();
  if (!pel) {
    try {
      const r = await fetch("/peloton/classes.json", { cache: "no-store" });
      if (!r.ok) return;
      pel = (await r.json()).classes;
    } catch (e) { return; }
    const lens = [...new Set(pel.map((c) => c.m))].sort((a, b) => b - a);
    $("cLen").innerHTML = lens.map((m) => `<label class="chip"><input type="checkbox" value="${m}" ${m >= 30 ? "checked" : ""}>${m} min</label>`).join(" ");
    const opt = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`;
    // Instructors as tick-boxes, most classes first; none ticked means all of them.
    const counts = {};
    for (const c of pel) counts[c.i] = (counts[c.i] || 0) + 1;
    $("cWho").innerHTML = Object.keys(counts).sort((a, b) => counts[b] - counts[a])
      .map((w) => `<label><input type="checkbox" value="${esc(w)}"><span translate="no">${esc(w)}</span> <span class="csub">${counts[w]}</span></label>`).join("")
      + `<button id="cWhoAll" type="button">All instructors</button>`;
    $("cSpm").innerHTML = opt("", "Every stroke rate") + [...new Set(pel.filter((c) => c.spm).map((c) => c.spm))]
      .sort((a, b) => a - b).map((r) => opt(r, `${r} spm`)).join("");
    $("cGroup").innerHTML = opt("", "All class types") + [...new Set(pel.map((c) => c.g))].sort().map((g) => opt(g, g)).join("");
    const full = pel.filter((c) => c.g !== DRILLS), firsts = full.concat(pel.filter((c) => c.g === DRILLS));
    const sums = [...new Set(firsts.flatMap((a) => full.map((b) => a.m + b.m)))].filter((m) => m >= 40).sort((a, b) => a - b);
    $("sLen").innerHTML = sums.map((m) => `<option value="${m}" ${m === 50 ? "selected" : ""}>${m} min in all</option>`).join("");
    $("cKey").innerHTML = Object.values(LEVELS).map(([n, col]) => `<span><i style="background:${col}"></i>${n}</span>`).join("")
      + `<span><i style="background:${C.drill};opacity:.6"></i>drill</span>`
      + `<span><i style="height:2px;background:${C.faint}"></i>no target</span><span>- - - Challenging</span>`;
  }
  away("classes");
  address("#classes");
  $("close").hidden = true;
  show("classes");
  renderClasses();
}

function classFilter(ignoreLength = false, ignoreGroup = false) {
  const lens = [...$("cLen").querySelectorAll("input:checked")].map((x) => +x.value);
  const who = [...$("cWho").querySelectorAll("input:checked")].map((x) => x.value), group = ignoreGroup ? "" : $("cGroup").value, hard = $("cHard").value, max = $("cMax").value;
  const q = $("cSearch").value.trim().toLowerCase(), taken = $("cTaken").value, part = $("cPart").value, spm = $("cSpm").value;
  return (c) => (!taken || (taken === "yes" ? c.n > 0 : taken === "no" ? !c.n : c.fav)) && (ignoreLength || lens.includes(c.m)) && (!who.length || who.includes(c.i)) && (!group || c.g === group)
    && (group !== DRILLS || !part || c.fp === part)
    && (group !== RATES || !spm || c.spm === +spm)
    && (!hard || (hard === "le10" ? hardShare(c) <= 0.1 : hard === "le20" ? hardShare(c) <= 0.2 : hardShare(c) >= 0.2))
    && (!max || (max === "none" ? !c.x : c.x > 0)) && (!q || c.t.toLowerCase().includes(q) || c.i.toLowerCase().includes(q));
}

// A class's skyline (or two classes back to back): a small step graph, bar height and colour by level, so the
// shape of the class reads at a glance (as Peloton's Power Zone class graphs); untargeted stretches
// a thin baseline; a faint line at Challenging's height for reference.
const LEVEL_HEIGHT = { "-1": 0.28, 0: 0.42, 1: 0.62, 2: 0.82, 3: 1 };
function classGraph(classes) {
  classes = [].concat(classes);
  // Each class drawn over its rowing window (w: from Peloton's start and end of rowing; older indexes: 0 to len).
  const win = (c) => c.w || [0, c.len];
  const H = 40, joint = 40, total = classes.reduce((t, c) => t + win(c)[1] - win(c)[0], 0) + joint * (classes.length - 1);
  let x0 = 0, bars = "";
  for (const c of classes) {
    const [w0, w1] = win(c);
    x0 -= w0;  // class seconds to x: the window starts at the left edge
    // The class outline's drill stretches: a violet band behind the plan (drills mostly have no pace target).
    for (const [a, b] of c.dr || []) {
      const info = `drill ${clock(b)} at ${clock(a - w0)}`;
      bars += `<rect x="${x0 + a}" y="${H * 0.3}" width="${b}" height="${H * 0.7}" fill="${C.drill}" fill-opacity="0.75" data-info="${info}"><title>${info}</title></rect>`;
    }
    let at = w0;
    for (const [a, b, lv, rate] of [...c.p, [w1, 0, null, null]]) {
      if (a > at) bars += `<rect x="${x0 + at}" y="${H - 2}" width="${a - at}" height="2" fill="${C.faint}"><title>no target ${clock(a - at)}</title></rect>`;
      if (lv !== null) {
        const h = H * LEVEL_HEIGHT[lv];
        const info = `${LEVELS[lv][0]} ${clock(b)} at ${clock(Math.max(0, a - w0))}${rate ? ` · ${rate[0]}–${rate[1]} spm` : ""}`;
        // A tall invisible strip as well, so a thin block is easy to tap.
        bars += `<rect x="${x0 + a}" y="${H - h}" width="${b}" height="${h}" fill="${LEVELS[lv][1]}"/>`
          + `<rect x="${x0 + a}" y="0" width="${b}" height="${H}" fill="transparent" data-info="${info}"><title>${info}</title></rect>`;
      }
      at = Math.max(at, a + b);
    }
    x0 += w1 + joint;
  }
  const ref = H * (1 - LEVEL_HEIGHT[2]);
  return `<svg class="cgraph" viewBox="0 0 ${total} ${H}" preserveAspectRatio="none" role="img" aria-label="skyline: the class plan by level">
    ${bars}<line x1="0" x2="${total}" y1="${ref}" y2="${ref}" stroke="${C.dim}" stroke-width="0.6" stroke-dasharray="6 6" vector-effect="non-scaling-stroke"/></svg>`;
}

// "Taken 2× · 2 Nov (your session ›) · 14 Oct": from Peloton's history, each date linking to the Pi's
// own session of that row when it has one.
function takenLine(c) {
  if (!c.n) return "";
  const day = (t) => { const d = new Date(t * 1000); return `${d.getDate()} ${tr(MONTHS[d.getMonth()])} ${d.getFullYear()}`; };
  const when = (c.taken || []).slice(0, 4).map(([t, sid]) => sid
    ? `<a href="#" data-session="${esc(sid)}">${day(t)}: your session ›</a>` : day(t)).join(" · ");
  return `<div class="ctaken">✓ Taken ${c.n}×${when ? ` · ${when}` : ""}</div>`;
}

// Peloton's stroke-rate target at each level in this class: the range it asks for most.
function rateLine(c) {
  const by = {};
  for (const [, b, lv, rate] of c.p) {
    if (!rate || lv < 0) continue;
    const k = `${rate[0]}–${rate[1]}`;
    (by[lv] = by[lv] || {})[k] = (by[lv][k] || 0) + b;
  }
  const parts = [0, 1, 2, 3].filter((lv) => by[lv]).map((lv) => {
    const ranges = Object.entries(by[lv]).sort((x, y) => y[1] - x[1]);
    return `${LEVELS[lv][0]} ${ranges[0][0]}${ranges.length > 1 ? "+" : ""}`;
  });
  return parts.length ? `Stroke rate (spm): ${parts.join(" · ")} · tap a block for its own` : "";
}

function classRow(c) {
  const drillS = (c.dr || []).reduce((t, x) => t + x[1], 0);  // drill time is untargeted too: told apart
  const blocks = (k) => c.p.filter((x) => x[2] === k).length;
  const totals = [0, 1, 2, 3].filter((k) => c.s[k]).map((k) => `${LEVELS[k][0]} ${clock(c.s[k])} (${blocks(k)})`).join(" · ");
  const d = new Date(c.d * 1000);
  return `<div class="tile crow">
    <div class="ctop"><div><div class="ctitle">${c.fav ? `<span class="cstar" title="Bookmarked in Peloton">★</span> ` : ""}<span translate="no">${esc(c.t)}</span></div>
      <div class="csub">${esc(c.i)} · ${d.getDate()} ${tr(MONTHS[d.getMonth()])} ${d.getFullYear()} · ${esc(c.g)}${c.spm ? ` · ${c.spm} spm` : ""}${c.fp ? ` · ${c.fp === "Whole stroke" ? "whole stroke" : `the ${c.fp.toLowerCase()}`}` : ""}</div></div>
      <div class="cnums"><div><b>${c.if.toFixed(2)}</b><span class="csub">intensity</span></div>
        <div><b>${c.load}</b><span class="csub">load</span></div>
        <div><b>${c.r ?? "–"}</b><span class="csub">members</span></div></div></div>
    ${classGraph(c)}
    <div class="csub cpick">${rateLine(c)}</div>
    <div class="csub">${totals}${c.s["-1"] ? ` · Recovery ${clock(c.s["-1"])}` : ""}${drillS ? ` · drills ${clock(drillS)}` : ""}${c.none - drillS > 0 ? ` · no target ${clock(c.none - drillS)}` : ""}${c.x ? ` · ${c.x} Max sprint${c.x > 1 ? "s" : ""}` : ""}</div>
    ${takenLine(c)}
    <div class="cbtns"><button data-like="${c.id}">Similar</button>
      <a href="${PELOTON_CLASS(c.id)}" target="_blank" rel="noopener">Open in Peloton</a></div></div>`;
}

function renderClasses() {
  if (!pel) return;
  const who = [...$("cWho").querySelectorAll("input:checked")].map((x) => x.value.split(" ")[0]);
  $("cWhoSum").textContent = !who.length ? "All instructors" : who.length <= 3 ? who.join(", ") : `${who.length} instructors`;
  let list = pel.filter(classFilter());
  if (pelLike) {
    const v = shares(pelLike).concat(pelLike.if);
    const dist = (c) => shares(c).concat(c.if).reduce((t, x, k) => t + (x - v[k]) ** 2, 0);
    list = list.filter((c) => c.id !== pelLike.id).sort((a, b) => dist(a) - dist(b));
    $("cLike").hidden = false;
    $("cLike").innerHTML = `Most like <b>${esc(pelLike.t)}</b> (${esc(pelLike.i)}), nearest first · <button id="cUnlike">Clear</button>`;
  } else {
    $("cLike").hidden = true;
    const key = { if: (c) => -c.if, ifl: (c) => c.if, load: (c) => -c.load, hard: (c) => -hardShare(c) * c.len,
                  taken: (c) => -((c.taken || [])[0]?.[0] || (c.n ? 1 : 0)),
                  block: (c) => -Math.max(c.b["2"] || 0, c.b["3"] || 0), x: (c) => -c.x, new: (c) => -(c.d || 0), old: (c) => c.d || 9e15,
                  r: (c) => -(c.r ?? -1), rl: (c) => c.r ?? 99 }[$("cSort").value];
    list.sort((a, b) => key(a) - key(b));
  }
  $("cCount").textContent = `${list.length} of ${pel.length} classes`;
  $("cList").innerHTML = list.slice(0, pelShown).map(classRow).join("");
  $("cMore").hidden = list.length <= pelShown;
  if ($("cStack").open) renderPairs();
}

// Two classes back to back that add up to the chosen length, easier first, at the chosen intensity.
function renderPairs() {
  const total = +$("sLen").value, [lo, hi] = $("sHow").value.split(",").map(Number), first = $("sFirst").value;
  const drillFirst = first.startsWith("drill"), part = first.split(":")[1];
  // The second class: the filters above, but never a drill, and after a drill any type while the type is Form & drills.
  const pool = pel.filter(classFilter(true, drillFirst && $("cGroup").value === DRILLS)).filter((c) => c.g !== DRILLS);
  const who = [...$("cWho").querySelectorAll("input:checked")].map((x) => x.value);
  const firsts = drillFirst ? pel.filter((c) => c.g === DRILLS && (!part || c.fp === part) && (!who.length || who.includes(c.i)))
    : pool.filter((c) => first !== "end" || c.g === "Endurance");
  const mid = (lo + Math.min(hi, 1)) / 2, found = [];
  for (const a of firsts) {
    for (const b of pool) {
      if (a === b || a.m + b.m !== total || (!drillFirst && a.if > b.if)) continue;
      const v = Math.sqrt((a.if ** 2 * a.len + b.if ** 2 * b.len) / (a.len + b.len));
      if (v >= lo && v < hi) found.push([Math.abs(v - mid), v, a, b]);
    }
  }
  found.sort((x, y) => x[0] - y[0]);
  const used = {}, picked = [];  // variety: each class in at most two of the suggestions
  for (const f of found) {
    if ((used[f[2].id] || 0) >= 2 || (used[f[3].id] || 0) >= 2) continue;
    used[f[2].id] = (used[f[2].id] || 0) + 1; used[f[3].id] = (used[f[3].id] || 0) + 1;
    picked.push(f);
    if (picked.length === 15) break;
  }
  $("cPairs").innerHTML = picked.map(([, v, a, b]) => `<div class="tile crow" style="background:var(--bg)">
      <div class="ctop"><div class="ctitle" translate="no">${esc(a.t)} + ${esc(b.t)}</div>
        <div class="cnums"><div><b>${v.toFixed(2)}</b><span class="csub">intensity</span></div></div></div>
      <div class="csub">${esc(a.i)} then ${esc(b.i)} · <a href="${PELOTON_CLASS(a.id)}" target="_blank" rel="noopener">first</a> ·
        <a href="${PELOTON_CLASS(b.id)}" target="_blank" rel="noopener">second</a></div>
      ${classGraph([a, b])}</div>`).join("") || `<div class="hint">No pairs at that length and intensity: try another.</div>`;
}

$("cGroup").addEventListener("change", () => {
  const drills = $("cGroup").value === DRILLS;
  $("cPart").hidden = !drills;
  $("cSpm").hidden = $("cGroup").value !== RATES;
  if ($("cSpm").hidden) $("cSpm").value = "";
  if (drills) $("sFirst").value = "drill" + ($("cPart").value ? `:${$("cPart").value}` : "");
  if (!drills) $("cPart").value = "";
  // Tick the chosen type's lengths when none of its classes would show otherwise (drills are 10 min,
  // Form Fixer 20, and only 30 min and up are ticked at first); always for drills.
  const group = $("cGroup").value, ticked = new Set([...$("cLen").querySelectorAll("input:checked")].map((x) => x.value));
  const lens = new Set(pel.filter((c) => c.g === group).map((c) => String(c.m)));
  if (group && (drills || ![...lens].some((m) => ticked.has(m))))
    for (const x of $("cLen").querySelectorAll("input")) if (lens.has(x.value)) x.checked = true;
});
$("cPart").addEventListener("change", () => { $("sFirst").value = "drill" + ($("cPart").value ? `:${$("cPart").value}` : ""); });
for (const id of ["cSort", "cWho", "cGroup", "cPart", "cSpm", "cHard", "cMax", "cTaken"]) $(id).addEventListener("change", () => { pelShown = 100; renderClasses(); });
$("cSearch").addEventListener("input", () => { pelShown = 100; renderClasses(); });
$("cLen").addEventListener("change", () => { pelShown = 100; renderClasses(); });
$("cWho").addEventListener("click", (e) => {
  if (e.target.id !== "cWhoAll") return;
  for (const x of $("cWho").querySelectorAll("input")) x.checked = false;
  pelShown = 100; renderClasses();
});
document.addEventListener("click", (e) => { if (!e.target.closest("#cWhoDD")) $("cWhoDD").open = false; });
$("cMore").addEventListener("click", () => { pelShown += 100; renderClasses(); });
for (const id of ["sLen", "sHow", "sFirst"]) $(id).addEventListener("change", renderPairs);
$("cStack").addEventListener("toggle", () => { if ($("cStack").open) renderPairs(); });
$("cList").addEventListener("click", (e) => {
  const link = e.target.closest("a[data-session]");
  if (link) { e.preventDefault(); openSessionView(link.dataset.session); return; }
  const block = e.target.closest("rect[data-info]");  // a skyline block: its level, length, start and stroke rate
  if (block) {
    const pick = block.closest(".crow").querySelector(".cpick");
    pick.textContent = block.dataset.info;
    pick.classList.add("on");
    return;
  }
  const b = e.target.closest("button[data-like]");
  if (!b) return;
  pelLike = pel.find((c) => c.id === b.dataset.like);
  renderClasses();
  $("classes").scrollTop = 0;
});
// Clear filters: every class shows again (all lengths ticked, every menu back to "any", no search, no
// Similar). The order and the two-class builder's own choices stay as they are.
$("cClear").addEventListener("click", () => {
  for (const x of $("cLen").querySelectorAll("input")) x.checked = true;
  for (const x of $("cWho").querySelectorAll("input")) x.checked = false;
  for (const id of ["cGroup", "cPart", "cSpm", "cHard", "cMax", "cTaken"]) $(id).value = "";
  $("cPart").hidden = $("cSpm").hidden = true;
  $("cSearch").value = "";
  pelLike = null;
  pelShown = 100;
  renderClasses();
});
$("cLike").addEventListener("click", (e) => { if (e.target.id === "cUnlike") { pelLike = null; renderClasses(); } });

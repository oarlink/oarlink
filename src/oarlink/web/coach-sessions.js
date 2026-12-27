// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page (coach.js says where it comes from): the saved sessions: the list, one session, its strokes and how the stroke changed.
// The files share one scope and are loaded in the order of coach.html.
"use strict";

// ------------------------------------------------------------------ saved session summaries
// Oarlink saves each session on the Pi (recording.py; session_views.py serves them to this page).

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function fmtWhen(epoch) {
  const d = new Date(epoch * 1000);
  const h = d.getHours(), m = String(d.getMinutes()).padStart(2, "0");
  const day = `${tr(WEEKDAYS[d.getDay()])} ${d.getDate()} ${tr(MONTHS[d.getMonth()])}`;
  return window.oarlinkLang.code === "en" ? `${day}, ${h % 12 || 12}:${m} ${h < 12 ? "am" : "pm"}`
    : window.oarlinkLang.keep(`${day}, ${h}:${m}`);
}
const fmtKm = (m) => m >= 1000 ? `${(m / 1000).toFixed(2)} km` : `${m} m`;
const ratingColour = shapeColour;

// The newest session, if it just ended and its summary was not opened yet
function freshSession() {
  const newest = sessionList[0];
  return newest && newest.complete && newest.id !== seenSession &&
    Date.now() / 1000 - (newest.started_at + newest.rowing_s) < 3 * 3600 ? newest : null;
}

// ------------------------------------------------------------------ the pages in the bar (nav.js)
// Sessions, Progress and Classes are views of this page, each with its own address (#sessions,
// #sessions/<id>, #progress, #classes): the bar's links, the browser's Back and a bookmark work.
const VIEW_TITLES = { sessions: "Sessions", progress: "Progress", classes: "Classes" };
function away(view) {  // which view is open; null: Live
  reviewing = !!view;
  $("layout").classList.toggle("reviewing", reviewing);
  document.body.classList.toggle("away", reviewing);
  document.title = view ? `${VIEW_TITLES[view]} · Oarlink` : "Oarlink";
  window.oarlinkNav.here(view || "live");
  if (view) $("close").hidden = true;
}
function route() {
  const [view, id] = location.hash.slice(1).split("/");
  if (view === "sessions") return openSessionView(id);
  if (view === "progress") return openProgressView();
  if (view === "classes") return openClassesView();
  if (reviewing) closeSessionView();
}
function address(hash) {  // the view that opened, without opening it again
  if (location.hash !== hash) history.pushState(null, "", hash || location.pathname);
}
function nothingYet(view, title, text) {
  away(view);
  message(title, text, $("dot").className.replace("dot ", ""));
}

async function loadSessions() {
  try {
    const r = await fetch("/sessions.json", { cache: "no-store" });
    if (!r.ok) return;
    sessionList = await r.json();
  } catch (e) { return; }
  window.oarlinkNav.fresh(!!freshSession());  // point at its summary until it has been opened
  $("sessPick").innerHTML = sessionList.map((x) =>
    `<option value="${x.id}">${fmtWhen(x.started_at)} · ${fmtTime(x.rowing_s)} · ${fmtKm(x.distance_m)}` +
    `${x.drill ? " · drills" : x.intervals ? ` · ${x.intervals} interval${x.intervals > 1 ? "s" : ""}` : ""}${x.complete ? "" : " · in progress"}</option>`
  ).join("");
  if (openSession) $("sessPick").value = openSession.id;
}

async function openSessionView(id) {
  if (!sessionList.length) await loadSessions();
  const asked = id;
  id = id || (sessionList[0] && sessionList[0].id);
  if (!id) return nothingYet("sessions", "No sessions yet", "Your rows show here, from 30 strokes on");
  const r = await fetch(`/session/${id}.json`, { cache: "no-store" }).catch(() => null);
  if (!r || !r.ok) {
    return nothingYet("sessions", r ? "This session isn't there" : "Can't reach the Pi", r ? "Pick Sessions for your newest row" : "Try again in a moment");
  }
  openSession = await r.json();
  if (sessionList[0] && id === sessionList[0].id) {
    seenSession = id;
    try { localStorage.setItem("seenSession", id); } catch (e) { /* storage off: fine */ }
  }
  away("sessions");
  address(asked ? `#sessions/${id}` : "#sessions");
  show("session");
  $("sessPick").value = id;
  renderSession(openSession);
  loadSessions();
}

function closeSessionView() {
  afterDone = null;
  away(null);
  if (location.hash) history.replaceState(null, "", location.pathname);
  render();
}

// Where the session has been sent (uploads.py notes it beside the session).
function sentTo(s) {
  const u = Object.assign({}, s.uploads || {});
  if (!u.intervals_note && s.intervals_icu) u.intervals_note = s.intervals_icu;
  const places = [];
  if (u.intervals_activity) places.push("intervals.icu");
  if (u.intervals_note) places.push("intervals.icu calendar");
  if (u.strava) places.push("Strava");
  return places.length ? ` · sent to ${places.join(" and ")}` : "";
}

// What turned the session down, and why (23 Dec 2026: it only ever said where a session had gone, so a
// failed upload looked like none). Oarlink gives up after a few tries; Send again starts afresh.
function drawUploads(s) {
  const failed = (s.uploads && s.uploads.failed) || [];
  $("ssUploads").hidden = !failed.length;
  $("ssAgain").hidden = failed.every((f) => f.trying);
  $("ssAgain").disabled = false;
  $("ssUploadsText").textContent = failed.map((f) => `Not sent to ${f.name}${f.error ? `: ${f.error}` : ""}. ` +
    (f.trying ? "Oarlink tries again by itself." : `Oarlink tried ${f.tries} times and stopped.`)).join(" ");
}
$("ssAgain").addEventListener("click", async () => {
  const id = openSession && openSession.id;
  if (!id) return;
  $("ssAgain").disabled = true;
  try {
    const r = await fetch("/api/uploads/again", { method: "POST", headers: { "Content-Type": "application/json" },
                                                  body: JSON.stringify({ session: id }) });
    const answer = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (!r.ok) throw new Error(answer.error || `Failed (${r.status})`);
    $("ssAgain").hidden = true;
    $("ssUploadsText").textContent = `Sending to ${answer.to.join(" and ")} again\u2026`;
    // Look a few times how it went, while this session is open
    for (const wait of [4000, 8000, 20000, 40000]) {
      await new Promise((done) => setTimeout(done, wait));
      if (!reviewing || !openSession || openSession.id !== id) return;
      const again = await fetch(`/session/${id}.json`, { cache: "no-store" }).then((x) => (x.ok ? x.json() : null)).catch(() => null);
      if (!again || !openSession || openSession.id !== id) continue;
      openSession.uploads = again.uploads;
      const went = sentTo(again).replace(" \u00b7 s", "S");
      if (again.uploads.failed.length) return drawUploads(again);
      if (answer.to.every((name) => went.includes(name))) {
        $("ssUploadsText").textContent = `${went}.`;
        return;
      }
    }
    $("ssUploadsText").textContent = "Not sent yet; Oarlink keeps trying.";
  } catch (e) {
    $("ssAgain").disabled = false;
    $("ssUploadsText").textContent = e.message;
  }
});

// Delete a saved session (23 Dec 2026, David: it could only be done on the Pi). What was sent to
// Strava or intervals.icu stays there, so the question says so.
$("ssDelete").addEventListener("click", async () => {
  const s = openSession;
  if (!s) return;
  const sent = sentTo(s).replace(" \u00b7 sent to ", "");
  const question = `Delete the session of ${fmtWhen(s.started_at)}, ${fmtKm(s.distance_m)}? ` +
    "It leaves Sessions and Progress. Its files go to the discarded folder on the Pi." +
    (sent ? ` What was sent to ${sent} stays there: delete it there too.` : "");
  if (!confirm(question)) return;
  const btn = $("ssDelete");
  btn.disabled = true;
  try {
    const r = await fetch("/api/session/delete", { method: "POST", headers: { "Content-Type": "application/json" },
                                                   body: JSON.stringify({ session: s.id }) });
    const answer = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (!r.ok) throw new Error(answer.error || `Failed (${r.status})`);
    openSession = null;
    progressData = null;
    history.replaceState(null, "", "#sessions");  // Back does not lead to the one that is gone
    await loadSessions();
    await openSessionView();
    $("session").scrollTop = 0;
    note("Session deleted");
    $("sessPick").focus({ preventScroll: true });
  } catch (e) {
    note(e.message === "Failed to fetch" ? "Can't reach the Pi" : e.message, true);
  } finally {
    btn.disabled = false;
  }
});

// ------------------------------------------------------------------ the session over time, and its laps
// (13 Dec 2026, UX review B1): what rowers look at first after intervals. Worked out from the saved
// strokes (/strokes/<id>.json), so older sessions have it too.
function lapsFrom(strokes, iv) {
  const laps = [];
  let prevEnd = 0;
  iv.forEach((i) => {
    const start = i.started_at_s ?? 0, end = start + (i.duration_s || 0);
    const inIt = strokes.filter((r) => r.t >= start && r.t <= end + 0.5);
    const before = strokes.filter((r) => r.t < start);
    const from = before.length ? before[before.length - 1].distance_m : (inIt[0] ? inIt[0].distance_m : 0);
    const metres = inIt.length ? inIt[inIt.length - 1].distance_m - from : 0;
    const hrs = inIt.map((r) => r.heart_rate).filter(Boolean);
    const restRows = strokes.filter((r) => r.t > prevEnd && r.t < start);
    const restHr = restRows.map((r) => r.heart_rate).filter(Boolean);
    if (laps.length && start - prevEnd > 1) {
      laps.push({ rest: true, duration_s: start - prevEnd, hr_end: restHr.length ? restHr[restHr.length - 1] : null });
    }
    laps.push({ ...i, distance_m: Math.round(metres), pace_s: metres > 0 ? Math.round(i.duration_s * 500 / metres) : null,
      hr_avg: hrs.length ? Math.round(hrs.reduce((a, b) => a + b, 0) / hrs.length) : null, hr_max: hrs.length ? Math.max(...hrs) : null });
    prevEnd = end;
  });
  return laps;
}

// ------------------------------------------------------------------ how the stroke changed (curves.py)
// The mean force curve of each quarter of the Easy rowing, and the force at one place in the drive over
// the row (after Jaap van Ekris, 21 Dec 2026). First and last quarter stand out, by colour, by a dash and
// by name; the two between are thin. In newton, not scaled: a quarter that got weaker shows.
const QUARTERS = ["first quarter", "last quarter"];
let curvesOf = null, curvesData = null, curvesPlace = 0;

async function loadCurves(s) {
  const key = `${s.id} ${s.saved_at}`;  // a session still being rowed is saved again and again
  if (curvesOf === key && curvesData) return drawCurves();  // redrawn after a turn of the screen
  $("ssCurvesTile").hidden = true;
  curvesOf = key; curvesData = null;
  if (s.drill) return;
  let d = null;
  try {
    const r = await fetch(`/curves/${s.id}.json`, { cache: "no-store" });
    if (r.ok) d = await r.json();
  } catch (e) { /* the rest of the page is there */ }
  if (!d || curvesOf !== key) return;
  curvesData = d;
  $("ssCurvesTile").hidden = false;
  $("ssCurvesLabel").textContent = `YOUR ${d.rowing === "easy" ? "EASY " : ""}STROKE, QUARTER BY QUARTER`;
  $("ssCurvesText").textContent = d.text;
  const a = d.quarters[0], z = d.quarters[d.quarters.length - 1];
  const of = (q) => `${fmtTime(q.from_s)} to ${fmtTime(q.to_s)}${q.spm ? `, ${q.spm.toFixed(0)} spm` : ""}`;
  $("ssQuartersKey").textContent = `First quarter ${of(a)} (dashed); last quarter ${of(z)} (solid); thin: the two between. Average force${d.force_relative ? "" : " in newton"} along the drive.`;
  $("ssPlaces").replaceChildren(...d.places.map((p, k) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = k === 0 ? `Early ${p}%` : k === d.places.length - 1 ? `Late ${p}%` : `${p}%`;
    b.addEventListener("click", () => { curvesPlace = k; drawCurves(); });
    return b;
  }));
  drawCurves();
}

function chartArea(canvas, top, bottom, numbers = true) {  // a canvas with a newton scale at the left
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return null;
  const g = cleared(canvas, w * dpr, h * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const a = { g, w, h, x0: 40, x1: w - 8, y0: 12, y1: h - 22 };
  a.y = (v) => a.y1 - (v - bottom) / (top - bottom) * (a.y1 - a.y0);
  g.font = "13px system-ui, sans-serif"; g.textBaseline = "middle"; g.textAlign = "right"; g.lineWidth = 1;
  const span = top - bottom, step = [10, 20, 50, 100, 200, 500].find((x) => span / x <= 5) || 1000;
  for (let v = Math.ceil(bottom / step) * step; v <= top; v += step) {
    g.strokeStyle = C.faint; g.beginPath(); g.moveTo(a.x0, a.y(v)); g.lineTo(a.x1, a.y(v)); g.stroke();
    if (numbers) { g.fillStyle = C.dim; g.fillText(`${v}`, a.x0 - 5, a.y(v)); }
  }
  g.textBaseline = "alphabetic";
  return a;
}

function drawCurves() {
  const d = curvesData, newton = d.force_relative ? "" : " newton", qs = d.quarters, last = qs.length - 1, place = d.places[curvesPlace];
  [...$("ssPlaces").children].forEach((b, k) => b.setAttribute("aria-pressed", String(k === curvesPlace)));
  // One scale for both charts and every place, from 0 (25 Dec 2026, David): a dot stands as high as
  // the curve does there. A stray stroke does not set it.
  const high = (k) => { const v = d.series.map((r) => r.n[k]).sort((p, q) => p - q); return v[Math.round(0.98 * (v.length - 1))] || 0; };
  const top = Math.max(...qs.map((q) => q.peak_n), ...d.places.map((_, k) => high(k))) * 1.08;
  // 1. the curves
  const cv = $("ssQuarters");

  describe(cv, `Mean force curves. First quarter: peak ${newton ? `${Math.round(qs[0].peak_n)}${newton} ` : ""}at ${qs[0].peak_at_pct}% of the drive; ` +
    `last quarter: peak ${newton ? `${Math.round(qs[last].peak_n)}${newton} ` : ""}at ${qs[last].peak_at_pct}%. ${d.text}`);
  const a = chartArea(cv, top, 0, !!newton);
  if (a) {
    const { g } = a, x = (k, n) => a.x0 + k / (n - 1) * (a.x1 - a.x0);
    const px = a.x0 + place / 100 * (a.x1 - a.x0);  // the place the other chart follows
    g.strokeStyle = C.dim; g.lineWidth = 1; g.setLineDash([2, 4]);
    g.beginPath(); g.moveTo(px, a.y0); g.lineTo(px, a.y1); g.stroke();
    const order = [...qs.keys()].filter((k) => k !== 0 && k !== last).concat(0, last);
    for (const k of order) {
      const edge = k === 0 || k === last, c = qs[k].curve_n;
      g.strokeStyle = k === 0 ? C.blue : k === last ? C.amber : C.dim;
      g.lineWidth = edge ? 3 : 1; g.setLineDash(k === 0 ? [9, 5] : []);
      g.beginPath(); c.forEach((v, i) => (i ? g.lineTo(x(i, c.length), a.y(v)) : g.moveTo(x(i, c.length), a.y(v)))); g.stroke();
    }
    g.setLineDash([]);
    g.fillStyle = C.dim; g.textAlign = "left"; g.fillText("catch", a.x0, a.h - 5);
    g.textAlign = "right"; g.fillText("finish", a.x1, a.h - 5);
    g.textAlign = "center"; g.fillText(`${place}%`, Math.min(Math.max(px, a.x0 + 60), a.x1 - 60), a.h - 5);
    // the names, at the right where the curves are low
    [[0, C.blue, [9, 5]], [last, C.amber, []]].forEach(([k, colour, dash], n) => {
      const y = a.y0 + 10 + n * 22;
      g.strokeStyle = colour; g.lineWidth = 3; g.setLineDash(dash);
      g.beginPath(); g.moveTo(a.x1 - 34, y - 4); g.lineTo(a.x1, y - 4); g.stroke(); g.setLineDash([]);
      g.textAlign = "right"; g.lineWidth = 5; g.strokeStyle = C.tile;  // clear of the lines behind it
      g.strokeText(QUARTERS[n], a.x1 - 40, y);
      g.fillStyle = C.fg; g.fillText(QUARTERS[n], a.x1 - 40, y);
    });
  }
  // 2. the force at one place, over the row
  const pv = $("ssPlace"), ys = d.series.map((r) => r.n[curvesPlace]), ts = d.series.map((r) => r.t);
  const means = qs.map((q) => ys.filter((_, i) => ts[i] >= q.from_s && ts[i] <= q.to_s)).map((v) => v.reduce((p, c) => p + c, 0) / Math.max(1, v.length));
  describe(pv, `Force at ${place}% of the drive, average per quarter: ${newton ? means.map((m) => Math.round(m)).join(", ") + newton : means.map((m) => `${Math.round(m / means[0] * 100)}%`).join(", ") + " of the first"}`);
  const b = chartArea(pv, top, 0, !!newton);
  if (!b) return;
  const { g } = b, t0 = ts[0], t1 = ts[ts.length - 1] || 1, bx = (t) => b.x0 + (t - t0) / Math.max(1, t1 - t0) * (b.x1 - b.x0);
  g.save(); g.beginPath(); g.rect(b.x0, 0, b.x1 - b.x0, b.y1 + 2); g.clip();
  g.fillStyle = C.dim;
  ts.forEach((t, i) => { g.beginPath(); g.arc(bx(t), b.y(ys[i]), 2.2, 0, 7); g.fill(); });
  g.restore();
  qs.forEach((q, k) => {
    const xa = bx(q.from_s), xb = bx(q.to_s), y = b.y(means[k]);
    g.strokeStyle = k === 0 ? C.blue : k === last ? C.amber : C.fg; g.lineWidth = 4;
    g.beginPath(); g.moveTo(xa, y); g.lineTo(xb, y); g.stroke();
    const label = newton ? `${Math.round(means[k])} N` : k === 0 ? "" : (Math.round((means[k] / means[0] - 1) * 100) ? signed(Math.round((means[k] / means[0] - 1) * 100), "%") : "same"), up = y - 9 > b.y0 + 8 ? y - 9 : y + 20;
    g.font = "700 14px system-ui, sans-serif"; g.textAlign = "center";
    g.lineWidth = 4; g.strokeStyle = C.tile; g.strokeText(label, (xa + xb) / 2, up);
    g.fillStyle = C.fg; g.fillText(label, (xa + xb) / 2, up);
  });
  g.font = "13px system-ui, sans-serif"; g.fillStyle = C.dim;
  g.textAlign = "left"; g.fillText(fmtTime(t0), b.x0, b.h - 5); g.textAlign = "right"; g.fillText(fmtTime(t1), b.x1, b.h - 5);
}

function lapsTable(laps) {
  const hr = laps.some((l) => l.hr_avg);
  const shape = (i) => i.rating === "unknown" ? "–" : i.balance !== null && i.balance !== undefined
    ? (i.balance >= 1 ? "late" : i.balance <= -1 ? "faded" : "good") : signed(i.finish_pct, "%");
  const rows = laps.map((l) => l.rest
    ? `<tr class="rest"><td></td><td>${fmtTime(l.duration_s)}</td><td colspan="${hr ? 4 : 3}">rest</td>` +
      (hr ? `<td>${l.hr_end ? `→ ${l.hr_end}` : ""}</td>` : "") + `<td></td></tr>`
    : `<tr><td class="n">${l.index}</td><td>${fmtTime(l.duration_s)}</td><td><b>${l.power_w}</b></td>` +
      `<td>${l.distance_m || "–"}</td><td>${l.pace_s ? fmtPace(l.pace_s) : "–"}</td><td>${l.stroke_rate_spm ? Math.round(l.stroke_rate_spm) : "–"}</td>` +
      (hr ? `<td>${l.hr_avg || "–"}${l.hr_max ? ` <span class="dim">/ ${l.hr_max}</span>` : ""}</td>` : "") +
      `<td style="color:${shapeColour(l)}">${shape(l)}</td></tr>`);
  return `<table class="laps"><thead><tr><th>#</th><th>time</th><th>W</th><th>m</th><th>/500 m</th><th>spm</th>` +
    (hr ? "<th>♥ avg / max</th>" : "") + `<th>shape</th></tr></thead><tbody>${rows.join("")}</tbody></table>`;
}

function drawTimeline(canvas, strokes, iv, bands) {
  describe(canvas, `Power${strokes.some((r) => r.heart_rate) ? " and heart rate" : ""} through the session: ` +
    `${strokes.length} strokes${Array.isArray(iv) && iv.length ? `, ${iv.length} hard effort${iv.length === 1 ? "" : "s"} marked` : ""}`);
  const box = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, box.width * dpr); canvas.height = Math.max(1, box.height * dpr);
  const g = canvas.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const W = box.width, H = box.height, L = 40, R = strokes.some((r) => r.heart_rate) ? 40 : 10, T = 8, B = 22;
  g.clearRect(0, 0, W, H);
  if (strokes.length < 2) return;
  const tMax = strokes[strokes.length - 1].t || 1;
  const smooth = strokes.map((r, k) => {  // power over 5 strokes around each (centred: no lag behind the efforts)
    const w = strokes.slice(Math.max(0, k - 2), k + 3);
    return w.reduce((a, b) => a + (b.power_w || 0), 0) / w.length;
  });
  const pMax = Math.max(50, ...smooth) * 1.1;
  const X = (t) => L + (W - L - R) * t / tMax, Y = (p) => T + (H - T - B) * (1 - p / pMax);
  // the efforts, shaded in their intensity's colour
  iv.forEach((i) => {
    const x0 = X(i.started_at_s ?? 0), x1 = X((i.started_at_s ?? 0) + (i.duration_s || 0));
    g.fillStyle = (ZONE_COLOURS[i.intensity] || C.amber) + "33";
    g.fillRect(x0, T, Math.max(2, x1 - x0), H - T - B);
    g.fillStyle = C.dim; g.font = "12px system-ui, sans-serif"; g.textAlign = "center";
    g.fillText(String(i.index), (x0 + x1) / 2, T + 12);
  });
  // axes: watts left, minutes along the bottom
  g.strokeStyle = C.faint; g.fillStyle = C.dim; g.font = "11px system-ui, sans-serif"; g.textAlign = "right";
  const step = pMax > 300 ? 100 : 50;
  for (let p = step; p < pMax; p += step) {
    g.beginPath(); g.moveTo(L, Y(p)); g.lineTo(W - R, Y(p)); g.stroke();
    g.fillText(`${p}`, L - 4, Y(p) + 4);
  }
  g.textAlign = "center";
  const minutes = tMax / 60, every = minutes > 40 ? 10 : minutes > 15 ? 5 : minutes > 6 ? 2 : 1;
  for (let m = 0; m <= minutes; m += every) g.fillText(`${m}′`, X(m * 60), H - 6);
  // power
  g.strokeStyle = C.fg; g.lineWidth = 1.6; g.beginPath();
  strokes.forEach((r, k) => (k ? g.lineTo(X(r.t), Y(smooth[k])) : g.moveTo(X(r.t), Y(smooth[k]))));
  g.stroke();
  // heart rate, on its own scale at the right
  const hrRows = strokes.filter((r) => r.heart_rate);
  if (hrRows.length > 1) {
    const lo = Math.min(...hrRows.map((r) => r.heart_rate)) - 5, hi = Math.max(...hrRows.map((r) => r.heart_rate)) + 5;
    const Yh = (h) => T + (H - T - B) * (1 - (h - lo) / (hi - lo));
    g.strokeStyle = C.red; g.lineWidth = 1.4; g.beginPath();
    hrRows.forEach((r, k) => (k ? g.lineTo(X(r.t), Yh(r.heart_rate)) : g.moveTo(X(r.t), Yh(r.heart_rate))));
    g.stroke();
    g.fillStyle = C.red; g.textAlign = "left";
    [lo + 5, hi - 5].forEach((h) => g.fillText(`${Math.round(h)}`, W - R + 4, Yh(h) + 4));
  }
}

async function loadTimeline(s) {
  const tile = $("ssTimeTile"), lapsTile = $("ssLapsTile");
  tile.hidden = true; lapsTile.hidden = true;
  let strokes;
  try {
    const r = await fetch(`/strokes/${s.id}.json`, { cache: "no-store" });
    if (!r.ok) return;
    strokes = await r.json();
  } catch (e) { return; }  // no strokes: the summary without them
  if (!openSession || openSession.id !== s.id || !Array.isArray(strokes)) return;
  const iv = s.intervals || [];
  tile.hidden = false;
  $("ssTimeKey").textContent = "white: watts (over 5 strokes)" + (strokes.some((r) => r.heart_rate) ? " · red: heart rate" : "") +
    (iv.length ? " · shaded: the efforts" : "");
  drawTimeline($("ssTime"), strokes, iv, s.power_bands);
  if (iv.length) { lapsTile.hidden = false; $("ssLaps").innerHTML = lapsTable(lapsFrom(strokes, iv)); }
}

// The curve's shape (coach.stroke_shape, 14 Dec 2026): shown and collected, not judged yet.
const SHAPE = [
  { key: "fullness_pct", name: "How full", sub: "full", show: (v) => `${Math.round(v)}%`,
    why: "The average force over the drive against the peak: 100% is a rectangle, 50% a triangle." },
  { key: "catch_cm", name: "Half force at", sub: "to half force", show: (v) => `${Math.round(v)} cm`,
    why: "How far the handle travels from the catch before the force reaches half its peak. Lower is quicker." },
  { key: "rise70_pct", name: "70% force at", sub: "of the drive to 70% force", show: (v) => `${Math.round(v)}%`,
    why: "How far into the drive the force reaches 70% of its peak. Kleshnev (The Biomechanics of Rowing) reads this as " +
      "the best single sign of an effective stroke: the arms can take up load quickly, but only legs and body moving the " +
      "rower's mass bring it to 70% early. On water about 13-16% of the stroke; ergometer curves are slimmer." },
  { key: "dips_pct", name: "Uneven", sub: "uneven", show: (v) => `${v.toFixed(1)}%`,
    why: "How far the force in the middle of the drive falls below a smooth line (a hollow, or a flat spot between two " +
      "steeper stretches), as a share of the stroke's force. Lower is smoother, 0 is smooth." },
];

function shapeRows(s) {
  const easy = s.easy_shape || {}, iv = s.intervals || [];
  const efforts = (key) => {  // weighted by their strokes
    const got = iv.filter((i) => i[key] != null), n = got.reduce((a, i) => a + (i.strokes || 1), 0);
    return got.length ? got.reduce((a, i) => a + i[key] * (i.strokes || 1), 0) / n : null;
  };
  return SHAPE.filter((m) => easy[m.key] != null && !(m.key === "catch_cm" && s.force_relative)).map((m) => {
    const e = efforts(m.key);
    return { ...m, easy: m.show(easy[m.key]), efforts: e != null ? m.show(e) : null };
  });
}

function shapeTable(rows) {
  const efforts = rows.some((r) => r.efforts != null);
  return `<table class="laps"><thead><tr><th scope="col">Measure</th><th scope="col">Easy</th>${efforts ? '<th scope="col">Efforts</th>' : ""}</tr></thead><tbody>` +
    rows.map((r) => `<tr><th scope="row">${r.name}</th><td><b>${r.easy}</b></td>${efforts ? `<td>${r.efforts ?? "–"}</td>` : ""}</tr>`).join("") +
    `</tbody></table><details><summary>What these mean</summary><dl>` +
    rows.map((r) => `<dt>${r.name}</dt><dd>${r.why}</dd>`).join("") +
    `</dl><p>Compare with your own earlier sessions: there is no ideal curve.</p></details>`;
}

function renderSession(s) {
  const iv = s.intervals || [];
  $("ssTitle").textContent = fmtWhen(s.started_at);
  $("ssSub").textContent = (s.drill ? "Drills · no force-curve analysis · " : "") + (s.complete ? "Session summary" :
    `In progress · saved ${new Date(s.saved_at * 1000).toLocaleTimeString(window.oarlinkLang.locale, { hour: "numeric", minute: "2-digit" })}`) +
    sentTo(s);
  drawUploads(s);
  // The one still being rowed: Discard, on Live
  hide($("ssDelete"), !!(state && state.session && state.session.session === s.id));
  const stats = [
    ["TIME", fmtTime(s.rowing_s), `${s.strokes} strokes`],
    ["DISTANCE", fmtKm(s.distance_m), `${Math.round(s.rowing_s && s.distance_m ? s.rowing_s * 500 / s.distance_m : 0) ? fmtPace(Math.round(s.rowing_s * 500 / s.distance_m)) + " /500 m" : ""}`],
    ["AVERAGE", `${s.avg_power_w} W`, s.avg_length_cm ? `${s.avg_length_cm} cm strokes` : ""],
  ];
  if (s.steady_power_w != null) stats.push(["EASY", `${s.steady_power_w} W`, s.steady_length_cm ? `${s.steady_length_cm} cm strokes` : ""]);
  if (iv.length) {
    const good = iv.filter((i) => i.rating === "good" && !i.legs_late).length;
    stats.push(["INTERVALS", `${iv.length}`, `${good} kept their shape`]);
  }
  const shape = shapeRows(s);
  if (shape.length) stats.push(["CURVE (EASY)", `${shape[0].easy} ${shape[0].sub}`, shape[0].efforts != null ? `efforts ${shape[0].efforts}` : ""]);
  $("ssShapeTile").hidden = !shape.length;
  if (shape.length) $("ssShape").innerHTML = shapeTable(shape);
  if (s.heart_rate) stats.push(["HEART RATE", `${s.heart_rate.avg} bpm`, `max ${s.heart_rate.max}` +
    (s.heart_rate.drift_pct !== null && s.heart_rate.drift_pct !== undefined ? ` · drift ${signed(Math.round(s.heart_rate.drift_pct), "%")}` : "")]);
  $("ssStats").innerHTML = stats.map(([l, v, sub]) =>
    `<div class="tile"><div class="label">${l}</div><div class="value">${v}</div><div class="sub">${sub}</div></div>`).join("");
  $("ssFindings").innerHTML = (s.findings || []).map((f) => `<li>${esc(f)}</li>`).join("");  // a workout's name can be in them
  loadTimeline(s);
  loadCurves(s);
  const cl = s.claude;  // Claude's report (claude_report.py), when set up; plain text, escaped here
  $("ssClaudeTile").hidden = !cl && !s.claude_pending;
  if (!cl && s.claude_pending) {
    // Not written (yet): Oarlink tries again now; ask once more in a little while
    const why = s.claude_problem ? ` The last try failed: ${String(s.claude_problem).replace(/[&<>"]/g, "")}.` : "";
    $("ssClaude").innerHTML = `<p class="sub">Claude is writing this session's report…${why}</p>`;
    if (!s._asked) {
      const id = $("sessPick").value;
      setTimeout(async () => {
        try {
          const again = await (await fetch(`/session/${id}.json`, { cache: "no-store" })).json();
          if (reviewing && $("sessPick").value === id) {
            openSession = { ...again, _asked: true };
            renderSession(openSession);
          }
        } catch (e) { /* the next time the session is opened */ }
      }, 30000);
    }
  }
  if (cl) {
    const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
    const list = (title, xs) => xs && xs.length ? `<h3>${title}</h3><ul class="findings">${xs.map((x) => `<li translate="no">${esc(x)}</li>`).join("")}</ul>` : "";
    $("ssClaude").innerHTML = (s.claude_other_language ? otherLanguageHtml() : "") + `<p translate="no">${esc(cl.summary)}</p>` + list("Went well", cl.went_well) + list("To watch", cl.to_watch) +
      (cl.next_session ? `<h3>Next session</h3><p translate="no">${esc(cl.next_session)}</p>` : "") + workoutHtml(cl.next_workout);
    const ready = $("ssClaude").querySelector("button.ready");
    if (ready) ready.addEventListener("click", () => putReady(ready, s.id));
    const said = /^[a-z]{2}$/.test(cl.language || "") ? cl.language : s.claude_other_language ? "en" : "";  // read out in its own language
    if (said) for (const el of $("ssClaude").querySelectorAll("[translate=no]")) el.lang = said;
    const again = $("ssClaude").querySelector("button.again");
    if (again) again.addEventListener("click", () => writeAgain(again, s.id));
  }
  $("ssCards").innerHTML = iv.map((i) => {
    const flags = [i.legs_late ? "LATE PUSH" : "", i.peak_wanders ? "PEAK LESS CONSISTENT" : "", i.uneven ? "UNEVEN" : "", i.transition ? `TRANSITION ${i.stall_pct}%` : "",
                   i.duration_s >= 90 && i.fade_pct <= -5 ? `FADED ${signed(i.fade_pct, "%")}` : ""]
      .filter(Boolean).join(" · ");
    return `<div class="tile card">
      <div class="top"><span class="name">I${i.index} · ${fmtTime(i.duration_s)} · ${i.power_w} W</span>
        <span class="pct" style="color:${ratingColour(i)}" title="Finish: the force in the back half of the drive, against your Easy rowing">finish ${signed(i.finish_pct, "%")}</span></div>
      <canvas data-i="${i.index}" aria-hidden="true"></canvas>
      <div class="sub">${i.stroke_rate_spm} spm${lengthKnown(i) ? ` · ${Math.round(i.length_cm)} cm (${signed(Math.round(i.length_delta_cm), "")})` : ""}${i.peak_n != null ? ` · peak ${i.peak_n} N` : ""}</div>
      ${i.peak_spread_pct !== undefined ? `<div class="sub">peak at ${i.peak_at_pct}% ±${Math.round(i.peak_spread_pct)} (steady ${i.steady_peak_at_pct}% ±${Math.round(i.steady_peak_spread_pct)})</div>` : ""}
      ${i.hr_peak ? `<div class="sub">♥ ${i.hr_avg ?? "–"} avg · ${i.hr_peak} peak${i.hr_recovery !== null && i.hr_recovery !== undefined ? ` · −${i.hr_recovery} in 1 min after` : ""}</div>` : ""}
      ${flags ? `<div class="flag">${flags}</div>` : ""}</div>`;
  }).join("");
  for (const cv of $("ssCards").querySelectorAll("canvas")) {
    const i = iv.find((x) => x.index === Number(cv.dataset.i));
    drawCurve(cv, i.curve, i.steady_curve, ratingColour(i), "both", false);
  }
  $("ssHint").textContent = "Finish = how much of the stroke's force comes in the back half of the drive, against your " +
    "steady rowing. Peak at = where in the drive the force peaks, ± how much that varies stroke to stroke " +
    "(the coach reads some 20 points along the drive, about 5% apart, so small differences mean little). " +
    "These describe the curve, not which muscles did the work: video shows that. " +
    "Curves: grey line = your steady shape, light grey = force missing." +
    (s.heart_rate ? " Heart rate drift = extra heartbeats per watt in the second half of the steady rowing (under 5% is typical)."
                  : " No heart rate: turn on a strap under Settings to have it here.");
}

window.addEventListener("hashchange", route);
document.querySelector('.site a[data-view="live"]').addEventListener("click", (e) => {  // no reload: Live is here
  e.preventDefault();
  if (location.hash) history.pushState(null, "", location.pathname);
  closeSessionView();
});
$("rLast").addEventListener("click", () => openSessionView());
$("sessPick").addEventListener("change", (e) => openSessionView(e.target.value));

// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page (coach.js says where it comes from): Progress: the weeks, the bests and the zones.
// The files share one scope and are loaded in the order of coach.html.
"use strict";

// ------------------------------------------------------------------ progress over weeks

let progressData = null;

async function openProgressView() {
  const weeks = $("pRange").value;
  try {
    const r = await fetch(`/progress.json${weeks ? `?weeks=${weeks}` : ""}`, { cache: "no-store" });
    if (!r.ok) throw new Error(String(r.status));
    progressData = await r.json();
  } catch (e) { return nothingYet("progress", "Can't read your progress", "Try again in a moment"); }
  away("progress");
  address("#progress");
  show("progress");
  renderProgress(progressData);
}

const shortDate = (epoch) => { const d = new Date(epoch * 1000); return `${d.getDate()} ${tr(MONTHS[d.getMonth()])}`; };

// A small chart: dated points (or weekly bars), optional green band and zero line.
function drawChart(canvas, { xs, series, bars = false, band = null, zero = null, fmt = (v) => `${v}` }) {
  const tile = canvas.closest(".chart");
  const label = tile && tile.querySelector(".label"), legend = tile && tile.querySelector(".legend");
  const filled = series.map((s) => s.values.filter((x) => x !== null && x !== undefined)).filter((v) => v.length);
  const words = filled.map((v, n) => {
    const line = filled.length > 1 ? `set ${n + 1}: ` : "";
    if (v.length === 1) return `${line}${fmt(v[0])}`;
    const a = fmt(v[0]), b = fmt(v[v.length - 1]);
    return `${line}${a === b ? `steady at ${a}` : `from ${a} to ${b}`} over ${v.length} ${bars ? "weeks" : "sessions"}`;
  });
  requestAnimationFrame(() => describe(canvas, window.oarlinkLang.keep(  // once the page's own words are in its language
    `${label ? tr(label.textContent).toLowerCase() : tr("chart")}${legend ? ` (${legend.textContent})` : ""}: ` +
    (words.length ? words.map((x) => tr(x)).join("; ") : tr("no data yet")))));
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const g = cleared(canvas, w * dpr, h * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const all = series.flatMap((s) => s.values).filter((v) => v !== null && v !== undefined);
  if (!all.length || !xs.length) {
    g.fillStyle = C.dim; g.font = "14px system-ui, sans-serif"; g.textAlign = "center";
    g.fillText("No data yet", w / 2, h / 2); return;
  }
  let lo = Math.min(...all, ...(band || []), zero ?? Infinity, bars ? 0 : Infinity);
  let hi = Math.max(...all, ...(band || []), zero ?? -Infinity);
  if (hi === lo) { hi += 1; lo -= 1; }
  // Round the scale to tidy steps (1, 2, 2.5 or 5 times a power of ten), three steps tall.
  const raw = (hi - lo) / 3, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((v) => v >= raw);
  lo = Math.floor(lo / step) * step; hi = lo + 3 * step;
  while (hi < Math.max(...all)) hi += step;
  const ticks = Math.round((hi - lo) / step);
  const L = 46, R = 10, T = 10, B = 24, x0 = L, x1 = w - R, y0 = T, y1 = h - B;
  const Y = (v) => y1 - (v - lo) / (hi - lo) * (y1 - y0);
  const n = xs.length, t0 = Math.min(...xs), t1 = Math.max(...xs);
  const X = bars ? (i) => x0 + (i + 0.5) * (x1 - x0) / n
                 : (i) => n === 1 || t1 === t0 ? (x0 + x1) / 2 : x0 + (xs[i] - t0) / (t1 - t0) * (x1 - x0);
  g.font = "12px system-ui, sans-serif"; g.textBaseline = "middle";
  if (band) {
    g.fillStyle = C.green; g.globalAlpha = 0.12;
    g.fillRect(x0, Y(band[1]), x1 - x0, Y(band[0]) - Y(band[1])); g.globalAlpha = 1;
  }
  for (let k = 0; k <= ticks; k++) {  // grid and y labels
    const v = lo + step * k, y = Y(v);
    g.strokeStyle = C.faint; g.lineWidth = 1; g.beginPath(); g.moveTo(x0, y); g.lineTo(x1, y); g.stroke();
    g.fillStyle = C.dim; g.textAlign = "right"; g.fillText(fmt(Math.round(v * 100) / 100), x0 - 6, y);
  }
  if (zero !== null) {
    g.strokeStyle = C.dim; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x0, Y(zero)); g.lineTo(x1, Y(zero)); g.stroke();
  }
  const labelEvery = Math.max(1, Math.ceil(n / 5));  // x labels, never on top of each other
  g.fillStyle = C.dim; g.textAlign = "center"; g.textBaseline = "alphabetic";
  let lastRight = -Infinity;
  for (let i = 0; i < n; i += labelEvery) {
    const label = shortDate(xs[i]), half = g.measureText(label).width / 2 + 2;
    const x = Math.min(Math.max(X(i), x0 + half), w - half);  // keep labels inside
    if (x - half < lastRight + 6) continue;  // dates close together (several rows in a few days): one label
    g.fillText(label, x, h - 6);
    lastRight = x + half;
  }
  for (const s of series) {
    const pts = s.values.map((v, i) => v === null || v === undefined ? null : [X(i), Y(v), v, !!(s.faint && s.faint[i])]);
    if (bars) {
      const bw = Math.max(4, (x1 - x0) / n * 0.6);
      g.fillStyle = s.colour;
      for (const p of pts) if (p) g.fillRect(p[0] - bw / 2, p[1], bw, Y(Math.max(lo, 0)) - p[1]);
      continue;
    }
    if (s.line) {
      g.strokeStyle = s.colour; g.lineWidth = 2.5; g.beginPath();
      let started = false;
      for (const p of pts) { if (!p || p[3]) continue; started ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]); started = true; }
      g.stroke();
    }
    for (const p of pts) {
      if (!p) continue;
      const colour = s.colourOf ? s.colourOf(p[2]) : s.colour;
      g.globalAlpha = p[3] ? 0.3 : 1;  // faint: a short row or a mis-read one, outside the trend line
      g.beginPath(); g.arc(p[0], p[1], s.hollow ? 4.5 : 5, 0, Math.PI * 2);
      if (s.hollow) { g.strokeStyle = colour; g.lineWidth = 2; g.stroke(); } else { g.fillStyle = colour; g.fill(); }
      g.globalAlpha = 1;
    }
  }
}

// Bests so far (session_views.overall_bests, after SmartRowBridge 2ae3c23): any stretch inside any
// row counts; not test efforts.
let bestIds = new Set();
// Each distance with its name on the tile and its page on rowinglevel.com (times by age and sex, from
// Concept2 rowers). The link carries nothing about the rower.
const BEST_TIMES = [["500", "500 M", "500m"], ["1000", "1 KM", "1000m"], ["2000", "2 KM", "2000m"],
  ["5000", "5 KM", "5000m"], ["6000", "6 KM", "6000m"], ["10000", "10 KM", "10000m"],
  ["21097", "HALF MARATHON", "half-marathon"], ["42195", "MARATHON", "marathon"]];
function renderBests(d) {
  const b = d.bests || {}, times = b.time_s || {}, power = b.power_w || {};
  const tile = (k, v, at, more = "") => `<div><div class="k">${k}</div><div class="v">${v}</div><div class="w">` +
    `${window.oarlinkLang.keep(new Date(at.started_at * 1000).toLocaleDateString(window.oarlinkLang.locale, { weekday: "short", day: "numeric", month: "short" }))}</div>${more}</div>`;
  const two = (n) => String(n).padStart(2, "0");
  const clock = (s) => {
    const r = s < 600 ? Math.round(s * 10) / 10 : Math.round(s), m = Math.floor(r / 60);
    if (r < 600) return `${m}:${(r % 60).toFixed(1).padStart(4, "0")}`;
    return m < 60 ? `${m}:${two(r % 60)}` : `${Math.floor(m / 60)}:${two(m % 60)}:${two(r % 60)}`;
  };
  const cells = [];
  bestIds = new Set();
  for (const [m, name, page] of BEST_TIMES) if (times[m]) {
    cells.push(tile(name, clock(times[m].value), times[m],
      `<a href="https://rowinglevel.com/rowing-times/${page}-times" target="_blank" rel="noopener noreferrer">compare</a>`));
    bestIds.add(times[m].id); }
  $("pBestsNote").hidden = !Object.keys(times).length;
  for (const s of ["60", "300", "1200"]) if (power[s]) {
    cells.push(tile(`${+s / 60} MIN POWER`, `${power[s].value} W`, power[s])); bestIds.add(power[s].id); }
  if (b.steadiness) cells.push(tile("STEADIEST EASY", Math.round(b.steadiness.value), b.steadiness));
  $("pBestsTile").hidden = !cells.length;
  $("pBestsLabel").innerHTML = (d.weeks ? "BESTS IN THIS PERIOD" : "BESTS SO FAR") +
    ` <span style="color:${C.dim};letter-spacing:0">· any stretch inside a row counts · not test efforts yet</span>`;
  $("pBests").innerHTML = cells.join("");
}

// The next workout from Claude's report (open point 12): its steps, and a button that puts it in the
// workouts folder, where it starts with the next stroke.
function workoutHtml(w) {
  if (!w || !w.steps || !w.steps.length) return "";
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const total = w.steps.reduce((a, s) => a + (s.minutes || 0), 0);
  const rows = w.steps.map((s) => `<li><b style="color:${ZONE_COLOURS[s.zone] || C.fg}">${s.minutes} min ${esc(s.zone)}</b>` +
    `${s.spm ? ` at ${s.spm}/min` : ""}${s.note ? ` · <span translate="no">${esc(s.note)}</span>` : ""}</li>`).join("");
  return `<h3><span translate="no">${esc(w.name)}</span> · ${total} min</h3><ul class="findings">${rows}</ul>` +
    `<p><button class="ready">Put ready for the next row</button> <span class="hint" id="readyMsg" role="status"></span></p>`;
}
async function putReady(button, sessionId) {
  button.disabled = true;
  try {
    const r = await fetch("/api/workout/ready", { method: "POST", headers: { "Content-Type": "application/json" },
                                                  body: JSON.stringify({ session: sessionId }) });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (!r.ok) throw new Error(data.error || r.statusText);
    $("readyMsg").textContent = "Ready: it starts with your next stroke.";
  } catch (e) {
    $("readyMsg").textContent = e.message;
    button.disabled = false;
  }
}

// Claude wrote this session's report for a page in another language (claude_report.py)
function otherLanguageHtml() {
  const lang = window.oarlinkLang.code;
  const name = lang === "en" ? "English" : window.oarlinkLanguages[lang];
  return `<p class="other-language">This report is in another language.<br>` +
    `<button class="again">Write it in ${name} (a few cents)</button> <span class="hint" id="againMsg" role="status"></span></p>`;
}
async function writeAgain(button, sessionId) {
  button.disabled = true;
  $("againMsg").textContent = "Claude is writing…";
  try {
    const r = await fetch("/api/session/report", { method: "POST", headers: { "Content-Type": "application/json" },
                                                   body: JSON.stringify({ session: sessionId }) });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (!r.ok) throw new Error(data.error || r.statusText);
    const now = await (await fetch(`/session/${sessionId}.json`, { cache: "no-store" })).json();
    if (reviewing && openSession && openSession.id === sessionId) {
      openSession = now;
      renderSession(openSession);
      $("ssClaudeTile").querySelector("[role=heading]").focus();
    }
  } catch (e) {
    if ($("againMsg")) $("againMsg").textContent = `It could not be written: ${e.message}`;
    button.disabled = false;
  }
}

// Time per power zone each week (open point 10): a bar per week, the zones in their colours, and the
// share of easy rowing beside it (Seiler: about 80 % easy is what endurance athletes do).
function renderZones(weeks) {
  const ZONES = ["Recovery", "Easy", "Moderate", "Challenging", "Max"];
  const rows = (weeks || []).filter((w) => w.power_zones_s && Object.keys(w.power_zones_s).length).slice(-8);
  $("pZonesTile").hidden = !rows.length;
  if (!rows.length) return;
  const most = Math.max(...rows.map((w) => ZONES.reduce((a, z) => a + (w.power_zones_s[z] || 0), 0)));
  $("pZones").innerHTML = rows.map((w) => {
    const total = ZONES.reduce((a, z) => a + (w.power_zones_s[z] || 0), 0);
    const easy = (w.power_zones_s.Recovery || 0) + (w.power_zones_s.Easy || 0);
    const parts = ZONES.filter((z) => w.power_zones_s[z]).map((z) =>
      `<i title="${z}: ${Math.round(w.power_zones_s[z] / 60)} min" style="width:${(w.power_zones_s[z] / most) * 100}%;background:${ZONE_COLOURS[z]}"></i>`).join("");
    const day = window.oarlinkLang.keep(new Date(`${w.week}T12:00:00`).toLocaleDateString(window.oarlinkLang.locale, { day: "numeric", month: "short" }));
    const said = ZONES.filter((z) => w.power_zones_s[z]).map((z) => `${z} ${Math.round(w.power_zones_s[z] / 60) || "under 1"} min`).join(", ");
    return `<button type="button" class="zrow" aria-expanded="false"><span class="zwk">${day}</span>` +
      `<span class="zbar" role="img" aria-label="${said}">${parts}</span>` +
      `<span class="zsum">${Math.round(total / 60)} min · ${total ? Math.round((easy / total) * 100) : 0}% easy</span></button>` +
      `<div class="zmins" hidden>${said}</div>`;
  }).join("") + `<div class="hint">Left to right: ${ZONES.map((z) => `<b style="color:${ZONE_COLOURS[z]}">${z}</b>`).join(" · ")}. ` +
    "Tap a week for its minutes per zone. " +
    "Endurance athletes row about 80 % easy (Seiler).</div>";
}

// A week's minutes per zone in words, on a tap (the bar alone tells the zones only by colour)
document.addEventListener("click", (e) => {
  const row = e.target.closest("#pZones .zrow");
  if (!row) return;
  const mins = row.nextElementSibling, open = row.getAttribute("aria-expanded") !== "true";
  row.setAttribute("aria-expanded", String(open));
  mins.hidden = !open;
});

// Getting fitter? And a proposal when your best rows have passed your FTP or maximum heart rate
// (fitness.py). "Not now" keeps it away on this device until the number is another one.
const tipKey = (p) => ["oarlink-tip", p.key, p.value].join("-");
const tipHidden = (p) => { try { return !!localStorage.getItem(tipKey(p)); } catch (e) { return false; } };
function renderFitness(d) {
  $("pFitTile").hidden = !d.fitter;
  if (d.fitter) {
    $("pFit").textContent = d.fitter.verdict;
    $("pFitLines").innerHTML = d.fitter.lines.map((x) => `<li>${esc(x)}</li>`).join("");
  }
  const tips = (d.proposals || []).filter((p) => !tipHidden(p));
  $("pTips").hidden = !tips.length;
  $("pTips").innerHTML = tips.map((p) => `<div class="tip" data-key="${esc(p.key)}" data-value="${+p.value}"><p>${esc(p.text)}</p>${p.note ? `<p>${esc(p.note)}</p>` : ""}<p>` +
    (p.button ? `<button type="button" class="accent use">${esc(p.button)}</button> ` : "") +
    `<button type="button" class="later">Not now</button> <span class="hint" role="status"></span></p></div>`).join("");
}
async function useTip(tip) {
  const say = tip.querySelector("[role=status]"), buttons = tip.querySelectorAll("button");
  buttons.forEach((b) => { b.disabled = true; });
  try {
    const r = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify({ coach: { [tip.dataset.key]: +tip.dataset.value } }) });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) return toLogin();
    if (!r.ok) throw new Error(data.error || r.statusText);
    say.textContent = "Saved";
  } catch (e) {
    say.textContent = e.message;
    buttons.forEach((b) => { b.disabled = false; });
  }
}
$("pTips").addEventListener("click", (e) => {
  const tip = e.target.closest(".tip");
  if (!tip) return;
  if (e.target.closest(".use")) return void useTip(tip);
  if (!e.target.closest(".later")) return;
  try { localStorage.setItem(tipKey(tip.dataset), "1"); } catch (err) { /* then it is back next time */ }
  tip.remove();
  $("pTips").hidden = !$("pTips").children.length;
});

function renderProgress(d) {
  renderFitness(d);
  renderZones(d.by_week);
  $("pFindings").innerHTML = (d.findings || []).map((f) => `<li>${esc(f)}</li>`).join("");
  const ss = d.sessions || [], xs = ss.map((p) => p.started_at);
  const hasHr = ss.some((p) => p.watts_per_beat);
  // Rows left out of the trend (sessions.in_trend): under 8 minutes, or a steady stretch that was mis-read.
  const inTrend = (p, key) => !p.brief && !(p.steady_odd && (key === "steady_power_w" || key === "watts_per_beat"));
  const of = (key, more = {}) => ({ values: ss.map((p) => p[key]), faint: ss.map((p) => !inTrend(p, key)), ...more });
  if (ss.some((p) => p.brief || p.steady_odd))
    $("pFindings").innerHTML += `<li style="color:${C.dim}">Faint dots in the charts: rows under 8 minutes, or a steady stretch that was ` +
                                `mis-read. They stay in the list but are left out of the trend lines and these sentences.</li>`;
  renderBests(d);
  /** @type {{ id: string, title: string, legend: string, opts: any }[]} */
  const charts = [
    { id: "cWeek", title: "DISTANCE PER WEEK", legend: "km rowed each week",
      opts: { xs: (d.by_week || []).map((w) => new Date(`${w.week}T12:00:00`).getTime() / 1000), bars: true,
              series: [{ values: (d.by_week || []).map((w) => Math.round(w.distance_m / 100) / 10), colour: C.green }],
              fmt: (v) => `${v}` } },
    { id: "cPower", title: "POWER", legend: `<b style="color:${C.green}">line</b>: steady · <b>dots</b>: intervals (W)`,
      opts: { xs, series: [of("steady_power_w", { colour: C.green, line: true }),
                           of("interval_power_w", { colour: C.fg })], fmt: (v) => `${Math.round(v)}` } },
    { id: "cFinish", title: "FINISH IN EFFORTS vs EASY",
      legend: "<b>filled</b>: efforts of 1:30 or more · <b>rings</b>: shorter · green band: within 5%",
      opts: { xs, band: [-5, 5], zero: 0, fmt: (v) => signed(Math.round(v), "%"),
              series: [of("finish_long", { colourOf: finishColour }),
                       of("finish_short", { colourOf: finishColour, hollow: true })] } },
  ];
  if (ss.some((p) => p.easy_length_cm)) charts.push(
    { id: "cEasyLen", title: "YOUR EASY STROKE · LENGTH", legend: "stroke length in Easy rowing 2-8 minutes into each row (cm)",
      opts: { xs, series: [of("easy_length_cm", { colour: C.blue, line: true })], fmt: (v) => `${Math.round(v)}` } },
    { id: "cEasyForce", title: "YOUR EASY STROKE · WHERE THE FORCE GOES",
      legend: `<b style="color:${C.blue}">force in the back half</b> (share of the stroke's force) · ` +
              `<b style="color:#a0a0a0">where the peak falls</b> (how far through the drive; lower = the legs drive sooner), ` +
              "Easy rowing 2-8 minutes in (%)",
      opts: { xs, series: [of("easy_back_pct", { colour: C.blue, line: true }), of("easy_peak_pct", { colour: "#a0a0a0", line: true })],
              fmt: (v) => `${Math.round(v)}` } });
  if (ss.filter((p) => p.easy_peak_n != null || p.effort_peak_n != null).length >= 2) charts.push(
    { id: "cPeak", title: "PEAK FORCE",
      legend: `<b style="color:${C.blue}">line</b>: Easy · <b>dots</b>: efforts · newtons, on the rower you used last; ` +
              "compare rows with the same resistance",
      opts: { xs, series: [of("easy_peak_n", { colour: C.blue, line: true }), of("effort_peak_n", { colour: C.fg })],
              fmt: (v) => `${Math.round(v)}` } });
  if (ss.filter((p) => p.easy_fullness_pct != null).length >= 2) charts.push(
    { id: "cFull", title: "YOUR STROKE · HOW FULL THE CURVE IS",
      legend: `<b style="color:${C.blue}">line</b>: Easy · <b>dots</b>: efforts · average force over the drive against the peak ` +
              "(100% a rectangle, 50% a triangle; a style, not a score)",
      opts: { xs, series: [of("easy_fullness_pct", { colour: C.blue, line: true }), of("effort_fullness_pct", { colour: C.fg })],
              fmt: (v) => `${Math.round(v)}%` } },
    { id: "cCatch", title: "YOUR STROKE · FORCE AT THE CATCH",
      legend: `<b style="color:${C.blue}">line</b>: Easy · <b>dots</b>: efforts · handle travel before the force reaches half its peak ` +
              "(cm; lower = the force comes on sooner)",
      opts: { xs, series: [of("easy_catch_cm", { colour: C.blue, line: true }), of("effort_catch_cm", { colour: C.fg })],
              fmt: (v) => `${Math.round(v)}` } });
  if (ss.filter((p) => p.easy_rise70_pct != null).length >= 2) charts.push(
    { id: "cRise70", title: "YOUR STROKE · REACHING 70% FORCE",
      legend: `<b style="color:${C.blue}">line</b>: Easy · <b>dots</b>: efforts · how far into the drive the force reaches 70% ` +
              "of its peak (% of the drive; lower = legs and body take the load sooner). After Kleshnev's A70",
      opts: { xs, series: [of("easy_rise70_pct", { colour: C.blue, line: true }), of("effort_rise70_pct", { colour: C.fg })],
              fmt: (v) => `${Math.round(v)}%` } });
  if (ss.filter((p) => p.easy_dips_pct != null).length >= 2) charts.push(
    { id: "cDips", title: "YOUR STROKE · HOW SMOOTH",
      legend: `<b style="color:${C.blue}">line</b>: Easy · <b>dots</b>: efforts · how far the force in the middle of the drive ` +
              "falls below a smooth line, stroke by stroke (% of the stroke's force; lower = smoother; Easy reads higher, as its force steps are coarser)",
      opts: { xs, series: [of("easy_dips_pct", { colour: C.blue, line: true }), of("effort_dips_pct", { colour: C.fg })],
              fmt: (v) => `${v.toFixed(1)}%` } });
  if (ss.filter((p) => p.rhythm_drive_s != null).length >= 2) charts.push(
    { id: "cParts", title: "YOUR EASY STROKE · PARTS (SEAT SENSOR)",
      legend: `<b style="color:${C.blue}">drive</b> · <b style="color:#a0a0a0">parked after the finish</b> (hands away, body over) · ` +
              `<b style="color:#606060">slide</b> (s)`,
      opts: { xs, series: [of("rhythm_drive_s", { colour: C.blue, line: true }),
                           of("rhythm_parked_s", { colour: "#a0a0a0", line: true }),
                           of("rhythm_slide_s", { colour: "#606060", line: true })],
              fmt: (v) => v.toFixed(1) } },
    { id: "cRatio", title: "YOUR EASY STROKE · RATIO (SEAT SENSOR)", legend: "recovery ÷ drive; line: about 1:2, the usual aim at low rates",
      opts: { xs, zero: 2, series: [of("rhythm_ratio", { colour: C.fg, line: true })],
              fmt: (v) => `1:${v.toFixed(1)}` } });
  if (ss.filter((p) => p.steadiness != null).length >= 2) charts.push(
    { id: "cSteady", title: "STEADINESS IN EASY ROWING (0-100)",
      legend: "100 minus the average change from one stroke's curve to the next (% of its peak); higher = steadier",
      opts: { xs, series: [of("steadiness", { colour: C.blue, line: true })], fmt: (v) => `${Math.round(v)}` } });
  if (hasHr) charts.push({ id: "cBeat", title: "WATTS PER HEARTBEAT (steady)",
    legend: "higher = more power for the same heart rate (aerobic fitness)",
    opts: { xs, series: [of("watts_per_beat", { colour: C.green, line: true })], fmt: (v) => v.toFixed(2) } });
  if (ss.filter((p) => p.hr_recovery != null).length >= 2) charts.push(
    { id: "cHrRec", title: "HEART RATE AFTER EFFORTS",
      legend: "how far heart rate falls in the minute after an effort (bpm, average of the row's efforts); higher = faster recovery",
      opts: { xs, series: [of("hr_recovery", { colour: C.red, line: true })], fmt: (v) => `${Math.round(v)}` } });
  $("pCharts").innerHTML = charts.map((c) =>
    `<div class="tile chart"><div class="label" role="heading" aria-level="2">${c.title}</div><canvas id="${c.id}"></canvas><div class="legend">${c.legend}</div></div>`).join("");
  for (const c of charts) drawChart($(c.id), c.opts);
  $("pList").innerHTML = ss.slice().reverse().map((p) =>
    `<div class="row" data-id="${p.id}"><span>${fmtWhen(p.started_at)}<div class="d">${fmtTime(p.rowing_s)} · ${p.intervals} interval${p.intervals === 1 ? "" : "s"}</div></span>
      <span>${fmtKm(p.distance_m)}${bestIds.has(p.id) ? ' <span class="newbest">best</span>' : ""}</span><span>${p.steady_power_w} W</span>
      <span style="color:${p.finish_long !== null ? finishColour(p.finish_long) : C.dim}">${p.finish_long !== null ? signed(p.finish_long, "%") : "–"}</span></div>`
  ).join("") || `<div class="hint">No sessions in this period.</div>`;
}

$("pRange").addEventListener("change", openProgressView);
$("pList").addEventListener("click", (e) => {
  const row = e.target.closest(".row");
  if (row) openSessionView(row.dataset.id);
});

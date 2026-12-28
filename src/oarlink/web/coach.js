// SPDX-License-Identifier: GPL-3.0-only
// Ported from SmartRowBridge's smartrow_bridge/web/index.html (GPL-3.0, commit 7053228): split into
// coach.html, coach.css and coach.js (Oarlink's page allows no inline script), without the Peloton
// classes view, with Oarlink's wording, and a Settings button to Oarlink's settings page.

"use strict";
// Mirrors smartrow_bridge/display/screens.py: same bands, cues and curve drawing.
const C = { bg: "#000", fg: "#f0f0f0", dim: "#878787", faint: "#464646", tile: "#1a1a1a",
            green: "#46cd5f", amber: "#f5af2d", red: "#eb4b41", gap: "#d7d7d7",
            blue: "#5aa5f0", drill: "#b48cf0" };
// The light theme's colours for what is drawn (theme.js picks the theme per device, 21 Dec 2026):
// the same roles, dark enough on a light tile.
const PALETTES = { dark: { ...C }, light: { bg: "#fff", fg: "#111", dim: "#595959", faint: "#c4c4c4", tile: "#f0f0f0",
  green: "#1e7d33", amber: "#9a5600", red: "#c62828", gap: "#444", blue: "#1f6fc5", drill: "#7448c4" } };
const usePalette = (theme) => Object.assign(C, PALETTES[theme] || PALETTES.dark);
usePalette(document.documentElement.dataset.theme);
window.addEventListener("oarlink-theme", (e) => {
  usePalette(e.detail);
  window.dispatchEvent(new Event("resize"));
  // after every listener (the zone colours too), the drawings in the new colours
  setTimeout(() => { if (typeof state !== "undefined" && state) render(); }, 0);
});  // drill: the drill stretches of a class on its skyline  // blue: the force curve during steady rowing (no cue; steady is the reference)
const GOOD_PCT = -5, OK_PCT = -12, METER_MIN = -30, METER_MAX = 15, FORCE_HALF = 12;
// The bridge writes its status after each stroke (and once a second): four looks a second show a new
// stroke within a quarter of a second, without redrawing when nothing changed.
const STALE_S = 5, RECALL_S = 20, POLL_MS = 250, POLL_TIMEOUT_MS = 3000;
// Two words: what to do, and the part of the stroke; never a muscle (see coach.py).
if (!CanvasRenderingContext2D.prototype.roundRect) {  // Safari before 16.4, older WebViews
  CanvasRenderingContext2D.prototype.roundRect = function (x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    this.moveTo(x + r, y); this.arcTo(x + w, y, x + w, y + h, r); this.arcTo(x + w, y + h, x, y + h, r);
    this.arcTo(x, y + h, x, y, r); this.arcTo(x, y, x + w, y, r); this.closePath();
  };
}
// The colours are looked up at each use: the theme can change while the page is open.
const CUES = { get finish() { return ["STRONGER FINISH", C.amber]; }, get legs() { return ["EARLIER PUSH", C.amber]; },
               get length() { return ["LONGER STROKES", C.amber]; }, get transition() { return ["BETTER TRANSITION", C.amber]; },
               get good() { return ["LOOKS GOOD", C.green]; },
               quiet: ["…", null] };  // STRONGER FINISH had its turn; the finish still fades, so not LOOKS GOOD
const RATING = { get good() { return C.green; }, get ok() { return C.amber; }, get short() { return C.red; } };

const $ = (id) => document.getElementById(id);
let state = null, stateAt = 0, recallUntil = 0, closedIndex = null, failures = 0;
let reviewing = false, sessionList = [], openSession = null, seenSession = null;
let afterDone = null;  // the session whose summary Done opened by itself
try { seenSession = localStorage.getItem("seenSession"); } catch (e) { /* storage off: fine */ }

function finishColour(pct) {
  if (pct === null || pct === undefined) return C.dim;
  return pct >= GOOD_PCT ? C.green : pct >= OK_PCT ? C.amber : C.red;
}
const meterPos = (p) => (Math.max(METER_MIN, Math.min(METER_MAX, p)) - METER_MIN) / (METER_MAX - METER_MIN) * 100;
const fmtPace = (s) => s > 0 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "–";
function fmtTime(s) {
  s = Math.max(0, Math.round(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${r}` : `${m}:${r}`;
}
const signed = (n, unit = "") => `${n > 0 ? "+" : n < 0 ? "−" : "±"}${Math.abs(n)}${unit}`;

function show(id) {
  for (const s of document.querySelectorAll("main section")) s.classList.toggle("on", s.id === id);
}

// ------------------------------------------------------------------ curve

let scratchCanvas = null;
// One stroke to scale, as on the screen (display/screens.py _rhythm_bar): the drive (blue) then the
// recovery (grey), a tick where the drive would end at the aim (1:2), and the figures at the right.
// As display/screens.py phase_segments: the stroke's parts with the seat sensor, catch to catch.
const PHASE_COLOURS = { slack: "#285282", get legs() { return C.blue; }, body: "#a0d2fa", parked: "#787878", slide: "#343434", get early() { return C.amber; } };
// What you do in each part, and a shorter word where that has no room. "Still" (the seat's word) read as
// nonsense between body and slide (25 Dec 2026).
const PHASE_NAMES = { slack: ["slack"], legs: ["legs"], body: ["body + arms", "body"], parked: ["hands away", "away"],
                      slide: ["slide"], early: ["early"] };
const PHASE_TEXT = { slack: "#fff", get legs() { return C.bg; }, body: "#000", parked: "#000", slide: "#fff", get early() { return C.bg; } };
function phaseSegments(rhythm) {
  const ph = rhythm.phases || {}, drive = rhythm.drive_s, recovery = rhythm.recovery_s;
  let { legs, body, parked, slide, load } = ph;
  if (!legs || body == null || parked == null || !slide) return null;
  const total = drive + recovery;
  body = Math.max(0, body);
  const kd = legs + body > 0 ? drive / (legs + body) : 1, kr = parked + slide > 0 ? recovery / (Math.max(0, parked) + slide) : 1;
  const legsS = legs * kd, bodyS = body * kd, parkedS = Math.max(0, parked) * kr, slideS = slide * kr, out = [];
  if (load != null && load <= 0) {  // as rhythm.EARLY_LOAD_S
    const early = Math.min(0.15 * legsS, -load);
    out.push(["early", early / total], ["legs", (legsS - early) / total]);
  } else if (load && load > 0) {
    const slack = Math.min(load * kd, legsS);
    out.push(["slack", slack / total], ["legs", (legsS - slack) / total]);
  } else out.push(["legs", legsS / total]);
  return out.concat([["body", bodyS / total], ["parked", parkedS / total], ["slide", slideS / total]]);
}
function plotRhythm(g, x, y, w, h, rhythm) {
  const { drive_s: drive, recovery_s: recovery } = rhythm, r = Math.min(6, h / 2);
  g.fillStyle = C.tile; g.beginPath(); g.roundRect(x, y, w, h, r); g.fill();
  const segs = phaseSegments(rhythm);
  if (segs) {
    g.save(); g.beginPath(); g.roundRect(x, y, w, h, r); g.clip();
    let at = x;
    const words = segs ? `${drive.toFixed(1)} s · 1:${rhythm.ratio.toFixed(1)}` : "";
    g.font = `${Math.round(h * 0.55)}px system-ui, sans-serif`;
    const roomRight = x + w - 16 - g.measureText(words).width;  // the numbers sit at the right end
    for (const [part, share] of segs) {  // a 1-pixel gap between parts
      g.fillStyle = PHASE_COLOURS[part]; g.fillRect(at, y, Math.max(0, w * share - 1), h);
      // WCAG 1.4.1: each part named where it has room, not told only by its shade (21 Dec 2026)
      const name = PHASE_NAMES[part].find((n) => {
        const tw = g.measureText(n).width;
        return tw + 10 < w * share && at + tw + 6 < roomRight;
      });
      if (name) {
        g.fillStyle = PHASE_TEXT[part]; g.textAlign = "left"; g.textBaseline = "middle";
        g.fillText(name, at + 5, y + h / 2 + 1);
      }
      at += w * share;
    }
    g.restore();
  } else {  // timed by the pulley alone: two parts, named too
    const dw = w * drive / (drive + recovery);
    g.fillStyle = C.blue; g.beginPath(); g.roundRect(x, y, dw, h, r); g.fill();
    g.font = `${Math.round(h * 0.55)}px system-ui, sans-serif`; g.textAlign = "left"; g.textBaseline = "middle";
    if (g.measureText("drive").width + 10 < dw) { g.fillStyle = C.bg; g.fillText("drive", x + 5, y + h / 2 + 1); }
    if (dw + g.measureText("recovery").width * 2.6 < w) { g.fillStyle = C.fg; g.fillText("recovery", x + dw + 5, y + h / 2 + 1); }
  }
  const aim = x + w / (1 + (rhythm.aim ?? 2));
  // Above and below the words, not through them; its dark edge shows it on the light parts
  const notch = Math.max(4, h * 0.2);
  for (const [colour, width] of [[C.bg, 5], [C.fg, 2.5]]) {
    g.strokeStyle = colour; g.lineWidth = width; g.beginPath();
    g.moveTo(aim, y - 2); g.lineTo(aim, y + notch); g.moveTo(aim, y + h - notch); g.lineTo(aim, y + h + 2); g.stroke();
  }
  g.font = `${Math.round(h * 0.62)}px system-ui, sans-serif`; g.fillStyle = segs ? PHASE_TEXT.slide : C.dim; g.textAlign = "right";
  g.textBaseline = "middle";
  g.fillText(`${drive.toFixed(1)} s · 1:${rhythm.ratio.toFixed(1)}`, x + w - 8, y + h / 2 + 1);
}
// The seat's technique, live (technique.py): each measure against its target, coloured by grade.
// role="img": a plain div can't carry a name, so "off target" was never read out (23 Dec 2026).
const TECH = [["rhythm", "RHYTHM", "%", "<"], ["legs_stopped", "LEGS STOPPED", "%", ">"], ["style", "STYLE", "%", "<"],
              ["legs_rhythm", "LEGS RHYTHM", "%", "<"], ["legs_speed", "LEGS M/S", "", ">"]];
const techWhole = (tech) => !!tech && TECH.every(([k]) => tech.measures[k]);
function techTiles(tech, known = true) {
  return TECH.filter(([k]) => tech.measures[k]).map(([k, name, unit, sign]) => {
    const t = tech.measures[k];
    if (!known) {  // not measured lately: the tile keeps its place
      return `<div role="img" aria-label="${name}: not measured now"><b>–</b>${name} <span class="aim">${sign}${t.target}</span></div>`;
    }
    // WCAG 1.4.1: the grade as a sign too, not only the colour of the edge (21 Dec 2026)
    const mark = { good: "\u2713", near: "~", off: "\u2717" }[t.grade] || "";
    const said = { good: "on target", near: "near the target", off: "off target" }[t.grade] || "";
    return `<div class="${t.grade}" role="img" aria-label="${name}: ${t.value}${unit}, aim ${sign}${t.target}, ${said}">` +
      `<b>${t.value}${unit} <span class="mark" aria-hidden="true">${mark}</span></b>${name} <span class="aim">${sign}${t.target}</span></div>`;
  }).join("");
}

// The rhythm bar and the technique tiles keep their places (23 Dec 2026, David: they came and went, and
// the screen jumped with them). They come once, together and complete; then they stay until the row is
// over. A stroke that wasn't measured leaves the last values, dimmed after a while and then a dash.
const SEAT_FRESH_MS = 9000, SEAT_KEEP_MS = 30000;
let seatShown = { on: false };
// A phone on the handle gives the bar to a rower that doesn't time its own strokes, coach or not.
function seatParts(coach, going, phone = null, now = performance.now()) {
  if (!going || (!coach && !phone && !seatShown.on)) { seatShown = { on: false }; return seatShown; }
  coach = coach || {};
  const s = seatShown, sensor = coach.seat_sensor || !!coach.technique || !!s.tech;
  if (coach.rhythm) s.own = true;  // never the two by turns
  const r = coach.rhythm || (s.own ? null : phone);
  if (r && (r.source === "seat" ? phaseSegments(r) : !sensor)) { s.rhythm = r; s.rAt = now; }
  if (techWhole(coach.technique)) { s.tech = coach.technique; s.tAt = now; }
  s.on = s.on || (!!s.rhythm && (!!s.tech || !sensor));
  const age = (at) => now - at < SEAT_FRESH_MS ? "" : now - at < SEAT_KEEP_MS ? "held" : "gone";
  s.rState = age(s.rAt);
  s.tState = age(s.tAt);
  return s;
}

// WCAG 1.1.1 (21 Dec 2026): each chart says in words what it shows, for a screen reader. Only the
// label changes, no live region: it is read when the rower moves to it, not at every stroke.
// A canvas emptied for a new drawing: its size is set only when it changes, as that alters the page.
function cleared(canvas, w, h) {
  const g = canvas.getContext("2d");
  if (g.reset && canvas.width === Math.floor(w) && canvas.height === Math.floor(h)) g.reset();
  else { canvas.width = w; canvas.height = h; }
  return g;
}
function describe(canvas, words) {
  const text = tr(words);
  if (canvas.getAttribute("role") !== "img") canvas.setAttribute("role", "img");
  if (canvas.getAttribute("aria-label") !== text) canvas.setAttribute("aria-label", text);
}
function peakAt(curve) {
  if (!curve || curve.length < 2) return null;
  let at = 0;
  curve.forEach((v, i) => { if (v > curve[at]) at = i; });
  return Math.round((100 * at) / (curve.length - 1));
}
function curveWords(curve, steady) {
  const p = peakAt(curve), s = peakAt(steady);
  if (p === null) return s === null ? "Force curve: no stroke yet" : `Your Easy stroke from last time: peak force at ${s}% of the drive`;
  return `Force curve of the stroke: peak force at ${p}% of the drive` + (s === null ? "" : `; your Easy stroke peaks at ${s}%`);
}

function drawNoRhythm(canvas) {
  describe(canvas, "Rhythm: not measured now");
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const g = cleared(canvas, w * dpr, h * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.fillStyle = C.tile; g.beginPath(); g.roundRect(0, 2, w, h - 4, Math.min(6, h / 2 - 2)); g.fill();
  g.font = `${Math.round((h - 4) * 0.55)}px system-ui, sans-serif`; g.fillStyle = C.dim; g.textBaseline = "middle";
  g.fillText("rhythm –", 8, h / 2 + 1);
}
function drawRhythm(canvas, rhythm) {
  describe(canvas, `Rhythm: drive ${rhythm.drive_s.toFixed(1)} s, recovery ${rhythm.recovery_s.toFixed(1)} s, ` +
    `ratio 1 to ${rhythm.ratio.toFixed(1)}, aim 1 to ${(rhythm.aim ?? 2).toFixed(1)}`);
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const g = cleared(canvas, w * dpr, h * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  plotRhythm(g, 0, 2, w, h - 4, rhythm);
}

function drawCurve(canvas, curve, steady, colour, gapHalf = "back", labels = true, stall = null, grid = false) {
  describe(canvas, curveWords(curve, steady));
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const g = cleared(canvas, w * dpr, h * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  plotCurve(g, 0, 0, w, h, curve, steady, colour, gapHalf, labels, 1, stall, grid);
}
// The curve tile before there is a curve (UX review U5, 21 Dec 2026: it stayed an empty box through the
// warm-up): the Easy shape it will be held against, when there is one (last session's), and a line
// saying what comes there.
function drawWaiting(canvas, steady, rowing, waiting) {
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const g = cleared(canvas, w * dpr, h * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const has = steady && steady.length;
  if (has) {
    g.save();
    g.globalAlpha = 0.5;
    plotCurve(g, 0, 0, w, h, [], steady, C.dim, "both", false, 1, null, false);
    g.restore();
  }
  const noCurve = waiting && /force curve/i.test(waiting) && !/warming/i.test(waiting);
  const text = noCurve ? "This rower sends no force curve"
    : has ? (rowing ? "Your Easy stroke from last time: yours comes over it" : "Your Easy stroke from last time")
    : rowing ? "Your stroke shows here after a few strokes" : "Your stroke shows here once you row";
  describe(canvas, has ? `${text} (its peak force at ${peakAt(steady)}% of the drive)` : text);
  g.fillStyle = C.dim;
  const size = Math.max(14, Math.min(26, h / 9));
  g.font = `${size}px system-ui, sans-serif`;
  g.textAlign = "center";
  g.textBaseline = "middle";
  // Whole words on as many lines as it needs, never squeezed (a phone, 21 Dec 2026)
  const lines = [];
  for (const word of tr(text).split(" ")) {
    const last = lines.length ? lines[lines.length - 1] : null;
    if (last !== null && g.measureText(last + " " + word).width <= w - 24) lines[lines.length - 1] = last + " " + word;
    else lines.push(word);
  }
  const step = size * 1.25, bottom = has ? h - 22 : h / 2 + ((lines.length - 1) * step) / 2;
  lines.forEach((line, i) => g.fillText(window.oarlinkLang.keep(line), w / 2, bottom - (lines.length - 1 - i) * step));  // under the shape
}

// The live curves' force scale (the coach's force_scale: fixed for the row, from the last session's Easy
// stroke, stepping up by thirds only for a stroke above it): faint lines at each third, no numbers.
const forceScale = (st) => (st && st.coach && st.coach.force_scale) || { top: 1000, ceiling: 1000 };

// The effort's curve (filled) over the steady shape (grey line, scaled to the same total
// force), with the force missing against steady filled in the half that matters.
function plotCurve(g, bx, by, w, h, curve, steady, colour, gapHalf = "back", labels = true, scale = 1, stall = null, grid = false) {
  curve = curve || []; steady = steady || [];
  const sumC = curve.reduce((a, b) => a + b, 0), sumS = steady.reduce((a, b) => a + b, 0);
  if (sumC && sumS) steady = steady.map((v) => v * sumC / sumS);  // compare shape, not size
  const x0 = bx + 14 * scale, x1 = bx + w - 14 * scale;
  const y0 = by + (labels ? 26 : 8) * scale, y1 = by + h - (labels ? 22 : 6) * scale;
  const peak = Math.max(1, ...curve, ...steady);
  const top = grid ? Math.max(grid.top, peak) : peak;  // grid: a force scale {top, ceiling}
  if (grid) {  // faint lines at each third of the ceiling, no numbers
    g.save();
    g.strokeStyle = "rgba(255,255,255,0.10)"; g.lineWidth = 1;
    for (let v = grid.ceiling / 3; v < top - 1; v += grid.ceiling / 3) {
      const y = Math.round(y1 - (y1 - y0) * v / top) + 0.5;
      g.beginPath(); g.moveTo(x0, y); g.lineTo(x1, y); g.stroke();
    }
    g.restore();
  }
  // A curve starts at 0. The pulley sends that 0 itself; another in front drew a flat stretch before
  // every stroke (25 Dec 2026).
  const lead = (curve.length ? curve : steady)[0] > 0 ? 1 : 0;
  const pts = (vals) => (lead ? [0, ...vals] : vals).map((v, i, a) => [x0 + i * (x1 - x0) / (a.length - 1), y1 - (y1 - y0) * v / top]);
  // Half-way along the steady drive (samples are spaced by distance; as coach.drive_end), after the leading 0 if there is one.
  const ref = steady.length ? steady : curve, topRef = Math.max(1, ...ref);
  let end = ref.length - 1;
  while (end > 0 && !(ref[end] > 0.05 * topRef)) end--;
  const mid = x0 + (x1 - x0) * (end / 2 + lead) / ((curve.length || steady.length || 24) - 1 + lead);
  const line = (p, col, width) => {
    g.beginPath(); p.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y));
    g.strokeStyle = col; g.lineWidth = width; g.lineJoin = "round"; g.stroke();
  };
  const area = (p) => { g.beginPath(); g.moveTo(p[0][0], y1); p.forEach(([x, y]) => g.lineTo(x, y));
                        g.lineTo(p[p.length - 1][0], y1); g.closePath(); };
  const pc = curve.length ? pts(curve) : null;
  if (pc && steady.length) {
    // The steady area minus the effort's area, clipped to that half: one shape, no seams.
    // Drawn on a scratch canvas so cutting it out leaves whatever is underneath alone.
    const sc = scratchCanvas || (scratchCanvas = document.createElement("canvas"));  // one, reused: phones cap canvas memory
    sc.width = g.canvas.width; sc.height = g.canvas.height;  // also clears it
    const s2 = sc.getContext("2d");
    s2.setTransform(1, 0, 0, 1, 0, 0);
    const t = g.getTransform();
    s2.setTransform(t);
    const edge = Math.round(mid * t.a + t.e) / t.a - t.e / t.a;  // on a whole device pixel: no hairline
    s2.beginPath();
    if (gapHalf !== "both") {  // "both": the force missing anywhere along the drive
      if (gapHalf === "back") s2.rect(edge, by, bx + w - edge, h); else s2.rect(bx, by, edge - bx, h);
      s2.clip();
    }
    const area2 = (p) => { s2.beginPath(); s2.moveTo(p[0][0], y1); p.forEach(([x, y]) => s2.lineTo(x, y));
                           s2.lineTo(p[p.length - 1][0], y1); s2.closePath(); };
    area2(pts(steady)); s2.fillStyle = C.gap; s2.fill();
    s2.globalCompositeOperation = "destination-out"; area2(pc); s2.fill();
    g.save(); g.setTransform(1, 0, 0, 1, 0, 0); g.drawImage(sc, 0, 0); g.restore();
  }
  if (pc) { area(pc); g.globalAlpha = .35; g.fillStyle = colour; g.fill(); g.globalAlpha = 1; }
  if (pc) line(pc, colour, 3 * scale);
  if (steady.length) line(pts(steady), C.dim, 2 * scale);
  if (pc && stall && stall.sample >= 0 && stall.sample < curve.length - 1) {
    // BETTER TRANSITION (as screens.py): the stretch after the peak where the fall stalls, drawn over
    // in white (this stroke's; grey where the recent strokes stalled when this one didn't), labelled.
    const k = stall.sample + lead;
    const until = Math.min(Math.max(stall.until ?? stall.sample + 1, stall.sample + 1), curve.length - 1) + lead;
    const mark = stall.now ? C.fg : C.dim, seg = pc.slice(k, until + 1);
    line(seg, mark, 6 * scale);
    const cx = (seg[0][0] + seg[seg.length - 1][0]) / 2, cy = Math.min(seg[0][1], seg[seg.length - 1][1]);
    g.font = `bold ${13 * scale}px system-ui, sans-serif`; g.fillStyle = mark;
    g.textAlign = "center"; g.textBaseline = "alphabetic"; g.fillText("stall", cx, cy - 10 * scale);
  }
  if (!labels) return;
  g.font = `${12 * scale}px system-ui, sans-serif`; g.fillStyle = C.dim; g.textBaseline = "alphabetic";
  if (steady.length) { g.textAlign = "right"; g.fillText("Easy shape", x1, by + 16 * scale); }
  if (pc) {
    g.strokeStyle = C.faint; g.setLineDash([3 * scale, 5 * scale]); g.lineWidth = scale;
    g.beginPath(); g.moveTo(mid, y0); g.lineTo(mid, y1); g.stroke(); g.setLineDash([]);
  }
}

// ------------------------------------------------------------------ views

// An interval's colour (older saved sessions: by their finish rating): green, or amber when its
// shape or length passed a cue's threshold (coach.balance(), length_balance()).
// Exports from newer SmartRow devices have no stroke length; curves cut off at the end leave the finish unread.
const lengthKnown = (i) => i.length_known !== false && (i.length_cm ?? 0) > 0;
// A rower without stroke length, or one whose force has no unit (force_relative), such as the SkillRow.
const lengthText = (i) => lengthKnown(i) ? `${Math.round(i.length_cm)} cm` : "\u2013";
const peakText = (i) => i.peak_n != null ? `${i.peak_n} N` : `${i.peak_at_pct ?? "\u2013"}%`;  // then: where it falls
const forceTitle = (s, rest) => `FORCE${s.force_relative ? "" : " (N)"}${rest}`;
const finishText = (i) => i.rating === "unknown" ? "\u2013" : signed(i.finish_pct, "%");

function shapeColour(i) {
  if (i.rating === "unknown") return C.dim;
  if (i.balance === null || i.balance === undefined) return i.legs_late ? C.amber : (RATING[i.rating] || C.fg);
  return Math.abs(i.balance) >= 1 || (i.length_balance ?? 0) <= -1 ? C.amber : C.green;
}
// The summary's SHAPE tile: a small block for the interval, slid against one for steady
// (as display/screens.py _mini_shape).
const BAR_RANGE = 2, STEADY_SHARE = 0.5, SHIFT_PER_UNIT = 0.25;
function trioGeometry(balance) {  // in % of the width
  const w = STEADY_SHARE * 100, left = 50 - w / 2;
  return { steady: [left, w], force: [left + Math.max(-BAR_RANGE, Math.min(BAR_RANGE, balance)) * SHIFT_PER_UNIT * w, w] };
}

// A clock on the live page runs on this device between two answers of the Pi: drawn only when one came
// in, a second took 0.75 to 1.25 s (24 Dec 2026, David). Whole seconds, as a clock shows them; a late
// answer never sets it back. `dir` -1: it counts down.
const clocks = {};
let readAt = 0;  // when the last answer came in
function clockS(key, value, runs, dir = 1) {
  const age = runs ? Math.min(2.5, Math.max(0, performance.now() / 1000 - readAt)) : 0;
  let s = dir > 0 ? Math.floor(value + age + 0.001) : Math.max(0, Math.ceil(value - age - 0.001));
  const was = clocks[key.what];
  if (runs && was && was.key === key.id && s === was.s - dir) s = was.s;
  clocks[key.what] = { key: key.id, s };
  return s;
}
const effortS = (e) => clockS({ what: "effort", id: e.index }, e.elapsed_s, true);
// Any of the clocks on the page a second further since it was drawn?
let clocksDrawn = "";
function clocksNow(st) {
  const c = st.coach, e = c && c.live, w = c && c.workout && c.workout.state === "running" ? c.workout : null;
  return [withSession(st).elapsed_s, e ? effortS(e) : "", w ? wkLeft(w) : ""].join("|");
}

// The numbers with the session's own time and metres (status.session), not the rower's totals since it
// connected: those kept counting after Done, and before the first stroke (19 Dec 2026). With nothing
// recorded (no session status at all) the rower's totals; between sessions 0.
function withSession(st) {
  const m = (st && st.metrics) || {}, s = st && st.session;
  if (!s) return m;
  // the strokes too: the rower keeps counting after Done ("109 strokes" beside 0:00, 22 Dec 2026)
  return s.session ? { ...m, elapsed_s: clockS({ what: "session", id: s.session }, s.elapsed_s ?? 0, !!st.rowing), distance_m: s.distance_m ?? 0, stroke_count: s.strokes ?? m.stroke_count }
    : { ...m, elapsed_s: 0, distance_m: 0, stroke_count: 0 };
}

// The curve's heading, the same on every view and display: the session time first, then what the curve is.
// Session time and metres rowed, as the curve's heading starts on every view and display.
const sessionText = (m) => [m.elapsed_s ? `⏱ ${fmtTime(m.elapsed_s)}` : "",
                            m.distance_m ? `${Math.round(m.distance_m).toLocaleString("en-US")} m` : ""].filter(Boolean).join("  ·  ");

function curveHead(id, m, rest) {
  const lead = sessionText(m);
  putHtml($(id), (lead ? `<span class="t">${esc(lead)}</span>` : "") + esc(rest || ""));
}

function renderSummary(last) {
  show("summary");
  const legs = !!last.legs_late;
  const bal = last.balance;
  const hasBal = bal !== null && bal !== undefined;  // sessions saved before the shape bar: the finish figure
  const colour = shapeColour(last);
  put($("sTitle"), (last.intensity ? `${last.intensity.toUpperCase()} · ` : "") + `INTERVAL ${last.index}`);
  put($("sHead"), `${fmtTime(last.duration_s)} · ${last.power_w} W`);
  put($("sFinishLabel"), hasBal ? "SHAPE" : "FINISH");
  put($("sFinish"), hasBal ? (bal >= 1 ? "LATE" : bal <= -1 ? "FADED" : "GOOD") : signed(last.finish_pct, "%"));
  $("sFinish").style.color = colour;
  putClass($("sMini"), hasBal ? "mini trio" : "mini");
  $("sMini").style.height = hasBal ? "14px" : "";
  if (hasBal) {  // a small version of the force and steady blocks
    const g = trioGeometry(bal);
    putHtml($("sMini"), `<div class="row" style="top:0;height:45%"><div class="blk" style="left:${g.force[0]}%;width:${g.force[1]}%;background:${colour}"></div></div>` +
      `<div class="row" style="top:55%;height:45%"><div class="blk" style="left:${g.steady[0]}%;width:${g.steady[1]}%;background:var(--faint)"></div></div>`);
  } else putHtml($("sMini"), "");
  put($("sLength"), lengthText(last));
  put($("sPeak"), peakText(last));
  const note = $("sNote");
  put(note, legs ? `LATE PUSH · peak ${last.peak_at_pct ?? "–"}%, Easy ${last.steady_peak_at_pct ?? "–"}%`
    : hasBal && bal <= -1 ? `FINISH ${signed(last.finish_pct, "%")} vs Easy` : `${lengthKnown(last) ? `${signed(Math.round(last.length_delta_cm), " cm")} vs Easy · ` : ""}${last.strokes} strokes · ${last.stroke_rate_spm} spm`);
  putClass(note, legs || (hasBal && bal <= -1) ? "note warn" : "note");
  drawCurve($("sCurve"), last.curve, last.steady_curve, colour, "both");
}

// The live stroke rate: the coach's average of the last 3 strokes, to a tenth (the pulley's own rate
// without the coach). Shown as SmartRow does: the tenth smaller and raised.
function rateValue(st) {
  const c = st && st.coach, m = withSession(st);
  const v = c && c.rate_spm != null ? c.rate_spm : m.stroke_rate_spm;
  return v ? Math.round(v * 10) / 10 : 0;
}
const rateParts = (v) => { const [w, d] = v.toFixed(1).split("."); return [w, d]; };
const rateHtml = (v) => { const [w, d] = rateParts(v); return `${w}<span class="dec">${window.oarlinkLang.decimal}${d}</span>`; };

// One screen for all of a row (13 Dec 2026, from the UX review): the four numbers keep their places
// whether you row Easy, an effort or a workout's step; the banner says which, the time tile counts
// what matters then, and the effort's curve and cue take the curve's place. The effort's intensity in
// the banner never steps down while you tire (MAX stays MAX until the effort ends).
const INTENSITY_RANK = { Moderate: 1, Challenging: 2, Max: 3 };
const peakIntensity = new Map();  // effort index -> its highest intensity so far
function effortName(live) {
  const now = live.intensity || "", had = peakIntensity.get(live.index);
  if (!had || (INTENSITY_RANK[now] || 0) > (INTENSITY_RANK[had] || 0)) peakIntensity.set(live.index, now);
  return peakIntensity.get(live.index);
}

function renderRowing(st) {
  show("rowing");
  const m = withSession(st), rowing = !!st.rowing, live = (v) => rowing ? v : "–";
  const set = (id, v) => { put($(id), v); $(id).classList.toggle("idle", v === "–"); };
  const coach = st.coach;
  const effort = coach && coach.live;
  const wkr = coach && coach.workout && coach.workout.state === "running" ? coach.workout : null;
  const recovery = coach && !effort && coach.intensity === "Recovery";
  // No row going on (before the first stroke, or after Done): ready, not "warming up"
  const ready = !rowing && !!st.session && !st.session.session;
  const curve = !ready && coach && ((effort && (effort.stroke_curve || effort.curve)) || (coach.stroke_curve && coach.stroke_curve.length ? coach.stroke_curve : null));

  // The banner: what you are rowing now (a workout's step has its own bar above instead).
  const banner = $("rBanner");
  const cueOn = !!coach && cuesOn && !ready;  // the coach's cue sits in the banner (24 Dec 2026, David): more room for the curve
  hide(banner, (!coach && !ready) || (!!wkr && !cueOn));
  hide($("rState"), !!wkr);
  hide($("rStateSub"), !!wkr);
  if (wkr) banner.style.borderLeftColor = C.dim;
  hide($("rLast"), !ready || !freshSession());
  if ((coach || ready) && !wkr) {
    let text, sub = "", colour;
    if (ready) {
      text = "READY"; colour = C.green; sub = "row to start";
    } else if (effort) {
      const name = effortName(effort);
      text = `INTERVAL ${effort.index}${name ? ` · ${name.toUpperCase()}` : ""}`;
      colour = ZONE_COLOURS[name] || C.amber;
      sub = effort.avg_power_w ? `average ${effort.avg_power_w} W` : "";  // no more: the cue sits beside it
    } else if (recovery) {
      text = "RECOVERY"; colour = ZONE_COLOURS.Recovery;
    } else if (!curve || coach.mode === "warmup") {
      text = "WARMING UP"; colour = C.dim;
      sub = "row easy: the coach learns your Easy stroke";
    } else {
      text = "EASY"; colour = ZONE_COLOURS.Easy;
      sub = coach.intervals ? `${coach.intervals} interval${coach.intervals === 1 ? "" : "s"} so far` : "row harder for an interval";
    }
    put($("rState"), text);
    $("rState").style.color = colour;
    put($("rStateSub"), sub);
    banner.style.borderLeftColor = colour;
  }

  // Watts: in their zone's colour; in a workout's step, green on target and amber off it.
  const watts = wkr && wkr.power_w != null ? wkr.power_w : m.power_w ?? 0;
  const pw = rowing ? powerNow(st, watts) : null;
  set("rWatts", live(String(watts)));
  let wattsColour = pw ? pw.colour : "", wattsSub = pw && pw.name ? pw.name : "";
  if (wkr && wkr.target_w != null) {
    const lo = wkr.low_w ?? wkr.target_w, hi = wkr.high_w ?? wkr.target_w;
    const slack = Math.max(5, Math.round(wkr.target_w * 0.05));
    const off = watts < lo - slack ? watts - lo : watts > hi + slack ? watts - hi : 0;
    if (rowing) wattsColour = off ? C.amber : C.green;
    wattsSub = rowing ? (off ? `${signed(off)} W off target` : "on target") : "";  // the target is in the bar above
  }
  $("rWatts").style.color = wattsColour;
  put($("rWattsSub"), wattsSub);

  if (rowing) { putHtml($("rSpm"), rateHtml(rateValue(st))); $("rSpm").classList.toggle("idle", false); }
  else set("rSpm", "–");
  const aim = wkr && wkRate(wkr);
  put($("rSpmSub"), aim ? `aim ${aim}` : "");
  $("rSpmSub").style.color = rowing && wkr && wkr.spm_on && wkr.spm_on !== "on" ? C.amber : "";

  set("rPace", live(fmtPace(m.pace_s_per_500m ?? 0)));
  put($("rPaceSub"), "");

  // Time: the step's time left, the effort's time, or the session's; the session underneath.
  const session = `${fmtTime(m.elapsed_s)} · ${(m.distance_m ?? 0).toLocaleString("en-US")} m`;
  if (wkr) {
    put($("rTimeLabel"), "LEFT IN STEP"); set("rTime", wkLeft(wkr)); put($("rDist"), session);
  } else if (effort) {
    put($("rTimeLabel"), "INTERVAL TIME"); set("rTime", fmtTime(effortS(effort))); put($("rDist"), session);
  } else {
    put($("rTimeLabel"), "TIME"); set("rTime", fmtTime(m.elapsed_s));
    put($("rDist"), `${(m.distance_m ?? 0).toLocaleString("en-US")} m`);
  }

  // The zone bars keep their places too while a row goes on: dimmed when you stop a moment
  const going = !!coach && !ready;
  setBar("rPowBar", zoneBarHtml(pw), going);
  const hrz = hrNow(st);
  setBar("rHrBar", hrz && hrz.zone ? zoneBarHtml(hrz, hrHead(hrz)) : "", going);

  // The curve and the cue: the effort's, or Easy's (with its rhythm and technique), or Recovery's.
  $("rowing").classList.toggle("coached", !!coach);
  hide($("rCurveTile"), !coach);
  // In the banner only a cue or a note, not the banner's words again ("warming up", "RECOVERY")
  const repeats = ready || (coach && !effort && (recovery || (!CUES[coach.cue] && (!coach.waiting || coach.waiting === "warming up"))));
  hide($("rCue"), !cueOn);
  $("rBanner").classList.toggle("nocue", !!repeats || !cueOn || !!(effort && !CUES[effort.cue]));
  $("rCue").style.visibility = repeats ? "hidden" : "";  // its place stays, or the curve grows and shrinks
  const seat = seatParts(coach, !ready, st.phone && st.phone.rhythm);
  hide($("rRhythm"), !seat.on);
  hide($("rTech"), !seat.on || !seat.tech);
  if (seat.on) {
    const quiet = recovery || !rowing;  // not judged now
    $("rRhythm").classList.toggle("held", quiet || seat.rState === "held");
    if (seat.rState === "gone") drawNoRhythm($("rRhythm")); else drawRhythm($("rRhythm"), seat.rhythm);
    if (seat.tech) {
      $("rTech").classList.toggle("held", quiet || seat.tState === "held");
      putHtml($("rTech"), techTiles(seat.tech, seat.tState !== "gone"));
    }
  }
  const targets = st.app_targets || [];  // targets an FTMS app set (the app follows them itself)
  hide($("rAppTargets"), !targets.length);
  put($("rAppTargets"), targets.length ? "App target · " + targets.join(" · ") : "");
  const cue = $("rCue");
  cue.style.color = coach && !effort && recovery ? C.blue : "";
  if (coach && effort) {
    const [text, cueColour] = CUES[effort.cue] || ["…", null];
    drawCurve($("rCurve"), effort.stroke_curve || effort.curve, effort.steady_curve, cueColour || C.fg, "both", true, effort.stall, forceScale(st));
    const judged = effort.balance !== null && effort.balance !== undefined;
    curveHead("rNote", {}, judged ? `length ${signed(effort.length_delta_cm, " cm")}` : "");
    put(cue, text);
    putClass(cue, cueColour ? "cue" : "cue none");
    cue.style.background = cueColour || "";
    if (cueColour) say(text);
  } else if (coach && recovery) {
    if (curve) drawCurve($("rCurve"), coach.stroke_curve, coach.steady_curve, C.blue, "both", true, null, forceScale(st));
    curveHead("rNote", {}, "");
    put(cue, "RECOVERY");
    putClass(cue, "cue none");
    cue.style.background = "";
  } else if (coach) {  // Easy: each stroke over your early Easy strokes, and the cue
    const drift = coach.cue === "good" && coach.drift;  // a slow change over the Easy rowing: a note
    const [text, cueColour] = drift ? [coach.drift, null]
      : CUES[coach.cue] || [coach.waiting || (coach.warming_up ? "warming up" : "learning your Easy stroke"), null];
    if (curve) drawCurve($("rCurve"), coach.stroke_curve, coach.steady_curve, cueColour || C.blue, "both", true, null, forceScale(st));
    else drawWaiting($("rCurve"), coach.steady_curve, rowing, coach.waiting);
    curveHead("rNote", {}, coach.length_delta_cm !== null && coach.length_delta_cm !== undefined
      ? `length ${signed(coach.length_delta_cm, " cm")}` : "");
    put(cue, text);
    putClass(cue, cueColour ? "cue" : drift ? "cue none drift" : "cue none");
    cue.style.background = cueColour || "";
    if (cueColour) say(text);
  }

  const n = m.stroke_count ?? 0;
  let footer = ready ? "" : `${n} stroke${n === 1 ? "" : "s"}`;
  if (m.heart_rate_bpm && !hrz) footer += ` · ♥ ${m.heart_rate_bpm}`;  // else the heart-rate bar shows it
  if (m.temperature_c !== null && m.temperature_c !== undefined) footer += ` · ${m.temperature_c.toFixed(1)} °C`;
  if (st.phone && st.phone.stopped && !ready) footer += " · the phone on the handle stopped";
  if (!rowing && !ready) footer += " · paused";
  if (coach && !effort && !ready) footer += coach.mode === "warmup" ? "" : ` · Easy average ${coach.steady_power_w} W`;  // not the watts of now, above
  put($("rFooter"), footer.replace(/^ · /, ""));
  putClass($("rFooter"), rowing ? "footer" : "footer idle");
}

// The laps: each effort as a row of a table (the newest on top), with what a rower looks at after an
// interval: time, watts, pace, rate, heart rate and how the stroke held its shape. Tap: its summary.
// The table comes with a row's first interval and then stays (24 Dec 2026, David: he seldom rows them,
// and an empty table took a quarter of the screen from the curve).
let lapsOf = null;
function renderHistory(coach) {
  const items = (coach && coach.history) || [];
  const layout = $("layout");
  const live = coach && coach.live, now = (state && state.session && state.session.session) || "";
  if (live || items.length) lapsOf = now;
  layout.classList.toggle("with-history", !!coach && lapsOf === now);
  const shape = (i) => i.rating === "unknown" ? "–" : i.balance !== null && i.balance !== undefined
    ? (i.balance >= 1 ? "late" : i.balance <= -1 ? "faded" : "good") : signed(i.finish_pct, "%");
  const hr = items.some((i) => i.hr_avg);  // the heart-rate column only with a strap
  const row = (i, now) => `<tr class="${now ? "now" : ""}"><td class="n">${i.index}</td>` +
    `<td>${fmtTime(now ? effortS(i) : i.duration_s)}</td><td><b>${i.power_w ?? i.avg_power_w ?? "–"}</b></td>` +
    `<td>${i.pace_s ? fmtPace(i.pace_s) : "–"}</td><td>${i.stroke_rate_spm ? Math.round(i.stroke_rate_spm) : "–"}</td>` +
    (hr ? `<td>${i.hr_avg || "–"}</td>` : "") +
    `<td style="color:${now ? C.dim : shapeColour(i)}">${now ? "…" : shape(i)}</td></tr>`;
  const rows = (live ? [row({ ...live, power_w: live.avg_power_w, stroke_rate_spm: null }, true)] : [])
    .concat(items.slice().reverse().map((i) => row(i, false)));
  putHtml($("history"), `<div class="label" role="heading" aria-level="2">INTERVALS${items.length ? " · tap for the last one" : ""}</div>` +
    (rows.length ? `<table class="laps"><thead><tr><th>#</th><th>time</th><th>W</th><th>/500</th><th>spm</th>` +
      (hr ? "<th>♥</th>" : "") + `<th>shape</th></tr></thead><tbody>${rows.join("")}</tbody></table>`
      : `<p class="hint">Each hard effort shows here, as you row it.</p>`));
}

function message(title, text, dot) {
  show("message");
  hide($("msgList"), true);
  put($("msgTitle"), title);
  put($("msgText"), text);
  putClass($("dot"), `dot ${dot}`);
}

// ------------------------------------------------------------------ planned workout (workout.py)
const wkLeft = (w) => w.kind === "time" ? fmtTime(w.left_s == null ? w.left : clockS({ what: "step", id: w.step }, w.left_s, true, -1)) : `${w.left} m`;
const wkTarget = (w) => w.target_w === null || w.target_w === undefined ? "free"
  : (w.low_w !== null && w.high_w !== null && w.low_w !== w.high_w ? `${w.low_w}–${w.high_w}` : `${w.target_w}`);
function wkNext(w) {
  const n = w.next;
  if (!n) return "last step";
  const len = n.kind === "time" ? fmtTime(n.length) : `${Math.round(n.length)} m`;
  return `next ${n.target_w !== null && n.target_w !== undefined ? n.target_w + " W" : "free"} · ${len}`;
}
// A step's stroke-rate range (a FIT workout's second target) and your rate against it.
const wkRate = (w) => w && w.spm_low !== null && w.spm_low !== undefined
  ? (w.spm_low === w.spm_high ? `${w.spm_low}` : `${w.spm_low}–${w.spm_high}`) : null;
// Heart rate and its zone (your intervals.icu zones: the top of each, in bpm), coloured as on the cards.
const HR_COLOURS = ["#878787", "#58a6ff", "#3fb950", "#e3b341", "#f85149", "#d860a8", "#d860a8"];
function hrNow(st) {
  const bpm = st && st.metrics && st.metrics.heart_rate_bpm;
  if (!bpm) return null;
  const hz = (st.coach && st.coach.hr_zones) || {}, tops = hz.tops || [];
  if (!tops.length) return { bpm, zone: null, colour: C.fg, bands: [] };
  let i = tops.findIndex((t) => bpm <= t);
  if (i < 0) i = tops.length - 1;
  // The zones as bpm ranges: zone 1 starts as far below its top as zone 2 is wide.
  const floor = tops.length > 1 ? tops[0] - (tops[1] - tops[0]) : tops[0] - 20;
  const bands = tops.map((top, k) => ({ lo: k ? tops[k - 1] : floor, hi: top, colour: HR_COLOURS[Math.min(k, HR_COLOURS.length - 1)] }));
  return { bpm, value: bpm, zone: i + 1, colour: HR_COLOURS[Math.min(i, HR_COLOURS.length - 1)], bands,
           maxPct: hz.max_hr ? Math.round(bpm * 100 / hz.max_hr) : null };
}
// Your power within the intensity bands (Recovery to Max, coloured as the countdown); `edges` are the
// bottom of each band in watts (0 for Recovery), shown at the borders as on Peloton's power zone bar.
function powerNow(st, watts) {
  const bands = (st && st.coach && st.coach.power_bands) || [];
  if (bands.length < 3 || watts === null || watts === undefined) return null;
  const cuts = bands.slice(1).map((b) => b[1]);  // the boundaries, low to high
  const top = cuts[cuts.length - 1] + (cuts[cuts.length - 1] - cuts[cuts.length - 2]);  // Max: as wide as Challenging
  const out = bands.map(([name, a, b]) => ({ lo: a ?? 0, hi: b ?? top, colour: ZONE_COLOURS[name] || C.dim, name }));
  let i = out.findIndex((b) => watts < b.hi);
  if (i < 0) i = out.length - 1;
  return { value: watts, zone: i + 1, colour: out[i].colour, bands: out, name: out[i].name, edges: [0, ...cuts] };
}
// How far into the current zone you are, 0-1.
const zoneFill = (o) => {
  const b = o.bands[o.zone - 1];
  return Math.max(0.06, Math.min(1, (o.value - b.lo) / (b.hi - b.lo)));
};
// A zone bar as on Peloton's screens: one equal segment per zone, those below yours filled in their
// colours, yours filled as far as you are into it, those above dark. With `edges`, the bottom of each
// zone at its border underneath (numberY: where).
const ZONE_EMPTY = "#2e2e2e";
function drawZoneBar(g, x, y, w, h, o, numberY = null, numberSize = 14) {
  if (!o || !o.bands.length) return;
  const n = o.bands.length, gap = 3, seg = (w - gap * (n - 1)) / n;
  o.bands.forEach((b, k) => {
    const x0 = x + k * (seg + gap);
    g.fillStyle = ZONE_EMPTY; g.beginPath(); g.roundRect(x0, y, seg, h, h / 2); g.fill();
    const f = k < o.zone - 1 ? 1 : k === o.zone - 1 ? zoneFill(o) : 0;
    if (f > 0) { g.fillStyle = b.colour; g.beginPath(); g.roundRect(x0, y, Math.max(h, seg * f), h, h / 2); g.fill(); }
  });
  if (o.edges && numberY !== null) {
    g.font = `${numberSize}px system-ui, sans-serif`; g.textAlign = "center"; g.textBaseline = "middle";
    o.edges.forEach((v, k) => {
      const bx = k ? x + k * (seg + gap) - gap / 2 : x + 4;
      g.fillStyle = k === o.zone - 1 ? o.colour : C.dim;
      g.fillRect(bx - 1, y + h + 2, 2, 5);
      g.fillText(String(v), bx, numberY);
    });
  }
}
// The same bar as HTML (web page), with an optional heading row above it.
function zoneBarHtml(o, head = "") {
  if (!o || !o.bands.length) return "";
  const segs = o.bands.map((b, k) => {
    const f = k < o.zone - 1 ? 1 : k === o.zone - 1 ? zoneFill(o) : 0;
    return `<div class="zseg"><div style="width:${(f * 100).toFixed(1)}%;background:${b.colour}"></div></div>`;
  }).join("");
  const n = o.bands.length;
  const nums = o.edges ? `<div class="znums">` + o.edges.map((v, k) =>
    `<span style="left:${k ? (k / n * 100).toFixed(2) : 1.2}%;${k === o.zone - 1 ? `color:${o.colour};font-weight:700` : ""}">${v}</span>`).join("") + `</div>` : "";
  const names = o.bands.every((b) => b.name) ? `<div class="znames">` + o.bands.map((b, k) =>
    `<span class="${k === o.zone - 1 ? "here" : ""}" style="${k === o.zone - 1 ? `color:${o.colour}` : ""}">${esc(b.name)}</span>`).join("") + `</div>` : "";
  return head + `<div class="zsegs">${segs}</div>` + names + nums;
}
// The heart-rate heading, as Peloton's: the zone on the left, the heart rate in the middle, % of max right.
const hrHead = (hz) => `<div class="zhead" style="color:${hz.colour}"><span>ZONE ${hz.zone}</span>`
  + `<b>♥ ${hz.bpm}</b><span class="dimmed">${hz.maxPct ? `${hz.maxPct}% MAX` : ""}</span></div>`;
function setBar(id, html, keep = false) {
  const el = $(id), kept = !html && keep && !el.hidden;
  el.classList.toggle("held", kept);
  if (kept) return;
  hide(el, !html);
  if (html) putHtml(el, html);
}
function wkNote(w) {  // a workout waiting for its first stroke, or just done
  if (!w) return null;
  if (w.state === "ready") return `READY: ${w.name} · ${w.steps} steps` + (w.total_s ? ` · ${Math.round(w.total_s / 60)} min` : "")
    + " · starts with your first stroke";
  if (w.state === "done") return `WORKOUT DONE: ${w.name}`;
  return null;
}
function renderWorkout(st) {
  const w = st && st.coach && st.coach.workout, el = $("wk");
  hide(el, !w);
  if (!w) return;
  const note = wkNote(w);
  putClass(el, note ? "wk note-only" : "wk");
  if (note) { put(el, note); return; }
  // The step and its targets; your watts, rate and the time left are in the numbers below (as the
  // floating window), so they aren't repeated here.
  const done = w.length ? Math.min(100, Math.max(0, (1 - w.left / w.length) * 100)) : 0;
  putHtml(el, `<span class="dimmed">STEP ${w.step}/${w.steps}</span>` +
    `<span>TARGET <span class="big">${esc(wkTarget(w))}</span>${w.target_w !== null && w.target_w !== undefined ? " W" : ""}</span>` +
    (wkRate(w) ? `<span>RATE <span class="big">${wkRate(w)}</span> spm</span>` : "") +

    `<span class="dimmed">${esc(wkNext(w))}</span><div class="bar" style="width:${done}%"></div>`);
}

// ------------------------------------------------------------------ countdown to the next step
// As display/screens.py countdown(): a band from 10 s out, then 3, 2, 1 in the colour of the next
// step's effort level, then GO with the new target. The status (written once a second) is carried
// forward to now, so the digits change on time; beeps are scheduled ahead on the audio clock, so
// they stay on time even when the browser slows this page's timers (another app in front).
const CD_SOON_S = 10, CD_COUNT_S = 3, CD_GO_S = 1.5;
const ZONE_COLOURS = { Recovery: "#8b949e", Easy: "#2ea043", Moderate: "#e3c02a", Challenging: "#f0883e", Max: "#e5534b" };
// On a light background the same zones a shade darker, readable as text (4.5:1 on the tiles)
const ZONE_PALETTES = { dark: { ...ZONE_COLOURS },
  light: { Recovery: "#5f6670", Easy: "#1e7d33", Moderate: "#7d6300", Challenging: "#a74c0c", Max: "#c62828" } };
const useZones = (theme) => Object.assign(ZONE_COLOURS, ZONE_PALETTES[theme] || ZONE_PALETTES.dark);
useZones(document.documentElement.dataset.theme);
window.addEventListener("oarlink-theme", (e) => useZones(e.detail));
const cdStep = (target, kind, length) => `${target !== null && target !== undefined ? target + " W" : "free"} · ` +
  (kind === "time" ? fmtTime(length) : `${Math.round(length)} m`);
function countdown(st) {
  const w = st && st.coach && st.coach.workout;
  const age = Math.max(0, performance.now() / 1000 - stateAt), n = w && w.next;
  if (!w || w.state !== "running" || st.age_s === null || age > STALE_S) return null;  // the Pi stopped answering: no countdown
  if (w.step > 1 && w.step_elapsed_s !== null && w.step_elapsed_s !== undefined && w.step_elapsed_s + age < CD_GO_S)
    return { phase: "go", left: 0, key: `${w.step}`, zone: w.zone, text: cdStep(w.target_w, w.kind, w.length) };
  if (!n || w.left_s === null || w.left_s === undefined) return null;
  const left = w.left_s - age, text = cdStep(n.target_w, n.kind, n.length), key = `${w.step + 1}`;
  if (left <= 0) return w.kind === "time" ? { phase: "go", left: 0, key, zone: n.zone, text } : null;  // distance: wait for the change
  if (left <= CD_SOON_S) return { phase: left <= CD_COUNT_S ? "count" : "soon", left, digit: Math.ceil(left), key, zone: n.zone, text };
  return null;
}

let beepsOn = true, audio = null, beepedFor = null;
try { beepsOn = localStorage.getItem("beeps") !== "off"; } catch (e) { /* storage off: on */ }
function audioReady() {  // browsers start sound only from a tap: any tap on the page will do
  try {
    if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
  } catch (e) { audio = null; }
}
document.addEventListener("pointerdown", audioReady, { passive: true });
function beep(at, freq, dur) {
  const o = audio.createOscillator(), v = audio.createGain();
  o.type = "sine"; o.frequency.value = freq;
  v.gain.setValueAtTime(0.0001, at); v.gain.exponentialRampToValueAtTime(0.5, at + 0.01);
  v.gain.setValueAtTime(0.5, at + dur - 0.04); v.gain.exponentialRampToValueAtTime(0.0001, at + dur);
  o.connect(v).connect(audio.destination); o.start(at); o.stop(at + dur + 0.02);
}
function scheduleBeeps(cd) {  // once per change of step, from 4.5 s out: three short, then a long higher one
  if (!beepsOn || !audio || audio.state !== "running" || !cd || cd.phase === "go" || cd.left > 4.5 || beepedFor === cd.key) return;
  beepedFor = cd.key;
  const t0 = audio.currentTime;
  [3, 2, 1].forEach((k) => { if (cd.left > k + 0.05) beep(t0 + cd.left - k, 880, 0.15); });
  beep(t0 + cd.left, 1320, 0.45);
}
// The coach's cue spoken (open point 10, 21 Dec 2026): eyes on the stroke, not on the screen. A new
// cue is said once; the same one again only after VOICE_REPEAT_S. Per device, like the beeps.
// Cues off: rowing without live cues, the summary afterwards only.
const VOICE_REPEAT_S = 30;
let voiceOn = false, cuesOn = true, lastSaid = { text: "", at: 0 };
try { voiceOn = localStorage.getItem("voice") === "on"; cuesOn = localStorage.getItem("cues") !== "off"; } catch (e) { /* defaults */ }
function say(text) {
  if (!voiceOn || !cuesOn || !text || !("speechSynthesis" in window)) return;
  const now = Date.now() / 1000;
  // Praise only when it is news: every 30 s of a long Easy row it would be nagging
  if (text === lastSaid.text && (text === CUES.good[0] || now - lastSaid.at < VOICE_REPEAT_S)) return;
  lastSaid = { text, at: now };
  const u = new SpeechSynthesisUtterance(tr(text).toLowerCase());
  u.lang = window.oarlinkLang.locale || "en-GB";
  u.rate = 1.05;
  // After a page loads, a browser may keep quiet until the first tap: say so, and say the cue later
  u.onerror = (e) => {
    if (e.error === "interrupted" || e.error === "canceled") return;
    lastSaid = { text: "", at: 0 };
    note(e.error === "not-allowed" ? "Tap the screen once to hear the spoken cues"
      : "This device can't speak the cues: check its text-to-speech settings", true);
  };
  speechSynthesis.cancel();
  speechSynthesis.speak(u);
}
const voiceBtn = $("voiceBtn"), cuesBtn = $("cuesBtn");
const showVoice = () => {
  voiceBtn.setAttribute("aria-checked", String(voiceOn));
  cuesBtn.setAttribute("aria-checked", String(cuesOn));
  voiceBtn.hidden = !cuesOn || !("speechSynthesis" in window);
};
showVoice();
voiceBtn.addEventListener("click", () => {
  voiceOn = !voiceOn; showVoice();
  try { localStorage.setItem("voice", voiceOn ? "on" : "off"); } catch (e) { /* not kept: fine */ }
  lastSaid = { text: "", at: 0 };
  if (voiceOn) say("Voice on");  // a test, and iOS needs the first one from a tap
});
cuesBtn.addEventListener("click", () => {
  cuesOn = !cuesOn; showVoice();
  try { localStorage.setItem("cues", cuesOn ? "on" : "off"); } catch (e) { /* not kept: fine */ }
  if (!cuesOn && "speechSynthesis" in window) speechSynthesis.cancel();
  if (state) render();
});
// The theme, on this device: dark, light, or as the device is set (theme.js)
const themeBtn = $("themeBtn"), THEMES = ["dark", "light", "system"];
const showTheme = () => { themeBtn.textContent = `Theme: ${window.oarlinkTheme.LABELS[window.oarlinkTheme.choice()].toLowerCase()}`; };
showTheme();
themeBtn.addEventListener("click", () => {
  const next = THEMES[(THEMES.indexOf(window.oarlinkTheme.choice()) + 1) % THEMES.length];
  window.oarlinkTheme.set(next);
  showTheme();
});
window.addEventListener("storage", showTheme);
window.addEventListener("oarlink-theme", showTheme);
const beepBtn = $("beepBtn");
const showBeeps = () => { beepBtn.setAttribute("aria-checked", String(beepsOn)); };
showBeeps();
beepBtn.addEventListener("click", () => {
  beepsOn = !beepsOn; showBeeps(); audioReady();
  try { localStorage.setItem("beeps", beepsOn ? "on" : "off"); } catch (e) { /* not kept: fine */ }
  if (beepsOn && audio) beep(audio.currentTime + 0.05, 1320, 0.2);  // a test beep
});

let cdShown = "";
function renderCountdown(cd) {
  const el = $("cd"), colour = cd ? ZONE_COLOURS[cd.zone] || C.fg : "";
  const sig = cd && !reviewing ? `${cd.phase}|${cd.digit}|${cd.text}|${colour}` : "";
  if (sig === cdShown) return false;
  cdShown = sig;
  if (!sig) { el.className = ""; el.innerHTML = ""; return true; }
  el.className = cd.phase;
  el.style.background = cd.phase === "go" ? colour : "";
  if (cd.phase === "soon")
    el.innerHTML = `<div class="band" style="background:${colour}">NEXT ${esc(cd.text)} · IN ${cd.digit} s</div>`;
  else if (cd.phase === "count")
    el.innerHTML = `<div class="digit" style="color:${colour}">${cd.digit}</div><div class="band" style="color:${colour}">NEXT ${esc(cd.text)}</div>`;
  else el.innerHTML = `<div class="go">GO</div><div class="what">${esc(cd.text)}</div>`;
  return true;
}
// The floating window: the same, drawn over its picture (called at the end of drawPip).
function drawCountdown(g, W, H, cd) {
  const colour = ZONE_COLOURS[cd.zone] || C.fg;
  const txt = (t, x, y, size, c, alpha = 1, stroke = false) => {
    g.save(); g.globalAlpha = alpha; g.font = `800 ${size}px system-ui, sans-serif`; g.textAlign = "center"; g.textBaseline = "middle";
    if (stroke) { g.lineWidth = Math.max(4, size / 18); g.strokeStyle = "rgba(0,0,0,0.9)"; g.lineJoin = "round"; g.strokeText(t, x, y); }
    g.fillStyle = c; g.fillText(t, x, y); g.restore();
  };
  const fitTo = (t, size, maxW) => {
    g.font = `800 ${size}px system-ui, sans-serif`;
    const w = g.measureText(t).width;
    return w > maxW ? Math.floor(size * maxW / w) : size;
  };
  if (cd.phase === "soon") {
    const bh = 34, t = `NEXT ${cd.text} · IN ${cd.digit} s`;
    g.fillStyle = colour; g.fillRect(0, H - bh, W, bh);
    txt(t, W / 2, H - bh / 2, fitTo(t, 22, W - 16), "#000");
  } else if (cd.phase === "count") {
    g.save(); g.globalAlpha = 0.6; g.fillStyle = "#000"; g.fillRect(0, 0, W, H); g.restore();
    const bh = Math.round(H * 0.17), t = `NEXT ${cd.text}`;
    g.fillStyle = "#000"; g.fillRect(0, H - bh, W, bh);
    txt(String(cd.digit), W / 2, (H - bh) * 0.52, Math.min((H - bh) * 0.95, W * 1.2), colour, 0.85, true);
    txt(t, W / 2, H - bh / 2, fitTo(t, Math.round(bh * 0.55), W - 16), colour);
  } else {
    g.save(); g.globalAlpha = 0.93; g.fillStyle = colour; g.fillRect(0, 0, W, H); g.restore();
    txt("GO", W / 2, H * 0.38, fitTo("GO", Math.round(H * 0.40), W - 24), "#000");
    txt(cd.text, W / 2, H * 0.78, fitTo(cd.text, Math.round(H * 0.13), W - 24), "#000");
  }
}
setInterval(() => {  // ten times a second (slower when the browser holds this page back): fine for 3, 2, 1
  const w = state && state.coach && state.coach.workout;
  if (!w || w.state !== "running") beepedFor = null;  // between workouts: one run again beeps again
  const cd = countdown(state);
  scheduleBeeps(cd);
  const counted = renderCountdown(cd);
  const ticked = state && failures < 3 && clocksNow(state) !== clocksDrawn;
  if (ticked) render();
  if (counted || ticked) drawPip();
}, 100);

function render() {
  if (state) clocksDrawn = clocksNow(state);
  const drawn = draw();
  hide($("close"), drawn !== "summary");
  if (!drawn) hide($("wk"), true);  // else renderWorkout decides
}
function draw() {
  const st = state, now = Date.now() / 1000;
  // The summary that Done opened makes way once you row again: 3 strokes, not the handle put back
  const again = afterDone && st && st.rowing && st.session;
  if (again && again.session && again.session !== afterDone && again.strokes >= 3) closeSessionView();
  if (reviewing) return;  // a saved session is open: leave it until "Live"
  if (!st) return;
  if (st.stage === null || st.age_s === null || st.age_s > STALE_S) {
    put($("where"), "Oarlink not running");
    renderHistory(null);
    return message("Oarlink not running", "It restarts by itself; if this stays, look at: journalctl -u oarlink", "bad");
  }
  const connected = st.stage === "connected";
  putClass($("dot"), `dot ${connected ? "ok" : "warn"}`);
  // The heart is green once the strap is connected, like the rower's dot: grey read as "not connected"
  const strap = st.heart_rate ? (st.heart_rate.connected
    ? ` · <span class="hr-ok">♥</span> ${esc(st.heart_rate.name || "strap")}` : " · ♥ looking for strap") : "";
  putHtml($("where"), connected ? esc(`${st.pulley || "Rower"} connected`) + strap +
    (st.coach ? "" : st.coach_note ? esc(` · ${st.coach_note}`) : "")
    : esc(`Waiting for the rower${st.pulley ? ` (${st.pulley})` : ""}`));
  const coach = st.coach;
  renderHistory(coach);
  renderWorkout(st);
  $("layout").classList.toggle("busy", !!(coach && coach.live));
  if (st.people && st.people.ask && !st.rowing) { show("who"); return "who"; }
  if (!connected && !st.rowing) {
    if (st.stage === "resting") message("Rower resting", "Pull the handle to wake it", "warn");
    else message("Waiting for the rower", st.wake, "warn");
    return "message";
  }
  if (coach && coach.live) { recallUntil = 0; renderRowing(st); return "rowing"; }  // the effort: the same screen
  const last = coach && coach.last;
  if (last && ((coach.show_summary && closedIndex !== last.index) || now < recallUntil)) {
    renderSummary(last);
    return "summary";
  }
  renderRowing(st);
  return "rowing";
}

$("close").addEventListener("click", () => {
  if (state && state.coach && state.coach.last) closedIndex = state.coach.last.index;
  recallUntil = 0; render(); drawPip();
});
$("history").addEventListener("click", () => {  // tap the list: the last interval's summary again
  if (state && state.coach && state.coach.last && !state.coach.live) {
    closedIndex = null; recallUntil = Date.now() / 1000 + RECALL_S; render(); drawPip();
  }
});
let resizeTimer = null;
window.addEventListener("resize", () => {
  render();
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {  // a saved view open: redraw its charts at the new size (after a phone turns)
    if (!reviewing) return;
    const on = document.querySelector("main section.on");
    if (!on) return;
    const top = on.scrollTop;
    if (on.id === "session" && openSession) renderSession(openSession);
    else if (on.id === "progress" && progressData) renderProgress(progressData);
    on.scrollTop = top;
  }, 250);
});

async function poll() {
  const ac = new AbortController(), timer = setTimeout(() => ac.abort(), POLL_TIMEOUT_MS);  // a hung request counts as a failure
  try {
    const r = await fetch("/status.json", { cache: "no-store", signal: ac.signal });
    if (r.status === 401) return toLogin();  // logged out, or the PIN is new
    if (!r.ok) throw new Error(r.status);
    const next = await r.json();
    const same = state && next.time === state.time;  // Oarlink hasn't changed it since the last look
    state = next; readAt = performance.now() / 1000;
    noteRowing(state);
    sessionButtons(state);
    showPeople(state.people);
    showFullButton();
    showAlerts(state.problems, state.batteries, state.rowing);
    stateAt = performance.now() / 1000 - (state.age_s || 0);  // when Oarlink made it, on this device's clock
    failures = 0;
    if (same && (state.age_s ?? 0) < 2) return;  // nothing new to draw (a stopped Oarlink still shows as stale)
    render();
  } catch (e) {
    if (++failures >= 3) {
      put($("where"), "Can't reach the Pi");
      putClass($("dot"), "dot bad");
      if (!reviewing) message("Can't reach the Pi", "Check that this device is on the same Wi-Fi as the Pi", "bad");
    }
  } finally {
    clearTimeout(timer);
    stayAwake();
    setTimeout(poll, POLL_MS);  // the next one only after this one: no pile-up, never out of order
  }
  drawPip();
}

// ------------------------------------------------------------------ text into HTML

const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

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
function seatParts(coach, going, now = performance.now()) {
  if (!coach || !going) { seatShown = { on: false }; return seatShown; }
  const s = seatShown, sensor = coach.seat_sensor || !!coach.technique || !!s.tech;
  const r = coach.rhythm;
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
function describe(canvas, text) {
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
  for (const word of text.split(" ")) {
    const last = lines.length ? lines[lines.length - 1] : null;
    if (last !== null && g.measureText(last + " " + word).width <= w - 24) lines[lines.length - 1] = last + " " + word;
    else lines.push(word);
  }
  const step = size * 1.25, bottom = has ? h - 22 : h / 2 + ((lines.length - 1) * step) / 2;
  lines.forEach((line, i) => g.fillText(line, w / 2, bottom - (lines.length - 1 - i) * step));  // under the shape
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
const rateHtml = (v) => { const [w, d] = rateParts(v); return `${w}<span class="dec">.${d}</span>`; };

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
  $("rCue").style.visibility = repeats ? "hidden" : "";  // its place stays, or the curve grows and shrinks
  const seat = seatParts(coach, !ready);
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
  const u = new SpeechSynthesisUtterance(text.toLowerCase());
  u.lang = "en-GB";
  u.rate = 1.05;
  speechSynthesis.cancel();
  speechSynthesis.speak(u);
}
const voiceBtn = $("voiceBtn"), cuesBtn = $("cuesBtn");
const showVoice = () => {
  voiceBtn.textContent = `Voice: ${voiceOn ? "on" : "off"}`;
  cuesBtn.textContent = `Live cues: ${cuesOn ? "on" : "off"}`;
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
const showBeeps = () => { beepBtn.textContent = `Beeps: ${beepsOn ? "on" : "off"}`; };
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

// ------------------------------------------------------------------ saved session summaries
// Oarlink saves each session on the Pi (recording.py; session_views.py serves them to this page).

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function fmtWhen(epoch) {
  const d = new Date(epoch * 1000);
  const h = d.getHours(), m = String(d.getMinutes()).padStart(2, "0");
  return `${WEEKDAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}, ${h % 12 || 12}:${m} ${h < 12 ? "am" : "pm"}`;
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
    `In progress · saved ${new Date(s.saved_at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`) +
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
    const list = (title, xs) => xs && xs.length ? `<p class="sub">${title}</p><ul class="findings">${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
    $("ssClaude").innerHTML = `<p>${esc(cl.summary)}</p>` + list("Went well", cl.went_well) + list("To watch", cl.to_watch) +
      (cl.next_session ? `<p class="sub">Next session</p><p>${esc(cl.next_session)}</p>` : "") + workoutHtml(cl.next_workout);
    const ready = $("ssClaude").querySelector("button.ready");
    if (ready) ready.addEventListener("click", () => putReady(ready, s.id));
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
loadSessions();
setInterval(loadSessions, 30000);

// ------------------------------------------------------------------ progress over weeks

let progressData = null;

async function openProgressView() {
  const weeks = $("pRange").value;
  try {
    const r = await fetch(`/progress.json${weeks ? `?weeks=${weeks}` : ""}`, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    progressData = await r.json();
  } catch (e) { return nothingYet("progress", "Can't read your progress", "Try again in a moment"); }
  away("progress");
  address("#progress");
  show("progress");
  renderProgress(progressData);
}

const shortDate = (epoch) => { const d = new Date(epoch * 1000); return `${d.getDate()} ${MONTHS[d.getMonth()]}`; };

// A small chart: dated points (or weekly bars), optional green band and zero line.
function drawChart(canvas, { xs, series, bars = false, band = null, zero = null, fmt = (v) => `${v}` }) {
  const tile = canvas.closest(".chart");
  const title = tile ? tile.querySelector(".label").textContent.toLowerCase() : "chart";
  const legend = tile && tile.querySelector(".legend") ? ` (${tile.querySelector(".legend").textContent})` : "";
  const filled = series.map((s) => s.values.filter((x) => x !== null && x !== undefined)).filter((v) => v.length);
  const words = filled.map((v, n) => {
    const line = filled.length > 1 ? `set ${n + 1}: ` : "";
    if (v.length === 1) return `${line}${fmt(v[0])}`;
    const a = fmt(v[0]), b = fmt(v[v.length - 1]);
    return `${line}${a === b ? `steady at ${a}` : `from ${a} to ${b}`} over ${v.length} ${bars ? "weeks" : "sessions"}`;
  });
  describe(canvas, `${title}${legend}: ${words.length ? words.join("; ") : "no data yet"}`);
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
function renderBests(d) {
  const b = d.bests || {}, times = b.time_s || {}, power = b.power_w || {};
  const tile = (k, v, at) => `<div><div class="k">${k}</div><div class="v">${v}</div><div class="w">` +
    `${new Date(at.started_at * 1000).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}</div></div>`;
  const clock = (s) => s < 600 ? `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, "0")}`
                               : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
  const cells = [];
  bestIds = new Set();
  for (const m of ["500", "1000", "2000", "5000"]) if (times[m]) {
    cells.push(tile(+m >= 1000 ? `${+m / 1000} KM` : `${m} M`, clock(times[m].value), times[m])); bestIds.add(times[m].id); }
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
    `${s.spm ? ` at ${s.spm}/min` : ""}${s.note ? ` · ${esc(s.note)}` : ""}</li>`).join("");
  return `<p class="sub">${esc(w.name)} · ${total} min</p><ul class="findings">${rows}</ul>` +
    `<p><button class="ready">Put ready for the next row</button> <span class="hint" id="readyMsg"></span></p>`;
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
    const day = new Date(`${w.week}T12:00:00`).toLocaleDateString([], { day: "numeric", month: "short" });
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

function renderProgress(d) {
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

// ------------------------------------------------------------------ text into HTML

const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

// ------------------------------------------------------------------ the summary as a picture

function summaryCard(s) {
  const W = 1080, P = 48, iv = s.intervals || [];
  const cv = document.createElement("canvas");
  const g = cv.getContext("2d");
  const font = (size, bold) => { g.font = `${bold ? "700 " : ""}${size}px system-ui, "DejaVu Sans", sans-serif`; };
  const wrap = (text, width, size) => {  // lines of text that fit the width
    font(size, false);
    const words = text.split(" "), lines = [];
    let line = "";
    for (const w of words) {
      const t = line ? `${line} ${w}` : w;
      if (g.measureText(t).width > width && line) { lines.push(line); line = w; } else line = t;
    }
    if (line) lines.push(line);
    return lines;
  };
  const findings = (s.findings || []).map((f) => wrap(f, W - 2 * P - 34, 30));
  const cols = 2, cardW = (W - 2 * P - 24) / cols, cardH = 250, rows = Math.ceil(iv.length / cols);
  const H = 300 + 150 + 70 + findings.reduce((a, l) => a + l.length * 42 + 14, 0) + 40 +
            (iv.length ? 60 + rows * (cardH + 24) : 0) + 90;
  cv.width = W; cv.height = H;
  g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
  const text = (t, x, y, size, colour, bold = false, align = "left") => {
    font(size, bold); g.fillStyle = colour; g.textAlign = align; g.textBaseline = "alphabetic"; g.fillText(t, x, y);
  };
  const tile = (x, y, w, h) => { g.fillStyle = C.tile; g.beginPath(); g.roundRect(x, y, w, h, 18); g.fill(); };

  let y = P + 40;
  text("SESSION SUMMARY", P, y, 26, C.dim, true);
  y += 62; text(fmtWhen(s.started_at), P, y, 52, C.fg, true);
  y += 50; text(`${fmtTime(s.rowing_s)} · ${fmtKm(s.distance_m)} · ${s.avg_power_w} W average · ${s.strokes} strokes`,
                P, y, 30, C.dim);
  y += 46;
  const stats = [["EASY", `${s.steady_power_w} W`], ["INTERVALS", `${iv.length}`],
                 s.heart_rate ? ["HEART RATE", `${s.heart_rate.avg}/${s.heart_rate.max}`] : ["STROKE", s.steady_length_cm ? `${s.steady_length_cm} cm` : "\u2013"]];
  const sw = (W - 2 * P - 2 * 20) / 3;
  stats.forEach(([l, v], k) => {
    const x = P + k * (sw + 20);
    tile(x, y, sw, 120); text(l, x + 22, y + 40, 22, C.dim, true); text(v, x + 22, y + 96, 46, C.fg, true);
  });
  y += 120 + 60;
  text("WHAT THE COACH SAW", P, y, 24, C.dim, true);
  y += 20;
  for (const lines of findings) {
    y += 42;
    g.fillStyle = C.green; g.beginPath(); g.arc(P + 10, y - 10, 6, 0, Math.PI * 2); g.fill();
    lines.forEach((l, k) => text(l, P + 34, y + k * 42, 30, C.fg));
    y += (lines.length - 1) * 42 + 14;
  }
  if (iv.length) {
    y += 50; text("EFFORTS · FINISH vs EASY", P, y, 24, C.dim, true); y += 24;
    iv.forEach((i, k) => {
      const x = P + (k % cols) * (cardW + 24), top = y + Math.floor(k / cols) * (cardH + 24);
      tile(x, top, cardW, cardH);
      text(`I${i.index} · ${fmtTime(i.duration_s)} · ${i.power_w} W`, x + 22, top + 46, 30, C.fg, true);
      text(finishText(i), x + cardW - 22, top + 48, 40, ratingColour(i), true, "right");
      plotCurve(g, x + 6, top + 62, cardW - 12, 130, i.curve, i.steady_curve, ratingColour(i),
                "both", false, 2);
      const note = i.legs_late ? "late push" : (lengthKnown(i) ? `${Math.round(i.length_cm)} cm (${signed(Math.round(i.length_delta_cm), "")}) · ` : "") + `${i.stroke_rate_spm} spm` +
                   (i.hr_peak ? ` · ♥ ${i.hr_peak}` : "");
      text(note, x + 22, top + cardH - 22, 24, i.legs_late ? C.amber : C.dim, !!i.legs_late);
    });
    y += rows * (cardH + 24) - 24;
  }
  text("Grey line: Easy stroke shape · light grey: force missing", W / 2, H - 72, 22, C.dim, false, "center");
  text(CARD_CREDIT, W / 2, H - 40, 22, C.dim, false, "center");
  return cv;
}

// ------------------------------------------------------------------ pictures (to share, and for Strava)
// The page draws them; you save or share one by holding it. Not with the browser's share sheet: that
// works on https pages only, and this one is plain http. Strava's API doesn't let other apps add
// photos, so you add them in the Strava app. After the summary: one for the session (power through the
// row, efforts marked, heart rate) and one per effort (every stroke's force curve over the Easy rowing
// just before it, the numbers the coach judged it by). Those are 1080 x 1350, Strava's portrait shape.

const CARD_W = 1080, CARD_H = 1350, CARD_P = 56;
const CM_PER_SAMPLE = 5.8;  // the pulley's force samples, about this far apart along the stroke

// The credit on every picture: as the first line of the Strava description (intervals.STRAVA_FIRST_LINE).
const CARD_CREDIT = "Rowed with Oarlink";

function cardCanvas() {
  const cv = document.createElement("canvas");
  cv.width = CARD_W; cv.height = CARD_H;
  const g = cv.getContext("2d");
  g.fillStyle = C.bg; g.fillRect(0, 0, CARD_W, CARD_H);
  const font = (size, bold) => `${bold ? "700 " : ""}${size}px system-ui, "DejaVu Sans", sans-serif`;
  const text = (t, x, y, size, colour, bold = false, align = "left") => {
    g.font = font(size, bold); g.fillStyle = colour; g.textAlign = align; g.textBaseline = "alphabetic"; g.fillText(t, x, y);
  };
  const tile = (x, y, w, h) => { g.fillStyle = C.tile; g.beginPath(); g.roundRect(x, y, w, h, 18); g.fill(); };
  return { cv, g, text, tile };
}

// A chart inside a tile: title, y gridlines with labels, x labels; returns the scale functions.
function cardAxes(g, text, box, { title, xMax, yMin = 0, yMax, yStep, xStep, xFmt, yFmt = (v) => `${v}`, showX = true,
                                   gutter = 44 }) {
  const [bx, by, bw, bh] = box, x0 = bx + 88, x1 = bx + bw - gutter, y0 = by + 70, y1 = by + bh - (showX ? 56 : 22);
  const X = (v) => x0 + v / xMax * (x1 - x0), Y = (v) => y1 - (v - yMin) / (yMax - yMin) * (y1 - y0);
  text(title, bx + 24, by + 44, 24, C.dim, true);
  g.lineWidth = 1;
  for (let v = yMin; v <= yMax + 1e-9; v += yStep) {
    g.strokeStyle = C.faint; g.beginPath(); g.moveTo(x0, Y(v)); g.lineTo(x1, Y(v)); g.stroke();
    text(yFmt(v), x0 - 14, Y(v) + 8, 22, C.dim, false, "right");
  }
  if (showX) for (let v = 0; v <= xMax + 1e-9; v += xStep) text(xFmt(v), X(v), y1 + 36, 22, C.dim, false, "center");
  return { X, Y, x0, x1, y0, y1 };
}

const niceStep = (span, n) => { const raw = span / n, mag = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((f) => f * mag).find((v) => v >= raw); };
const driveOnly = (curve) => {  // up to the end of the drive (the samples after it are 0)
  let end = curve.length - 1;
  while (end > 0 && !curve[end]) end--;
  return curve.slice(0, Math.min(curve.length, end + 2));
};

// The average of a set of strokes, sample by sample, drawn as a smooth line over the raw ones.
// Display only: the coach works on the raw samples.
const AVG_COLOUR = "#ff6fae";
const PLAN_COLOUR = "#5ad2e6";  // a planned workout's targets (cards)

// A planned workout (workout.py): each step's target against what you rowed, as bars and a table.
function workoutCard(s) {
  const { cv, g, text, tile } = cardCanvas();
  const P = CARD_P, wk = s.workout, steps = wk.steps || [];
  text(`${fmtWhen(s.started_at)} \u00b7 WORKOUT`, P, P + 26, 26, C.dim, true);
  text(wk.name, P, P + 96, 60, C.fg, true);
  const targeted = wk.targeted || 0;
  const sub = (wk.complete ? `all ${wk.planned_steps} steps` : `${steps.filter((d) => d.complete).length} of ${wk.planned_steps} steps`)
    + (targeted ? ` \u00b7 on target in ${wk.on_target} of ${targeted}` : "");
  text(sub, P, P + 146, 34, C.dim, false);
  // As intervals.icu's activity chart: a block a step, its length across, the power you rowed up, in the colour
  // of that power's zone (Recovery grey, Easy green, Moderate yellow, Challenging orange, Max red); the target dashed.
  const box = [P, 230, CARD_W - 2 * P, 420];
  tile(...box);
  const total = Math.max(...steps.map((d) => d.end_s)) - steps[0].start_s || 1, t0 = steps[0].start_s;
  const top = Math.max(...steps.map((d) => Math.max(d.target_w || 0, d.power_w || 0)), 1);
  const yStep = niceStep(top, 3), yMax = Math.ceil(top * 1.08 / yStep) * yStep;
  const xStep = niceStep(total / 60, 5);
  const ax = cardAxes(g, text, box, { title: "", xMax: total / 60, yMin: 0, yMax, yStep, xStep,
                                      xFmt: (v) => v + xStep > total / 60 ? `${Math.round(v)} min` : `${Math.round(v)}`, showX: true });
  const ZONE_FILL = { Recovery: "#8b949e", Easy: "#2ea043", Moderate: "#e3c02a", Challenging: "#f0883e", Max: "#e5534b" };
  const bands = s.power_bands || [];
  const zoneColour = (w) => {
    const z = bands.find(([, lo, hi]) => (lo == null || w >= lo) && (hi == null || w < hi));
    return z ? ZONE_FILL[z[0]] || C.dim : C.green;
  };
  for (const d of steps) {
    const a = ax.X((d.start_s - t0) / 60) + 1, b = ax.X((d.end_s - t0) / 60) - 1;
    if (d.power_w) { g.fillStyle = zoneColour(d.power_w); g.fillRect(a, ax.Y(d.power_w), b - a, ax.y1 - ax.Y(d.power_w)); }
    if (d.target_w) { g.strokeStyle = C.fg; g.lineWidth = 3; g.setLineDash([10, 6]);
      g.beginPath(); g.moveTo(a, ax.Y(d.target_w)); g.lineTo(b, ax.Y(d.target_w)); g.stroke(); g.setLineDash([]); }
  }
  let lx = ax.x0;  // the zones, named in their colours under the chart's title
  for (const [name] of bands) {
    text(name, lx, box[1] + 44, 20, ZONE_FILL[name] || C.dim, true);
    lx += g.measureText(name).width + 22;
  }
  text("watts \u00b7 target dashed", box[0] + box[2] - 24, box[1] + 44, 20, C.dim, false, "right");
  // The table: one row a step.
  let y = 700;
  const cols = [[P + 10, "STEP", "left"], [P + 200, "LENGTH", "right"], [P + 390, "TARGET", "right"], [P + 580, "ROWED", "right"],
                [P + 760, "ON TARGET", "right"], [CARD_W - P - 10, "SPM", "right"]];
  cols.forEach(([x, l, al]) => text(l, x, y, 22, C.dim, true, al));
  const rowH = Math.min(52, (CARD_H - 130 - y) / Math.max(steps.length, 1));
  for (const d of steps) {
    y += rowH;
    const colour = !d.verdict ? C.fg : d.verdict === "on" ? C.green : C.amber;
    const len = d.kind === "time" ? fmtTime(d.length) : `${Math.round(d.length)} m`;
    const size = Math.min(30, Math.round(rowH * 0.62));
    text(`${d.step}`, cols[0][0], y, size, C.fg, true);
    text(len, cols[1][0], y, size, C.fg, false, "right");
    text(d.target_w ? `${d.target_w} W` : "free", cols[2][0], y, size, C.fg, false, "right");
    text(d.power_w ? `${d.power_w} W` : "\u2013", cols[3][0], y, size, colour, true, "right");
    text(d.on_target_pct !== undefined ? `${d.on_target_pct}%` : "\u2013", cols[4][0], y, size, C.fg, false, "right");
    // With a rate target: the step's average rate in green within it, amber outside, and the aim in grey.
    const spmColour = !d.spm_verdict ? C.fg : d.spm_verdict === "on" ? C.green : C.amber;
    const aim = d.spm_low !== undefined && d.spm_low !== null ? (d.spm_low === d.spm_high ? `${d.spm_low}` : `${d.spm_low}–${d.spm_high}`) : null;
    if (aim && d.spm) {
      text(`/${aim}`, cols[5][0], y, Math.round(size * 0.7), C.dim, false, "right");
      g.font = `${Math.round(size * 0.7)}px system-ui, sans-serif`;
      text(`${Math.round(d.spm)}`, cols[5][0] - g.measureText(`/${aim}`).width - 4, y, size, spmColour, true, "right");
    } else text(d.spm ? `${d.spm}` : "\u2013", cols[5][0], y, size, spmColour, false, "right");
  }
  const tol = wk.tolerance || {};
  text(`On target: within ${tol.pct ?? 5}% (at least ${tol.min_w ?? 5} W) \u00b7 the first ${tol.settle_s ?? 8} s of each step left out`,
       P, CARD_H - 72, 22, C.dim);
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}
const WBAL_SHOW_PCT = 95;  // the session card draws W'bal (in place of pace) only when it fell below this
function meanCurve(curves) {
  const n = Math.max(0, ...curves.map((c) => c.length));
  if (!curves.length || !n) return [];
  return Array.from({ length: n }, (_, k) => curves.reduce((t, c) => t + (c[k] || 0), 0) / curves.length);
}
function smoothLine(g, ax, curve, colour = AVG_COLOUR) {  // through the midpoints, each sample a control point
  const pts = [[ax.X(0), ax.Y(0)], ...driveOnly(curve).map((v, k) => [ax.X((k + 1) * CM_PER_SAMPLE), ax.Y(v)])];
  if (pts.length < 2) return;
  g.beginPath(); g.moveTo(...pts[0]);
  for (let k = 1; k < pts.length - 1; k++)
    g.quadraticCurveTo(...pts[k], (pts[k][0] + pts[k + 1][0]) / 2, (pts[k][1] + pts[k + 1][1]) / 2);
  g.lineTo(...pts[pts.length - 1]);
  g.strokeStyle = C.tile; g.lineWidth = 10; g.lineJoin = g.lineCap = "round"; g.stroke();  // a dark edge to lift it
  g.strokeStyle = colour; g.lineWidth = 5; g.stroke(); g.lineCap = "butt";
}

// The coach's stall check, for marking it stroke by stroke on the effort cards. Keep in step with
// smartrow_bridge/coach.py (drive_end, stall_span: DRIVE_END_FRACTION, STALL_FLAT, STALL_STEEP).
const STALL_FLAT = 0.25, STALL_STEEP = 0.5;
function driveEnd(f) {
  const top = Math.max(0, ...f);
  if (top <= 0) return 0;
  let k = f.length - 1;
  while (k > 0 && !(f[k] > 0.05 * top)) k--;
  return k;
}
function stallSpan(f) {  // [first sample, sample where the fall resumes] or null
  const top = Math.max(0, ...f);
  if (top <= 0) return null;
  const at = f.lastIndexOf(top), end = driveEnd(f);
  const drops = [];
  for (let k = at; k < end; k++) drops.push(f[k] - f[k + 1]);
  if (drops.length < 5) return null;
  const sorted = drops.slice().sort((x, y) => x - y), steep = sorted.slice(-3).reduce((x, y) => x + y, 0) / 3;
  let i = 1;
  while (i < drops.length - 1) {
    if (drops[i] <= STALL_FLAT * steep && Math.max(...drops.slice(0, i)) >= STALL_STEEP * steep) {
      let j = i;
      while (j + 1 < drops.length && drops[j + 1] <= STALL_FLAT * steep) j++;
      if (j + 1 < drops.length && drops[j + 1] >= STALL_STEEP * steep) return [at + i, at + j + 1];
      i = j + 1;
    } else i++;
  }
  return null;
}
const sampleCm = (k) => (k + 1) * CM_PER_SAMPLE;  // force sample k, cm of handle travel from the catch

// The highest force on any effort card of a session: the cards share one scale, so they compare.
function effortCardTop(s, rows) {
  let top = 1;
  for (const i of s.intervals || []) {
    const t0 = i.started_at_s ?? 0, t1 = t0 + i.duration_s;
    const strokes = rows.filter((r) => r.t >= t0 - 0.5 && r.t <= t1 && r.force_n && r.force_n.length);
    top = Math.max(top, ...strokes.flatMap((r) => r.force_n), ...(i.steady_curve || []),
                   ...(strokes.length ? [] : i.curve || []));
  }
  return top;
}

// Under the stall %: how it moved through the effort (when it rose), and your usual range.
// A SmartRow handle's export (tools/coach_replay.py handle_record): its curves aren't spaced like the
// pulley's, so the cards leave out what assumes the pulley: centimetres along the stroke, the sensor's
// end, the finish and the stall after the peak.
const isHandle = (s) => s.device === "handle";
const curveAxis = (s) => s.force_relative  // neither newtons nor centimetres: 20 samples from catch to finish
  ? { xFmt: (v) => v === 0 ? "catch" : v === 120 ? "finish" : "", yFmt: () => "" }
  : isHandle(s) ? { xFmt: (v) => v === 0 ? "catch" : v === 140 ? "end of curve" : "" }
                                     : { xFmt: (v) => v === 140 ? "140 cm" : `${v}` };
function stallNote(s, i) {
  if (isHandle(s)) return "not judged on a handle";
  if (i.stall_pct === undefined) return "";
  const t = i.stall_thirds, parts = [];
  if (t && Math.max(t[1], t[2]) - t[0] >= 8) parts.push(`${t[0]} \u2192 ${Math.max(t[1], t[2])}% over it`);
  if (i.habitual_stall) parts.push(`Easy ${i.steady_stall_pct}%`);
  else if (s.stall_usual) parts.push(`usual ${s.stall_usual[0]}\u2013${s.stall_usual[1]}%`);
  return parts.length ? parts.join(" \u00b7 ") : "of strokes";
}

function effortCard(s, i, rows, sharedTop = null) {
  const { cv, g, text, tile } = cardCanvas();
  const t0 = i.started_at_s ?? 0, t1 = t0 + i.duration_s;
  const strokes = rows.filter((r) => r.t >= t0 - 0.5 && r.t <= t1 && r.force_n && r.force_n.length);
  const P = CARD_P;
  text(`${fmtWhen(s.started_at)} · ROWING`, P, P + 26, 26, C.dim, true);
  text(`I${i.index}${i.intensity ? ` · ${i.intensity}` : ""}`, P, P + 104, 72, C.fg, true);
  text([fmtTime(i.duration_s), `${i.power_w} W`, `${i.stroke_rate_spm} spm`, i.hr_peak ? `\u2665 ${i.hr_peak}` : null]
       .filter(Boolean).join("  \u00b7  "), P, P + 158, 34, C.dim);
  // Every stroke of the effort over the Easy rowing just before it (dashed).
  const box = [P, 240, CARD_W - 2 * P, 620];
  tile(...box);
  const top = sharedTop ?? Math.max(1, ...strokes.flatMap((r) => r.force_n), ...(i.steady_curve || []),
                                    ...(strokes.length ? [] : i.curve || []));
  const yStep = niceStep(top, 7), yMax = Math.ceil(top / yStep) * yStep;  // gridlines every 100 N or so
  const ax = cardAxes(g, text, box, { title: forceTitle(s, " ALONG THE DRIVE"), xMax: 140, yMax, yStep, xStep: 20,
                                      ...curveAxis(s) });
  const path = (curve) => {  // from the catch (0 force) out along the stroke
    g.beginPath(); g.moveTo(ax.X(0), ax.Y(0));
    driveOnly(curve).forEach((v, k) => g.lineTo(ax.X((k + 1) * CM_PER_SAMPLE), ax.Y(v)));
  };
  const easyLen = i.length_cm - (i.length_delta_cm || 0);  // the Easy length the coach judged against
  const shortAt = easyLen * 0.85, cut = strokes.filter((r) => r.length_cm < shortAt);
  // Where the coach saw something, marked on the curve: a shaded stretch of the drive (behind the
  // strokes) with a label along the bottom, where the curves leave room.
  const marks = [];  // [from cm, to cm, label]
  const easyEnd = i.steady_curve && i.steady_curve.length ? driveEnd(i.steady_curve) : driveEnd(i.curve || []);
  // The stall, flagged or small: shaded where it happens, each stalled stroke's flat spot in amber.
  const stalls = !isHandle(s) && (i.transition || i.small_stall || i.habitual_stall)
    ? strokes.map((r) => [r, stallSpan(r.force_n)]).filter(([, sp]) => sp) : [];
  if (stalls.length) {
    const med = (xs) => xs.slice().sort((x, y) => x - y)[Math.floor(xs.length / 2)];
    marks.push([sampleCm(med(stalls.map(([, sp]) => sp[0]))) - 1, sampleCm(med(stalls.map(([, sp]) => sp[1]))) + 1,
                `${i.small_stall ? "small " : ""}stall after the peak (${i.stall_pct}% of strokes${i.habitual_stall ? ", as in Easy" : ""})`]);
  }
  if (i.rating === "short")
    marks.push([sampleCm(easyEnd / 2), sampleCm(easyEnd), `finish ${signed(i.finish_pct, "%")}: less force here than usual`]);
  if (i.legs_late) marks.push([0, sampleCm(easyEnd / 2), "the push came later than in Easy rowing"]);
  if (i.peak_wanders && i.curve) {
    const end = sampleCm(driveEnd(i.curve)), at = i.peak_at_pct / 100 * end, sd = i.peak_spread_pct / 100 * end;
    marks.push([at - sd, at + sd, `peak moved about (\u00b1${Math.round(i.peak_spread_pct)}% of the drive)`]);
  }
  const markRow = (k) => ax.Y(0) - 16 - k * 34;
  marks.forEach(([a, b], k) => {
    g.fillStyle = C.amber; g.globalAlpha = 0.16;
    g.fillRect(ax.X(Math.max(0, a)), ax.y0, ax.X(Math.min(140, b)) - ax.X(Math.max(0, a)), ax.y1 - ax.y0);
    g.globalAlpha = 1;
  });
  g.lineJoin = "round";
  for (const r of strokes) {
    if (r.length_cm < shortAt) continue;
    path(r.force_n); g.strokeStyle = C.blue; g.globalAlpha = 0.45; g.lineWidth = 2.5; g.stroke(); g.globalAlpha = 1;
  }
  for (const r of cut) { path(r.force_n); g.strokeStyle = C.amber; g.lineWidth = 4; g.stroke(); }  // cut short, on top
  if (!strokes.length && i.curve && i.curve.length) {  // no strokes saved: the effort's mean curve
    path(i.curve); g.strokeStyle = C.blue; g.lineWidth = 4; g.stroke();
  }
  for (const [r, [a, b]] of stalls) {  // each stroke's stall, drawn over in amber
    g.beginPath();
    for (let k = a; k <= b; k++) (k === a ? g.moveTo : g.lineTo).call(g, ax.X(sampleCm(k)), ax.Y(r.force_n[k]));
    g.strokeStyle = C.amber; g.lineWidth = 5; g.stroke();
  }
  if (i.steady_curve && i.steady_curve.some((v) => v > 0)) {
    path(i.steady_curve); g.strokeStyle = C.fg; g.lineWidth = 4; g.setLineDash([14, 10]); g.stroke(); g.setLineDash([]);
  }
  const full = strokes.filter((r) => r.length_cm >= shortAt);
  if (full.length >= 3) smoothLine(g, ax, meanCurve(full.map((r) => r.force_n)));  // the average, on top
  if (i.rating === "unknown" && !i.no_reference && !isHandle(s)) {  // the sensor's last sample: the drive went on past it
    const x = ax.X(sampleCm(23));
    g.strokeStyle = C.amber; g.lineWidth = 3; g.setLineDash([10, 8]);
    g.beginPath(); g.moveTo(x, ax.y0 + 70); g.lineTo(x, ax.Y(0)); g.stroke(); g.setLineDash([]);
    text("sensor stops here; the drive goes on", x - 10, ax.y0 + 92, 21, C.amber, true, "right");
  }
  text(strokes.length ? `${strokes.length} strokes, one line each` : `average of ${i.strokes} strokes`,
       box[0] + box[2] - 24, box[1] + 44, 22, C.dim, false, "right");
  let ky = ax.y0 + 30;
  if (full.length >= 3) { text("\u2014\u2014  average of these strokes", ax.x1, ky, 22, AVG_COLOUR, true, "right"); ky += 30; }
  if (i.steady_curve && i.steady_curve.some((v) => v > 0)) {
    text("\u2014 \u2014  Easy rowing just before", ax.x1, ky, 22, C.fg, false, "right"); ky += 30;
  }
  if (cut.length) text(`${cut.length} cut short`, ax.x1, ky, 22, C.amber, true, "right");
  // The labels, one row each from the bottom, under the shaded stretch (kept inside the chart).
  marks.forEach(([a, b, label], k) => {
    g.font = `700 21px system-ui, "DejaVu Sans", sans-serif`;
    const w = g.measureText(label).width, mid = ax.X((Math.max(0, a) + Math.min(140, b)) / 2);
    const x = Math.min(Math.max(mid - w / 2, ax.x0 + 6), ax.x1 - w - 6), y = markRow(k);
    g.fillStyle = C.tile; g.globalAlpha = 0.85; g.fillRect(x - 6, y - 21, w + 12, 28); g.globalAlpha = 1;
    text(label, x, y, 21, C.amber, true);
  });
  if (i.length_delta_cm <= -2 && i.curve && i.steady_curve) {  // shorter strokes: a bracket where the drive ends
    const a = ax.X(sampleCm(driveEnd(i.curve))), b = ax.X(sampleCm(easyEnd)), y = ax.Y(0) - 8 - marks.length * 34 - 26;
    if (b - a > 6) {
      g.strokeStyle = C.amber; g.lineWidth = 3; g.beginPath();
      g.moveTo(a, y - 8); g.lineTo(a, y); g.lineTo(b, y); g.lineTo(b, y - 8); g.stroke();
      text(`${Math.abs(Math.round(i.length_delta_cm))} cm shorter`, b, y - 14, 21, C.amber, true, "right");
    }
  }
  // The numbers the coach judged it by.
  const tiles = [
    isHandle(s) ? ["FINISH", "\u2013", "not judged on a handle", C.dim]
    : i.rating === "unknown"
      ? ["FINISH", "\u2013", i.no_reference ? "no Easy rowing before it" : `not read: ${i.cut_off_pct}% of curves cut off`, C.dim]
      : ["FINISH", signed(i.finish_pct, "%"), `vs ${s.rower ? "the" : "your"} usual ${i.intensity || "effort"}`, ratingColour(i)],
    lengthKnown(i)
      ? ["LENGTH", `${Math.round(i.length_cm)} cm`, `${signed(Math.round(i.length_delta_cm), " cm")} vs Easy`,
         i.length_delta_cm <= -2 ? C.amber : C.fg]
      : ["LENGTH", "\u2013", "not in this export", C.dim],
    i.no_reference
      ? ["CONSISTENCY", "\u2013", "no Easy rowing before it", C.dim]
      : ["CONSISTENCY", i.variation_ratio !== undefined ? `${i.variation_ratio.toFixed(1)}\u00d7` : "\u2013",
         i.variation_ratio !== undefined ? "variation stroke to stroke, vs Easy" : "", i.uneven ? C.amber : C.fg],
    ["STALL AFTER THE PEAK", !isHandle(s) && i.stall_pct !== undefined ? `${i.stall_pct}%` : "\u2013", stallNote(s, i),
     isHandle(s) ? C.dim : i.transition ? C.amber : C.fg],
  ];
  const tw = (CARD_W - 2 * P - 24) / 2, th = 150;
  tiles.forEach(([l, v, sub, colour], k) => {
    const x = P + (k % 2) * (tw + 24), y = 884 + Math.floor(k / 2) * (th + 20);
    tile(x, y, tw, th);
    text(l, x + 24, y + 38, 22, C.dim, true);
    text(v, x + 24, y + 98, 52, colour, true);
    text(sub, x + 24, y + 134, 22, C.dim);
  });
  const hd = isHandle(s);
  const flags = [i.uneven ? "uneven strokes" : null, !hd && i.transition ? "stall after the peak" : null,
                 !hd && i.legs_late ? "late push" : null, !hd && i.rating === "short" ? "finish faded" : null].filter(Boolean);
  const verdict = flags.length ? `Coach: ${flags.join(" \u00b7 ")}`
    : i.rating === "unknown" ? "Coach: nothing flagged" : "Coach: kept its shape";
  text(verdict, P, 1258, 30, flags.length ? C.amber : C.green, true);
  const asides = hd ? ["shape not judged on a handle"]
    : [i.small_stall ? "small stall after the peak" : null,  // under the flag, but not nothing: in grey
       i.habitual_stall ? "stall as in Easy rowing" : null,
       i.rating === "unknown" ? "finish not read" : null].filter(Boolean);
  if (!flags.length && asides.length) {
    g.font = `700 30px system-ui, "DejaVu Sans", sans-serif`;
    text(` \u00b7 ${asides.join(" \u00b7 ")}`, P + g.measureText(verdict).width, 1258, 30, C.dim, true);
  }
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}

// The Easy rowing of a session: every Easy stroke after the warm-up (efforts and the half minute
// after each left out), coloured from early (blue) to late (violet), over the fresh Easy stroke.
const EASY_FROM_S = 120, AFTER_EFFORT_S = 35;
function easyStrokes(s, rows) {
  const easy = (s.power_bands || []).find((b) => b[0] === "Easy");
  const busy = (s.intervals || []).map((i) => [(i.started_at_s ?? 0) - 1, (i.started_at_s ?? 0) + i.duration_s + AFTER_EFFORT_S]);
  const steadyRow = !(s.intervals || []).length;  // no efforts: the whole row is the steady rowing
  return rows.filter((r) => r.t >= EASY_FROM_S && r.force_n && r.force_n.length && r.power_w
                     && (steadyRow || !easy || ((easy[1] ?? 0) <= r.power_w && r.power_w < (easy[2] ?? Infinity)))
                     && !busy.some(([a, b]) => a <= r.t && r.t <= b));
}

function easyCard(s, rows) {
  const strokes = easyStrokes(s, rows);
  if (strokes.length < 20) return null;
  const { cv, g, text, tile } = cardCanvas();
  const P = CARD_P, med = (xs) => xs.slice().sort((a, b) => a - b)[Math.floor(xs.length / 2)];
  const watts = Math.round(med(strokes.map((r) => r.power_w))), minutes = (strokes[strokes.length - 1].t - strokes[0].t) / 60;
  text(`${fmtWhen(s.started_at)} \u00b7 ROWING`, P, P + 26, 26, C.dim, true);
  text(s.drill ? "Drills" : (s.intervals || []).length ? "Easy rowing" : "Steady rowing", P, P + 104, 72, C.fg, true);
  text([`${strokes.length} strokes`, `${watts} W`, `${Math.round(med(strokes.map((r) => r.spm)))} spm`].join("  \u00b7  "),
       P, P + 158, 34, C.dim);
  const box = [P, 240, CARD_W - 2 * P, 620];
  tile(...box);
  const fresh = (s.fresh_easy || {}).curve || [];
  const top = Math.max(1, ...strokes.flatMap((r) => r.force_n), ...fresh);
  const yStep = niceStep(top, 7), yMax = Math.ceil(top / yStep) * yStep;
  const ax = cardAxes(g, text, box, { title: forceTitle(s, " ALONG THE DRIVE"), xMax: 140, yMax, yStep, xStep: 20,
                                      ...curveAxis(s) });
  const path = (curve) => {
    g.beginPath(); g.moveTo(ax.X(0), ax.Y(0));
    driveOnly(curve).forEach((v, k) => g.lineTo(ax.X((k + 1) * CM_PER_SAMPLE), ax.Y(v)));
  };
  const early = [91, 170, 245], late = [181, 140, 255];  // blue to violet
  const t0 = strokes[0].t, span = Math.max(1, strokes[strokes.length - 1].t - t0);
  g.lineWidth = 2; g.globalAlpha = 0.28;
  for (const r of strokes) {
    const f = (r.t - t0) / span, c = early.map((e, k) => Math.round(e + (late[k] - e) * f));
    path(r.force_n); g.strokeStyle = `rgb(${c.join(",")})`; g.stroke();
  }
  g.globalAlpha = 1;
  if (fresh.length) {
    path(fresh); g.strokeStyle = C.fg; g.lineWidth = 4; g.setLineDash([14, 10]); g.stroke(); g.setLineDash([]);
  }
  smoothLine(g, ax, meanCurve(strokes.map((r) => r.force_n)));  // the average, on top
  text("\u2014\u2014  average of these strokes", ax.x1, ax.y0 + 30, 22, AVG_COLOUR, true, "right");
  if (fresh.length) text("\u2014 \u2014  fresh Easy stroke (2\u20138 min)", ax.x1, ax.y0 + 60, 22, C.fg, false, "right");
  // early -> late key
  const kx = ax.x1 - 260, ky = ax.y0 + (fresh.length ? 92 : 62), grad = g.createLinearGradient(kx + 60, 0, kx + 200, 0);
  grad.addColorStop(0, `rgb(${early})`); grad.addColorStop(1, `rgb(${late})`);
  text("early", kx + 50, ky + 8, 22, C.dim, false, "right");
  g.fillStyle = grad; g.fillRect(kx + 60, ky - 4, 140, 10);
  text("late", kx + 210, ky + 8, 22, C.dim);
  text(`over ${Math.round(minutes)} min`, box[0] + box[2] - 24, box[1] + 44, 22, C.dim, false, "right");
  // How it held over the row (the coach's easy_drift: the last 60 Easy strokes against the first).
  const d = s.easy_drift, lens = strokes.map((r) => r.length_cm), hasLen = med(lens) > 0;
  const cutPct = Math.round(100 * strokes.filter((r) => r.force_n[r.force_n.length - 1] >= 0.25 * Math.max(...r.force_n)).length
                            / strokes.length), hasFinish = cutPct < 50;
  const finishOk = !d || !hasFinish || d.finish_pct == null || d.finish_pct > -5;
  const lengthOk = !d || !hasLen || d.length_delta_cm == null || d.length_delta_cm > -2;
  const tiles = [
    ["POWER", `${watts} W`, `median ${(s.intervals || []).length ? "Easy" : "steady"} stroke`, C.fg],
    hasLen ? ["LENGTH", `${Math.round(med(lens))} cm`, fresh.length ? `fresh stroke ${Math.round(s.fresh_easy.length_cm)} cm` : "median", C.fg]
           : ["LENGTH", "\u2013", "not in this export", C.dim],
    hasFinish ? ["FINISH OVER THE ROW", d && d.finish_pct != null ? signed(d.finish_pct, "%") : "\u2013", "last minutes against the first", finishOk ? C.green : C.amber]
              : ["FINISH OVER THE ROW", "\u2013", isHandle(s) ? "not judged on a handle" : `not read: ${cutPct}% of curves cut off`, C.dim],
    hasLen ? ["LENGTH OVER THE ROW", d && d.length_delta_cm != null ? signed(d.length_delta_cm, " cm") : "\u2013", "last minutes against the first", lengthOk ? C.green : C.amber]
           : ["LENGTH OVER THE ROW", "\u2013", "not in this export", C.dim],
  ];
  const tw = (CARD_W - 2 * P - 24) / 2, th = 150;
  tiles.forEach(([l, v, sub, colour], k) => {
    const x = P + (k % 2) * (tw + 24), y = 884 + Math.floor(k / 2) * (th + 20);
    tile(x, y, tw, th);
    text(l, x + 24, y + 38, 22, C.dim, true);
    text(v, x + 24, y + 98, 52, colour, true);
    text(sub, x + 24, y + 134, 22, C.dim);
  });
  const held = finishOk && lengthOk, kind = (s.intervals || []).length ? "Easy" : "Steady";
  const verdict = s.drill ? ["Coach: drills, no force-curve analysis", C.dim]
    : isHandle(s) ? ["Coach: from a SmartRow handle: curve shape not judged", C.dim]
    : !hasFinish && !hasLen ? ["Coach: finish and length not readable from this export", C.dim]
    : !d ? [`Coach: not enough ${kind.toLowerCase()} rowing to compare`, C.dim]
    : held ? [`Coach: ${kind} rowing held its shape`, C.green] : [`Coach: ${kind} rowing faded over the row`, C.amber];
  text(verdict[0], P, 1258, 30, verdict[1], true);
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}

// Over each effort: every effort of 2 min or more against its own first third (coach.over_effort),
// so an effort needs no Easy rowing before it to be judged. The longest one's thirds drawn as curves;
// a row per effort of what changed from its first third to its last.
const THIRD_COLOURS = [C.blue, "#b48cff", AVG_COLOUR];
// Stroke parts (seat sensor and pulley, phases.py): this row's Easy stroke catch to catch, then by
// thirds of the row and against the last seat-timed row; the same colours as the screen's bar.
function partsBar(g, x, y, w, h, rh) {
  const segs = phaseSegments(rh);
  if (!segs) return [];
  let at = x;
  const spans = [];
  for (const [part, share] of segs) {
    g.fillStyle = PHASE_COLOURS[part]; g.fillRect(at, y, Math.max(0, w * share - 2), h);
    spans.push([part, at, at + w * share]); at += w * share;
  }
  const aim = x + w / (1 + 2);  // where the drive would end at 1:2
  g.strokeStyle = C.fg; g.lineWidth = 3; g.beginPath(); g.moveTo(aim, y - 6); g.lineTo(aim, y + h + 6); g.stroke();
  return spans;
}
function partsCard(s) {
  const rh = s.rhythm || {}, easy = rh.easy;
  if (!easy || easy.source !== "seat" || !easy.phases) return null;
  const { cv, g, text, tile } = cardCanvas();
  const P = CARD_P, W = CARD_W - 2 * P, ph = easy.phases;
  const bar = (x) => ({ drive_s: x.drive_s, recovery_s: x.recovery_s, ratio: x.ratio, phases: x.phases });
  text(`${fmtWhen(s.started_at)} · ROWING`, P, P + 26, 26, C.dim, true);
  text("Stroke parts", P, P + 104, 72, C.fg, true);
  text(`Easy rowing at ${Math.round(easy.spm)} spm, catch to catch · 1:${easy.ratio.toFixed(1)}`, P, P + 158, 34, C.dim);
  // This row's stroke, large, with each part's seconds under it.
  tile(P, 230, W, 320);
  const bx = P + 30, bw = W - 60, by = 300, bh = 90;
  text("THIS ROW", bx, 270, 22, C.dim, true);
  const spans = partsBar(g, bx, by, bw, bh, bar(easy));
  const secs = { slack: ph.load, legs: ph.load > 0 ? ph.legs - ph.load : ph.legs, early: -ph.load, body: ph.body,
                 parked: ph.parked, slide: ph.slide };
  const names = { slack: "to load", legs: "legs", early: "arms first", body: "body+arms", parked: "hands away", slide: "slide" };
  let lastRight = -1e9;  // a label that would run into the one before drops to a second line
  spans.forEach(([part, a, b]) => {
    if (b - a < 12) return;
    const mid = (a + b) / 2, low = mid - 60 < lastRight;
    const y = by + bh + (low ? 118 : 40);
    if (low) { g.strokeStyle = C.dim; g.lineWidth = 2; g.beginPath(); g.moveTo(mid, by + bh + 4); g.lineTo(mid, y - 30); g.stroke(); }
    text(`${(secs[part] ?? 0).toFixed(2)} s`, mid, y, 30, C.fg, true, "center");  // as the drive and recovery: they add up
    text(names[part], mid, y + 34, 22, C.dim, false, "center");
    if (!low) lastRight = mid + 60;
  });
  text(`drive ${easy.drive_s.toFixed(2)} s · recovery ${easy.recovery_s.toFixed(2)} s`, bx + bw, 270, 22, C.dim, true, "right");
  // Thirds of the row, and the last row.
  const rowsOf = [...(easy.thirds || []).map((t, k) => [["first third", "middle third", "last third"][k], t]),
                  ...(rh.last && rh.last.phases ? [[`last row${rh.last.session ? ", " + Number(rh.last.session.slice(8, 10)) + " " +
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][Number(rh.last.session.slice(5, 7)) - 1] : ""}`, rh.last]] : [])];
  const ty = 570, rowH = 96;
  tile(P, ty, W, 60 + rowsOf.length * rowH);
  text("OVER THE ROW, AND THE LAST ROW", bx, ty + 40, 22, C.dim, true);
  const LW = 220, sbx = bx + LW, sbw = bw - LW - 150;
  rowsOf.forEach(([label, x], k) => {
    const y = ty + 70 + k * rowH;
    text(label, bx, y + 30, 26, C.fg, true);
    partsBar(g, sbx, y + 8, sbw, 44, bar(x));
    text(`1:${x.ratio.toFixed(1)}`, bx + bw, y + 22, 28, C.fg, true, "right");
    text(`hands away ${x.phases.parked == null ? "–" : x.phases.parked.toFixed(1)} s`, bx + bw, y + 54, 20, C.dim, false, "right");
  });
  // The key.
  const ky = ty + 60 + rowsOf.length * rowH + 50;
  const early = ph.load != null && ph.load <= 0;
  const key = [["slack", "legs, before the handle takes load"], ["legs", "legs"], ["body", "body and arms"],
               ["parked", "hands away and body over, seat still"], ["slide", "slide"],
               ...(early ? [["early", "handle loaded before the seat moved"]] : []), ["aim", "where the drive would end at the aim for this rate"]];
  key.forEach(([part, label], k) => {
    const x = P + (k % 2) * (W / 2), y = ky + Math.floor(k / 2) * 44;
    if (part === "aim") {
      g.strokeStyle = C.fg; g.lineWidth = 3; g.beginPath(); g.moveTo(x + 17, y - 18); g.lineTo(x + 17, y + 14); g.stroke();
    } else { g.fillStyle = PHASE_COLOURS[part]; g.fillRect(x, y - 14, 34, 24); }
    text(label, x + 48, y + 6, 22, C.dim);
  });
  // The coach's line: what moved, else how it stands.
  const said = [...(rh.card_lines || []), ...(s.findings || [])];  // older rows: in the findings
  const f = said.find((x) => x.startsWith("Since the last row"))
    || said.find((x) => x.startsWith("Over the row"))
    || (ph.load != null && ph.load <= 0 ? "Handle loaded before the seat moved: push with the legs first." : null);
  const verdict = ph.load != null && ph.load <= 0 ? ["Coach: arms or back first, push with the legs first", C.amber]
    : f ? [`Coach: ${f.replace(/\.$/, "").replace(" (Easy)", "").replace("parked after the finish", "parked")}`, C.fg] : [`Coach: parked ${ph.parked?.toFixed(1) ?? "–"} s after the finish, ` +
                                                     `1:${easy.ratio.toFixed(1)}`, C.fg];
  g.font = "700 28px system-ui, sans-serif";  // up to three lines, broken between the items
  const lines = [""];
  for (const part of verdict[0].replace(/([,:]) /g, "$1\u0000").split("\u0000")) {  // (no lookbehind: older Safari)
    const tryLine = lines[lines.length - 1] ? `${lines[lines.length - 1]} ${part}` : part;
    if (g.measureText(tryLine).width > W && lines[lines.length - 1]) lines.push(part);
    else lines[lines.length - 1] = tryLine;
  }
  const shown = lines.slice(0, 3);
  shown.forEach((l, k) => text(l, P, 1268 - (shown.length - 1 - k) * 36, 28, verdict[1], true));
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}
function overCard(s) {
  const efforts = (s.intervals || []).filter((i) => i.over);
  if (!efforts.length) return null;
  const { cv, g, text, tile } = cardCanvas();
  const P = CARD_P, star = efforts.reduce((a, b) => (b.duration_s > a.duration_s ? b : a));
  const T = star.over.thirds;
  text(`${fmtWhen(s.started_at)} · ROWING`, P, P + 26, 26, C.dim, true);
  text(efforts.length === 1 ? `Over I${star.index}` : "Over each effort", P, P + 104, 72, C.fg, true);
  text(efforts.length === 1 ? "its last third against its first" : "each effort’s last third against its first",
       P, P + 158, 34, C.dim);
  // The table is as tall as its rows; the chart takes the rest.
  const rowH = Math.min(58, (1210 - 640 - 84) / efforts.length), th = 84 + efforts.length * rowH, ty = 1210 - th;
  const box = [P, 240, CARD_W - 2 * P, ty - 24 - 240];
  tile(...box);
  const top = Math.max(1, ...T.flatMap((t) => t.curve)) * 1.3;  // room above the curves for the key
  const yStep = niceStep(top, 6), yMax = Math.ceil(top / yStep) * yStep;
  const ax = cardAxes(g, text, box, { title: `I${star.index}${star.intensity ? ` ${star.intensity.toUpperCase()}` : ""} · ` +
                                       forceTitle(s, ", BY THIRDS"), xMax: 140, yMax, yStep, xStep: 20,
                                      ...curveAxis(s) });
  T.forEach((t, k) => smoothLine(g, ax, t.curve, THIRD_COLOURS[k]));
  const names = ["first third", "middle", "last third"];
  T.forEach((t, k) => text(`——  ${names[k]} · ${Math.round(t.power_w)} W${t.peak_n != null ? ` · peak ${t.peak_n} N` : ""}`,
                           ax.x1, ax.y0 + 30 + k * 30, 22, THIRD_COLOURS[k], true, "right"));
  // The table: what changed, first third to last.
  const drive = efforts.some((i) => i.over.change.drive_s != null);
  const cols = [["POWER", (c) => [signed(Math.round(c.power_pct), "%"), "power fell"]],
                ["PEAK", (c) => [signed(Math.round(c.peak_pct), "%"), null]],
                ["RATE", (c) => [signed(Number(c.spm.toFixed(1))).replace(/^([+\u2212]\d+)$/, "$1.0"), null]],
                ["FINISH", (c) => [c.finish_pct == null ? "–" : signed(Math.round(c.finish_pct), "%"), "finish faded"]],
                ["STALL", (c, t) => [`${t[0].stall_pct}→${t[2].stall_pct}%`, "stall grew"]],
                ...(drive ? [["DRIVE", (c) => [c.drive_s == null ? "–" : signed(Number(c.drive_s.toFixed(2)), " s"), null]]]
                          : [["LENGTH", (c) => [c.length_cm == null ? "–" : signed(Math.round(c.length_cm), " cm"), "strokes shorter"]]])];
  tile(P, ty, CARD_W - 2 * P, th);
  const LABEL_W = 170, x0 = P + 24, colW = (CARD_W - 2 * P - 48 - LABEL_W) / cols.length;
  const cx = (k) => x0 + LABEL_W + (k + 0.6) * colW;  // centred in their columns, nudged right
  text("EFFORT", x0, ty + 40, 20, C.dim, true);
  cols.forEach(([l], k) => text(l, cx(k), ty + 40, 20, C.dim, true, "center"));
  const size = Math.min(28, Math.round(rowH * 0.5));
  efforts.forEach((i, r) => {
    const y = ty + 64 + (r + 0.65) * rowH, slipped = i.over.slipped;
    text(`I${i.index}  ${fmtTime(i.duration_s)}`, x0, y, size, i.over.built ? C.fg : i.over.held ? C.green : C.amber, true);
    cols.forEach(([, f], k) => {
      const [v, flag] = f(i.over.change, i.over.thirds);
      text(v, cx(k), y, size, flag && slipped.includes(flag) ? C.amber : C.fg, flag && slipped.includes(flag), "center");
    });
  });
  const faded = efforts.filter((i) => !i.over.held && !i.over.built), built = efforts.filter((i) => i.over.built);
  const verdict = !faded.length && built.length === efforts.length
    ? [`Coach: ${efforts.length === 1 ? "a build" : "builds"}, power rising by design: not judged for holding`, C.fg]
    : !faded.length ? [`Coach: ${built.length ? efforts.filter((i) => !i.over.built).map((i) => `I${i.index}`).join(", ")
                               : efforts.length === 1 ? "it" : efforts.length === 2 ? "both" : "every one"} held` +
                       (built.length ? ` · ${built.map((i) => `I${i.index}`).join(", ")} built` : ""), C.green]
    : [`Coach: ${faded.slice(0, 3).map((i) => `I${i.index} ${i.over.slipped.join(", ")}`).join(" · ")}` +
       (faded.length > 3 ? ` · ${faded.length - 3} more` : ""), C.amber];
  text(verdict[0], P, 1258, 30, verdict[1], true);
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}

// A ladder: steady steps, each a set power above the one before (steps.find_ladders). Each step's
// average stroke, coloured from the first (blue) to the last (pink); a row per step; how the extra power came.
function ladderCard(s, lad, k, n) {
  const { cv, g, text, tile } = cardCanvas();
  const P = CARD_P, st = lad.steps, c = lad.change;
  const mix = (f) => { const a = [90, 165, 240], b = [255, 111, 174];
    return `rgb(${a.map((v, j) => Math.round(v + (b[j] - v) * f)).join(",")})`; };
  const colour = (j) => mix(st.length > 1 ? j / (st.length - 1) : 0);
  text(`${fmtWhen(s.started_at)} \u00b7 ROWING`, P, P + 26, 26, C.dim, true);
  text(n > 1 ? `Ladder ${k + 1} of ${n}` : "Ladder", P, P + 104, 72, C.fg, true);
  text(`${st.length} steps, ${Math.round(st[0].power_w)} \u2192 ${Math.round(st[st.length - 1].power_w)} W \u00b7 ` +
       `${fmtTime(lad.start_s)}\u2013${fmtTime(lad.end_s)}`, P, P + 158, 34, C.dim);
  const rowH = Math.min(58, (1210 - 640 - 84) / st.length), th = 84 + st.length * rowH, ty = 1210 - th;
  const box = [P, 240, CARD_W - 2 * P, ty - 24 - 240];
  tile(...box);
  const top = Math.max(1, ...st.flatMap((x) => x.curve)) * 1.3;  // room for the key
  const yStep = niceStep(top, 6), yMax = Math.ceil(top / yStep) * yStep;
  const ax = cardAxes(g, text, box, { title: forceTitle(s, ", EACH STEP\u2019S AVERAGE STROKE"), xMax: 140, yMax, yStep, xStep: 20,
                                      ...curveAxis(s) });
  st.forEach((x, j) => x.curve.length && smoothLine(g, ax, x.curve, colour(j)));
  // the key: one coloured label per step, in a row along the top
  g.font = `700 22px system-ui, "DejaVu Sans", sans-serif`;
  const labels = st.map((x) => `${Math.round(x.power_w)} W`), gap = 22;
  let kx = ax.x1 - labels.reduce((w, l) => w + g.measureText(l).width + gap, -gap);
  labels.forEach((l, j) => { text(l, kx, box[1] + 92, 22, colour(j), true); kx += g.measureText(l).width + gap; });
  // the table
  const wb = s.wbal && s.wbal.series && s.wbal.min_pct < WBAL_SHOW_PCT ? s.wbal : null;
  const wbAt = (t) => { if (!wb) return null; const p = wb.series.reduce((a, b) => Math.abs(b[0] - t) < Math.abs(a[0] - t) ? b : a);
    return p ? Math.round(p[1]) : null; };
  const dash = "\u2013";
  const cols = [["POWER", (x) => `${Math.round(x.power_w)} W`], ["HR", (x) => x.hr_end ?? dash],
                ["RATE", (x) => x.spm.toFixed(1)],
                ...(st.some((x) => x.drive_s != null) ? [["DRIVE", (x) => x.drive_s != null ? `${x.drive_s.toFixed(2)} s` : dash]] : []),
                ...(st.some((x) => x.peak_n != null) ? [["PEAK", (x) => x.peak_n != null ? `${x.peak_n} N` : dash]] : []), ["STALL", (x) => x.stall_pct != null ? `${x.stall_pct}%` : dash],
                ...(wb ? [["W\u2032BAL", (x) => `${wbAt(x.end_s)}%`]] : [])];
  tile(P, ty, CARD_W - 2 * P, th);
  const LABEL_W = 150, x0 = P + 24, colW = (CARD_W - 2 * P - 48 - LABEL_W) / cols.length;
  const cx = (j) => x0 + LABEL_W + (j + 0.6) * colW;
  text("STEP", x0, ty + 40, 20, C.dim, true);
  cols.forEach(([l], j) => text(l, cx(j), ty + 40, 20, C.dim, true, "center"));
  const size = Math.min(28, Math.round(rowH * 0.5));
  st.forEach((x, r) => {
    const y = ty + 64 + (r + 0.65) * rowH;
    text(fmtTime(x.start_s), x0, y, size, colour(r), true);
    cols.forEach(([, f], j) => text(String(f(x)), cx(j), y, size, C.fg, false, "center"));
  });
  const verdict = !lad.up ? `Coach: stepping down, power ${signed(c.power_pct, "%")}`
    : c.peak_pct == null ? `Coach: power ${signed(c.power_pct, "%")}, rate ${signed(c.spm_pct, "%")}`
    : c.by === "rate" ? `Coach: mostly stroke rate (${signed(c.spm_pct, "%")}), peak force ${signed(c.peak_pct, "%")}`
    : c.by === "force" ? `Coach: mostly force (peak ${signed(c.peak_pct, "%")}), stroke rate ${signed(c.spm_pct, "%")}`
    : `Coach: power from rate (${signed(c.spm_pct, "%")}) and force (${signed(c.peak_pct, "%")}) alike`;
  text(verdict, P, 1258, 30, C.fg, true);
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}

// The last picture: what the words and numbers on the others mean, for someone who doesn't row.
// The effort levels come from this session's bands (in watts), set from one number: the middle of
// the Challenging zone (the FTP intervals.icu holds; "FTP" alone is loosely defined in rowing).
// First person for your own sessions; a session with a "rower" (someone else's rows, replayed) is
// described neutrally.
function glossary(s) {
  const my = s.rower ? "the rower\u2019s" : "my";
  const band = (name) => (s.power_bands || []).find((b) => b[0] === name);
  const w = (name) => {
    const b = band(name);
    if (!b) return null;
    return b[1] == null ? `under ${b[2]}\u00a0W` : b[2] == null ? `over ${b[1]}\u00a0W` : `${b[1]}\u2013${b[2]}\u00a0W`;
  };
  const levels = ["Recovery", "Easy", "Moderate", "Challenging", "Max"]
    .map((n) => [n, w(n)]).filter(([, v]) => v).map(([n, v]) => `${n} ${v}`).join(", ");
  return [
    ["The drive", C.fg, "The pull: from the catch (knees up, arms out) to the finish (legs flat, handle at the body). " +
      "Measured in cm of handle travel."],
    ["Force curve", C.blue, "How hard the handle is pulled at each point of the drive" +
      (s.force_relative ? "; this rower gives no unit with it. " : ", in newtons (100\u00a0N is about 10\u00a0kg). ") + "A thin line per stroke; pink: their average, smoothed for reading; dashed: the average Easy " +
      "stroke it is compared with."],
    ["Effort levels", C.fg, (s.ftp
      ? `${levels}. The names follow Peloton\u2019s; the watts are what count.`
      : `Set from ${my} Easy pace.`) +
      // How long each level is meant to be holdable, from Peloton's own class plans (555 classes:
      // tools/peloton_plans.py): the ceilings, though classes mostly use shorter blocks.
      " Each is meant to be holdable for about: Easy an hour; Moderate 20–30 min (a 5K); " +
      "Challenging 8–10 min (a 2K), though classes mostly use it for 30 s to 2 min; " +
      "Max a minute at most, usually short sprints. In most rowing programmes the stroke rate rises only a little " +
      "with effort (steady about 18\u201322\u00a0spm, hard efforts mid-to-high 20s): the extra power comes from a harder push. " +
      "I1, I2: each harder effort, found by the coach."],
    ...(s.workout ? [["Workout", PLAN_COLOUR, `A planned workout (${s.workout.name}), followed step by step: its targets are ` +
      "the dashed line. A step is on target when its average power is within " +
      `${(s.workout.tolerance || {}).pct ?? 5}% of the target, leaving out its first ${(s.workout.tolerance || {}).settle_s ?? 8} s ` +
      "(the change of pace); \u201con target\u201d % is the share of its strokes that were."]] : []),
    ["Finish", C.fg, `Share of the force in the second half of the drive, against ${my} usual at that level. ` +
      "\u22125% means 5% less there; within 5% is normal. A fading finish is the classic sign of tiring. " +
      "It is not a call for a later peak: an early, quickly building force is what works (Kleshnev); this only says " +
      "whether the end of the drive held up."],
    ["Length", C.fg, (s.avg_length_cm ?? 1) > 0 ? "How far the handle travels each stroke, against the Easy rowing just before."
      : "How far the handle travels each stroke. Not in this export, so not shown."],
    ["Consistency", C.fg, "How much the curve changes from stroke to stroke, as a multiple of Easy rowing: " +
      "1.0\u00d7 is as steady as Easy; from 1.4\u00d7 the coach calls it uneven."],
    ["Stall after the peak", C.amber, "The force stops falling for a moment just after the peak, then falls again: " +
      "a hitch at a handover, legs to back or back to arms. Shaded on the curve; flagged from 25% of strokes, " +
      "small from 10%. For legs to back, Kleshnev's advice: legs first, and open the body from about square knees " +
      "(the handle over the feet), not before."],
    ["Over the effort", C.fg, "An effort of 2\u00a0min or more against its own first third: did power, finish, length " +
      "or the stall slip by the end? Needs no Easy rowing, so a race or a hard start is judged too."],
    ...(s.rhythm ? [["Rhythm", C.fg, "Drive time against recovery time. 1:2 means the recovery takes twice as long " +
      "as the drive, the usual aim at low rates; at higher rates it shortens. " +
      (((s.rhythm.easy || {}).source === "seat")
        ? "Timed with the seat sensor and the pulley: the drive from the seat leaving the front to the load ending " +
          "(the paddle running on; the hands reach the body about 0.1\u20130.2\u00a0s later), the recovery from there " +
          "to the next catch. On the screen\u2019s bar: legs (dark blue until the " +
          "handle takes load), body and arms (light blue), parked after the finish (grey: hands away and body over " +
          "before the knees rise), the slide (dark grey)."
        : s.rower ? "" : "The drive is estimated from the pulley\u2019s drive signal, to about 0.1\u00a0s over many strokes.")]] : []),
    ...((s.ladders || []).length ? [["Ladder", C.fg, "Steady steps, each a set power above the one before. Per step: " +
      "where the extra power came from (stroke rate, force, drive time) and how heart rate followed."]] : []),
    ...(s.wbal && s.wbal.min_pct < WBAL_SHOW_PCT ? [["W\u2032bal", AVG_COLOUR, `What is left of W\u2032 (${(s.wbal.w_prime / 1000).toFixed(1)}\u00a0kJ), the work ` +
      "that can be done above threshold power. It drains above threshold, and refills below it, slower as it " +
      "fills (Skiba)."]] : []),
    ["Late push", C.fg, "The peak force comes later in the drive than in Easy rowing: the legs pushed late, or " +
      "hardly at all and the back and arms did the work. Kleshnev names the two faults ergometer rowing breeds: the " +
      "body opening early with a slow leg push, and a soft catch with a late peak."],
    ["Colours", C.green, "Green: as it should be. Amber: worth a look. Red: clearly off."],
  ];
}
// Under the list: what the pulley can and can't tell, and what tells the rest.
const glossaryNote = (s) => (isHandle(s) ? "These curves come from a SmartRow handle, recorded differently from the " +
  "pulley's: the coach's shape checks (finish, stall after the peak) were built on the pulley, so they aren't judged here. " :
  (s.intervals || []).some((i) => i.rating === "unknown" && !i.no_reference)
  ? "Here the sensor stops at about 140 cm of handle travel, before the end of this drive, so the finish isn't read. " : "") +
  `All of this comes from the ${s.rower ? "SmartRow sensor" : "pulley"} alone: it measures how hard and how far the handle is ` +
  "pulled, not which muscles pull it. An early pull with the arms, say, shows only as a curve of a different shape. " +
  (s.rower ? "Filming a row side-on is what ties the curves to the body."
           : "Filming my rows side-on is what ties the curves to the body: it\u2019s how my stall was traced to the " +
             "legs-to-back handover.");

function glossaryCard(s) {
  const { cv, g, text } = cardCanvas();
  const P = CARD_P, width = CARD_W - 2 * P;
  text("HOW TO READ THESE CARDS", P, P + 26, 26, C.dim, true);
  text("Rowing, in a few words", P, P + 100, 60, C.fg, true);
  const wrap = (t, size) => {
    g.font = `${size}px system-ui, "DejaVu Sans", sans-serif`;
    const lines = []; let line = "";
    for (const w of t.split(" ")) {
      const next = line ? `${line} ${w}` : w;
      if (g.measureText(next).width > width && line) { lines.push(line); line = w; } else line = next;
    }
    return line ? [...lines, line] : lines;
  };
  // The largest text that fits above the credit (more entries, or a longer note, shrink it a little).
  const items = glossary(s), note = glossaryNote(s);
  const height = (z) => items.reduce((h, [, , def]) => h + (z + 6) + wrap(def, z - 3).length * (z + 2) + 10, 0)
                         + 6 + wrap(note, z - 4).length * (z + 2);
  let z = 26;
  while (z > 19 && P + 168 + height(z) > CARD_H - 70) z--;
  let y = P + 168;
  for (const [term, colour, def] of items) {
    text(term, P, y, z, colour, true);
    y += z + 6;
    for (const l of wrap(def, z - 3)) { text(l, P, y, z - 3, C.dim); y += z + 2; }
    y += 10;
  }
  y += 6;
  g.fillStyle = C.tile; g.fillRect(P, y - 26, width, 2);
  for (const l of wrap(note, z - 4)) { text(l, P, y + 8, z - 4, C.fg); y += z + 2; }
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}

function sessionCard(s, rows) {
  const { cv, g, text, tile } = cardCanvas();
  const P = CARD_P, iv = s.intervals || [], hr = s.heart_rate;
  text("ROWING SESSION", P, P + 26, 26, C.dim, true);
  text(fmtWhen(s.started_at), P, P + 96, 60, C.fg, true);
  const stats = [["TIME", fmtTime(s.rowing_s)], ["DISTANCE", fmtKm(s.distance_m)], ["AVERAGE", `${s.avg_power_w} W`],
                 hr ? ["HEART RATE", `${hr.avg}/${hr.max}`] : ["EFFORTS", `${iv.length}`]];
  const sw = (CARD_W - 2 * P - 3 * 16) / 4;
  stats.forEach(([l, v], k) => {
    const x = P + k * (sw + 16); tile(x, 184, sw, 112);
    text(l, x + 18, 220, 20, C.dim, true); text(v, x + 18, 274, 38, C.fg, true);
  });
  // Power, pace, stroke rate and heart rate through the row, each averaged over SMOOTH_S (single
  // strokes scatter), efforts shaded, one time axis (labelled on the last chart); each effort named
  // on the power chart in the coach's verdict colour. Pace is from the averaged power, by Concept2's
  // formula (as in the activity file), drawn faster upwards.
  const SMOOTH_S = 10;
  const tEnd = Math.max(s.rowing_s || 0, ...rows.map((r) => r.t), 1), minutes = tEnd / 60;
  const smooth = (key) => rows.filter((r) => r[key] > 0).map((r, k, all) => {
    const near = all.filter((x) => Math.abs(x.t - r.t) <= SMOOTH_S / 2);
    return [r.t, near.reduce((a, x) => a + x[key], 0) / near.length];
  });
  const flagged = (i) => i.uneven || i.transition || i.legs_late || i.rating === "short";
  const xStep = niceStep(minutes, 5), xFmt = (v) => v + xStep > minutes ? `${Math.round(v)} min` : `${Math.round(v)}`;
  const chart = (box, values, colour, title, { fromZero = false, names = false, minStep = 0, yFmt, showX = false,
                                               bands = [], range = null, plan = [] } = {}) => {
    tile(...box);
    const vs = [...values.map((v) => v[1]), ...plan.map((p) => p.target_w)];
    const hi = Math.max(...vs), lo = fromZero ? 0 : Math.min(...vs);
    const yStep = range ? range[2] : Math.max(minStep, niceStep(hi - lo || 1, 3));
    const yMin = range ? range[0] : Math.floor(lo / yStep) * yStep;
    const yMax = range ? range[1] : Math.max(Math.ceil(hi / yStep) * yStep, yMin + yStep);  // every reading the same: still a span
    const ax = cardAxes(g, text, box, { title, xMax: minutes, yMin, yMax, yStep, xStep, xFmt, showX, gutter: GUTTER,
                                        ...(yFmt ? { yFmt } : {}) });
    for (const z of bands) {  // zones: faint horizontal bands, named in the margin on the right where there's room
      const top = ax.Y(Math.min(z.hi ?? yMax, yMax)), bottom = ax.Y(Math.max(z.lo ?? yMin, yMin));
      if (bottom - top < 2) continue;
      g.fillStyle = z.colour; g.globalAlpha = 0.26; g.fillRect(ax.x0, top, ax.x1 - ax.x0, bottom - top); g.globalAlpha = 1;
      if (bottom - top >= 15) text(z.name, ax.x1 + 10, (top + bottom) / 2 + 6, 17, z.colour, true);
    }
    for (const i of iv) {  // efforts
      const a = ax.X((i.started_at_s ?? 0) / 60), b = ax.X(((i.started_at_s ?? 0) + i.duration_s) / 60);
      g.fillStyle = C.fg; g.globalAlpha = bands.length ? 0.1 : 0.12; g.fillRect(a, ax.y0, b - a, ax.y1 - ax.y0); g.globalAlpha = 1;
      if (names) text(`I${i.index}`, (a + b) / 2, ax.y0 - 8, 20, flagged(i) ? C.amber : C.green, true, "center");
    }
    g.beginPath(); values.forEach(([t, v], k) => k ? g.lineTo(ax.X(t / 60), ax.Y(v)) : g.moveTo(ax.X(t / 60), ax.Y(v)));
    g.strokeStyle = colour; g.lineWidth = 3; g.lineJoin = "round"; g.stroke();
    if (plan.length) {  // a planned workout's targets: a dashed line, step by step
      g.beginPath();
      plan.forEach((p, k) => {
        const a = ax.X(p.start_s / 60), b = ax.X(Math.min(p.end_s, tEnd) / 60), y = ax.Y(p.target_w);
        if (k && plan[k - 1].end_s === p.start_s) g.lineTo(a, y); else g.moveTo(a, y);
        g.lineTo(b, y);
      });
      g.strokeStyle = PLAN_COLOUR; g.lineWidth = 3; g.setLineDash([12, 8]); g.stroke(); g.setLineDash([]);
    }
  };
  const W = CARD_W - 2 * P, power = smooth("power_w"), hrValues = smooth("heart_rate"), withHr = hrValues.length > 0;
  // pace per 500 m from power (Concept2: watts = 2.80 / (s per m)^3), negated so faster is higher
  const pace = power.filter(([, w]) => w > 20).map(([t, w]) => [t, -500 * Math.cbrt(2.8 / w)]);
  const paceFmt = (v) => { const sec = Math.round(-v); return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`; };
  // Zone shading: power and pace by the coach's intensity bands (from your FTP), heart rate by your
  // intervals.icu zones; each in order from grey (easiest) to red and beyond.
  const ZONE = [C.dim, C.blue, C.green, C.amber, "#f0883e", C.red, "#d860a8"];
  const zoneColours = (n) => n <= 5 ? [C.dim, C.blue, C.green, C.amber, C.red].slice(0, n) : ZONE.slice(0, n);
  const pb = s.power_bands || [], pbColours = zoneColours(pb.length);
  const powerBands = pb.map(([name, lo, hi], k) => ({ name, lo, hi, colour: pbColours[k] }));
  const toPace = (w) => w ? -500 * Math.cbrt(2.8 / w) : null;
  const paceBands = powerBands.map((z) => ({ ...z, lo: toPace(z.lo), hi: z.hi ? toPace(z.hi) : null }));
  const hz = s.heart_rate && s.hr_zones && s.hr_zones.tops ? s.hr_zones.tops : [], hzColours = zoneColours(hz.length);
  const hrBands = hz.map((top, k) => ({ name: `Z${k + 1}`, lo: k ? hz[k - 1] : null, hi: k === hz.length - 1 ? null : top,
                                        colour: hzColours[k] }));
  // W'bal, when there's a W' and it was used: otherwise a flat line in place of the pace chart says nothing
  const wb = s.wbal && s.wbal.series && s.wbal.series.length && s.wbal.min_pct < WBAL_SHOW_PCT ? s.wbal : null;
  const heights = withHr ? [270, 190, 170, 220] : [320, 240, 260];
  // A margin on the right for the zone names, the same on every chart so the time axes line up.
  const GUTTER = powerBands.length || hrBands.length ? 136 : 44;
  let y = 316;
  const plan = ((s.workout && s.workout.steps) || []).filter((p) => p.target_w !== null && p.target_w !== undefined);
  chart([P, y, W, heights[0]], power, C.fg, "POWER (W) \u00b7 efforts shaded" + (plan.length ? " \u00b7 plan dashed" : ""),
        { fromZero: true, names: true, bands: powerBands, plan });
  y += heights[0] + 16;
  if (wb) {  // W'bal in place of pace (pace is the power chart again, in other units)
    chart([P, y, W, heights[1]], wb.series, AVG_COLOUR, `W\u2032BAL (%) \u00b7 W\u2032 ${(wb.w_prime / 1000).toFixed(1)} kJ`,
          { range: [0, 100, 50] });
    const ly = y + 70 + (heights[1] - 70 - 22) * (1 - wb.min_pct / 100);
    text(`lowest ${wb.min_pct}%`, P + W - GUTTER + 10, Math.min(ly + 6, y + heights[1] - 16), 17, AVG_COLOUR, true);
  } else chart([P, y, W, heights[1]], pace, C.fg, "PACE (/500 m)", { minStep: 30, yFmt: paceFmt, bands: paceBands });
  y += heights[1] + 16;
  chart([P, y, W, heights[2]], smooth("spm"), C.fg, "STROKE RATE (spm)", { minStep: 5, showX: !withHr });
  y += heights[2] + 16;
  if (withHr) { chart([P, y, W, heights[3]], hrValues, hrBands.length ? C.fg : C.red, "HEART RATE (bpm)", { showX: true, bands: hrBands }); y += heights[3] + 16; }
  let x = P;  // the note, in pieces (the colour words in their colours)
  for (const [t, colour, bold] of [[`${SMOOTH_S}-second averages \u00b7 I1, I2\u2026 `, C.dim, false],
                                   ["green", C.green, true], [" clean strokes, ", C.dim, false],
                                   ["amber", C.amber, true], [" see its effort card", C.dim, false]]) {
    text(t, x, y + 26, 22, colour, bold); x += g.measureText(t).width;
  }
  text(CARD_CREDIT, CARD_W - P, CARD_H - 30, 22, C.dim, false, "right");
  return cv;
}

// For who can't see them: the pictures carry their own titles
const PICTURE_TITLES = { summary: "Summary", session: "Over the session", workout: "Workout", easy: "Easy rowing",
                         over: "Over each effort", parts: "Stroke parts", guide: "How to read them" };
const pictureTitle = (name) => PICTURE_TITLES[name] || name.replace(/^I(?=\d)/, "Interval ").replace(/^ladder/, "Ladder ").trim();
let pictureFiles = [];
async function openPictures() {
  if (!openSession) return;
  const s = openSession;
  let rows = [];
  try {
    const r = await fetch(`/strokes/${s.id}.json`, { cache: "no-store" });
    if (r.ok) rows = (await r.json()) || [];  // one object per stroke (sessions.STROKE_COLUMNS)
  } catch (e) { /* no strokes saved: the cards draw what the summary has */ }
  // The session card needs the strokes (older sessions have none saved); the effort cards fall back
  // to the summary's mean curve.
  const easy = rows.length ? easyCard(s, rows) : null;
  const cards = [["summary", summaryCard(s)], ...(rows.length ? [["session", sessionCard(s, rows)]] : []),
                 ...(s.workout && s.workout.steps && s.workout.steps.length ? [["workout", workoutCard(s)]] : []),
                 ...(easy ? [["easy", easy]] : []),
                 ...(s.intervals || []).map((i) => [`I${i.index}`, effortCard(s, i, rows, effortCardTop(s, rows))]),
                 ...(overCard(s) ? [["over", overCard(s)]] : []),
                 ...(partsCard(s) ? [["parts", partsCard(s)]] : []),
                 ...(s.ladders || []).map((lad, k, all) => [`ladder${all.length > 1 ? k + 1 : ""}`, ladderCard(s, lad, k, all.length)]),
                 ["guide", glossaryCard(s)]];
  pictureFiles = cards.map(([name, cv]) => ({ name: `rowing-${s.id}-${name}.png`, title: pictureTitle(name),
                                              url: cv.toDataURL("image/png") }));
  $("picList").innerHTML = pictureFiles.map((f) =>
    `<img src="${f.url}" alt="${f.title}, ${fmtWhen(s.started_at)}">`).join("");
  show("pictures");
  $("pictures").scrollTop = 0;
  $("picBack").focus({ preventScroll: true });
}
function savePictures() {
  // One download at a time, a moment apart: browsers block a burst of downloads from one click,
  // and iPhone Safari saves only the first. Press and hold a picture there (the hint on the page).
  pictureFiles.forEach((f, k) => setTimeout(() => {
    const a = document.createElement("a");
    a.href = f.url; a.download = f.name;
    document.body.appendChild(a); a.click(); a.remove();
  }, k * 600));
}
$("toPictures").addEventListener("click", openPictures);
$("picSave").addEventListener("click", savePictures);
$("picBack").addEventListener("click", () => { show("session"); $("toPictures").focus({ preventScroll: true }); });

// ------------------------------------------------------------------ floating window (Picture-in-Picture)
// The coach is drawn onto a canvas, and the canvas is played as a live video in the
// browser's Picture-in-Picture window, which stays on top of other apps. Whether it keeps
// updating while another app is in front depends on the browser: worth a test.

const pipCanvas = document.createElement("canvas");
// The window keeps the shape of the picture: wide (5:4) or tall (4:5); Android lets you move it and
// pinch it bigger or smaller, in that shape. The Shape button switches (remembered on this device).
// "half": almost square, to fill half of a landscape tablet (the Lenovo: the left half beside SmartRow).
const PIP_SHAPES = { wide: [480, 384], tall: [384, 480], half: [480, 490] };
let pipShape = "wide";
try { const saved = localStorage.getItem("pipShape"); if (saved in PIP_SHAPES) pipShape = saved; } catch (e) { /* private mode */ }
function setPipSize() { [pipCanvas.width, pipCanvas.height] = PIP_SHAPES[pipShape]; }
setPipSize();
const pipVideo = $("pipVideo");
const pipSupported = !!pipCanvas.captureStream &&
  ((document.pictureInPictureEnabled && pipVideo.requestPictureInPicture) || pipVideo.webkitSetPresentationMode);
let pipOn = false;

function drawPip() {
  if (!pipOn) return;
  drawPipView();
  const cd = countdown(state);
  if (cd) drawCountdown(pipCanvas.getContext("2d"), pipCanvas.width, pipCanvas.height, cd);
}

function drawPipView() {
  const g = pipCanvas.getContext("2d"), W = pipCanvas.width, H = pipCanvas.height, st = state;
  g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
  const text = (t, x, y, size, colour, align = "left", bold = true) => {
    g.font = `${bold ? "700 " : ""}${size}px system-ui, sans-serif`; g.fillStyle = colour; g.textAlign = align;
    g.textBaseline = "middle"; g.fillText(t, x, y);
  };
  const box = (y, h, colour, r = 10) => { g.fillStyle = colour; g.beginPath(); g.roundRect(10, y, W - 20, h, r); g.fill(); };
  const fit = (t, size, maxW, bold = true) => {  // the largest size up to `size` at which t fits maxW
    g.font = `${bold ? "700 " : ""}${size}px system-ui, sans-serif`;
    const w = g.measureText(t).width;
    return w > maxW ? Math.max(10, Math.floor(size * maxW / w)) : size;
  };
  // Out of reach, the last numbers are not shown as if they were live (19 Dec 2026: the floating window
  // kept 114 W and LOOKS GOOD while the page said "Can't reach the Pi")
  if (failures >= 3) { text("Can't reach the Pi", W / 2, H / 2, 32, C.red, "center"); return; }
  if (!st || st.stage === null || st.age_s > STALE_S) { text("Oarlink not running", W / 2, H / 2, 32, C.red, "center"); return; }
  const coach = st.coach, live = coach && coach.live, last = coach && coach.last;
  const m = withSession(st), rowing = !!st.rowing;
  // The bottom line: time since the first stroke and heart rate, on every view.
  // (heart rate only when it has no zone bar above)
  const session = (m.elapsed_s ? `⏱ ${fmtTime(m.elapsed_s)}` : "")
    + (m.heart_rate_bpm && !hrNow(st) ? `   ♥ ${m.heart_rate_bpm}` : "");
  // Cue banner kept slim, and no bottom line under the curve views (its time or step moves into the
  // curve's heading): the room goes to the curve. The summary and plain views keep the bottom line.
  const CUE_H = 40, FOOT = 34;
  // Following a planned workout: the bottom line is the step and what's next; the numbers at the top are
  // the step's time left and your watts, coloured against its target.
  const wk = coach && coach.workout && coach.workout.state === "running" ? coach.workout : null;
  const wkNoteText = coach ? wkNote(coach.workout) : null;
  const footer = () => {
    if (wk) {
      const t = `STEP ${wk.step}/${wk.steps} · TARGET ${wkTarget(wk)}${wk.target_w != null ? " W" : ""} · ${wkNext(wk)}`;
      text(t, W / 2, H - FOOT / 2 - 2, fit(t, 22, W - 24), C.fg, "center");
    } else if (wkNoteText) text(wkNoteText, W / 2, H - FOOT / 2 - 2, fit(wkNoteText, 22, W - 24), C.green, "center");
    else if (session.trim()) text(session.trim(), W / 2, H - FOOT / 2 - 2, 22, C.dim, "center", false);
  };
  const wkWatts = (fallback) => wk && wk.power_w != null ? `${wk.power_w} W` : fallback;
  // The second line, under the big numbers: your stroke rate against the step's rate target (green
  // within it, amber outside) on the left, heart rate and zone in the centre (in the zone's colour), the
  // rate aim on the right. Left out when there is neither.
  const hr = hrNow(st), rateAim = wk ? wkRate(wk) : null;
  const narrow = W < 450;  // the tall floating window
  // The top, as the SmartRow app lays it out: power, stroke rate and a time (or pace) evenly spaced, each
  // number large over its label; power (and rate) coloured against a workout's targets. Under them, your
  // power within the intensity bands (current band lit, a marker where you are).
  const TOP_H = 100;  // numbers, the power bar and the zones' bottoms
  const BAR_H = 10;  // the power and heart-rate bars: the same height and width
  // Watts take the colour of the intensity band they're in (as the bar under them); rate and time stay
  // white. A rate target shows in the rate's label, amber when your rate is outside it.
  let pw = null;
  const metricsTop = (cols, watts) => {
    const cw = (W - 16) / 3;
    pw = watts === null || watts === undefined ? null : powerNow(st, watts);
    if (pw && cols[0][2] !== C.faint) cols[0][2] = pw.colour;
    cols.forEach(([value, label, colour], k) => {
      const cx = 8 + cw * (k + 0.5);
      if (k === 1 && /^\d+\.\d$/.test(value)) {  // the rate: its tenth smaller and raised, as SmartRow
        const [whole, tenth] = value.split("."), size = fit(whole + "00", narrow ? 36 : 40, cw - 10, false);
        g.font = `${size}px system-ui, sans-serif`;
        const ww = g.measureText(whole).width;
        g.font = `${Math.round(size * 0.55)}px system-ui, sans-serif`;
        const tw = g.measureText("." + tenth).width;
        text(whole, cx - (ww + tw) / 2, 28, size, colour, "left", false);
        text("." + tenth, cx - (ww + tw) / 2 + ww, 28 - size * 0.22, Math.round(size * 0.55), colour, "left", false);
      } else text(value, cx, 28, fit(value, narrow ? 36 : 40, cw - 10, false), colour, "center", false);
      text(label, cx, 54, fit(label, 13, cw - 8, false), k === 1 && rateOff() ? C.amber : C.dim, "center", false);
    });
    // (a workout step's power target is in the bottom line: STEP 3/11 · TARGET 180 W · next ...)
    if (pw) drawZoneBar(g, 16, 66, W - 32, BAR_H, pw, 89, narrow ? 13 : 14);
  };
  const rate = () => {
    return [rowing ? rateValue(st).toFixed(1) : "–", rateAim ? `STR/MIN · aim ${rateAim}` : "STR/MIN", !rowing ? C.faint : C.fg];
  };
  const rateOff = () => !!(rowing && rateAim && wk.spm_on && wk.spm_on !== "on");
  // The bottom, as Peloton's heart-rate box: zone, heart rate and % of max over the zone bar.
  const HR_H = hr ? 44 : 0;
  const hrBottom = (foot = 0) => {
    if (!hr) return;
    const y = H - foot - HR_H;
    if (hr.zone) {
      text(`ZONE ${hr.zone}`, 16, y + 12, narrow ? 14 : 15, hr.colour, "left");
      text(`♥ ${hr.bpm}`, W / 2, y + 12, narrow ? 20 : 22, hr.colour, "center");
      if (hr.maxPct) text(`${hr.maxPct}% MAX`, W - 16, y + 12, narrow ? 14 : 15, C.dim, "right", false);
      drawZoneBar(g, 16, y + 26, W - 32, BAR_H, hr);
    } else text(`♥ ${hr.bpm}`, W / 2, y + 20, 22, hr.colour, "center");
  };
  // The curve's heading line, the same in every curve view: the session time first, then what the curve
  // is (or the length note); on the right, with a workout, its step, target and what's next.
  const curveHead = (left, leftColour, top, leftBold) => {
    const time = sessionText(m);
    const right = wk ? `${wk.step}/${wk.steps} · ${wkTarget(wk)}${wk.target_w != null ? " W" : ""} · ${wkNext(wk)}`
      : wkNoteText || "";
    const rightColour = wk ? C.fg : wkNoteText ? C.green : C.dim;
    let x = 22;
    if (time) { text(time, x, top + 15, 16, C.fg, "left", false); g.font = "16px system-ui, sans-serif"; x += g.measureText(time).width + 12; }
    if (left) { text(left, x, top + 15, 16, leftColour, "left", leftBold);
                g.font = `${leftBold ? "700 " : ""}16px system-ui, sans-serif`; x += g.measureText(left).width; }
    const lw = x - 22 + 16;
    if (right) text(right, W - 22, top + 15, fit(right, 16, W - 44 - lw, !!wk), rightColour, "right", !!wk);
  };
  if (live) {
    // Power, rate and the effort's (or step's) time, as in every view.
    const watts = wk && wk.power_w != null ? wk.power_w : live.power_w;
    metricsTop([[String(watts), "WATTS", C.fg], rate(),
                [wk ? wkLeft(wk) : fmtTime(effortS(live)), wk ? "LEFT IN STEP" : `${(live.intensity || "EFFORT").toUpperCase()} ${live.index}`, C.fg]], watts);
    hrBottom();
    const [, curveColour] = CUES[live.cue] || ["", C.fg];
    const top = TOP_H + 4, cueY = H - (hr ? HR_H : 8) - CUE_H - 4;
    box(top, cueY - top - 6, C.tile);
    plotCurve(g, 10, top, W - 20, cueY - top - 6, live.stroke_curve || live.curve, live.steady_curve, curveColour || C.fg, "both", false, 1, live.stall, forceScale(st));
    const hasLen = live.balance !== null && live.balance !== undefined && live.length_delta_cm !== null && live.length_delta_cm !== undefined;
    // With a workout the step takes the right of the heading, so no length note (no room for both).
    curveHead(hasLen && !wk ? `length ${signed(live.length_delta_cm, " cm")}` : "", C.dim, top, false);
    const [label, cueColour] = CUES[live.cue] || CUES.quiet;
    box(cueY, CUE_H, cueColour || C.tile, 10);
    const size = Math.min(26, Math.floor((W - 40) / (label.length * 0.62)));
    text(label, W / 2, cueY + CUE_H / 2, size, cueColour ? C.bg : C.dim, "center");
  } else if (last && ((coach.show_summary && closedIndex !== last.index) || Date.now() / 1000 < recallUntil)) {
    // As the screen's summary (display/screens.py summary_screen): the effort's average curve over
    // Easy, then SHAPE (or FINISH), LENGTH and PEAK, and a note when something needs one.
    const colour = shapeColour(last), bal = last.balance, hasBal = bal !== null && bal !== undefined;
    const legs = !!last.legs_late, faded = hasBal && bal <= -1;
    text((last.intensity ? `${last.intensity.toUpperCase()} · ` : "") + `INTERVAL ${last.index}`, 16, 24, 20, C.dim);
    const head = `${fmtTime(last.duration_s)} · ${last.power_w} W`;
    text(head, W / 2, 64, fit(head, 46, W - 32), C.fg, "center");
    const TILE_H = 86, tilesY = H - FOOT - TILE_H - 4, top = 96;
    box(top, tilesY - top - 8, C.tile);
    plotCurve(g, 10, top, W - 20, tilesY - top - 8, last.curve || [], last.steady_curve || [], colour, "both", false);
    const first = hasBal ? ["SHAPE", bal >= 1 ? "LATE" : bal <= -1 ? "FADED" : "GOOD", Math.abs(bal) < 1 ? C.green : C.amber]
                         : ["FINISH", signed(last.finish_pct, "%"), colour];
    const tiles = [first, ["LENGTH", lengthText(last), C.fg], ["PEAK", peakText(last), C.fg]];
    const gap = 8, tw = (W - 20 - 2 * gap) / 3;
    tiles.forEach(([label, value, valueColour], k) => {
      const x = 10 + k * (tw + gap);
      g.fillStyle = C.tile; g.beginPath(); g.roundRect(x, tilesY, tw, TILE_H, 10); g.fill();
      text(label, x + 10, tilesY + 16, 15, C.dim, "left", false);
      text(value, x + tw / 2, tilesY + 54, fit(value, 34, tw - 14), valueColour, "center");
    });
    const note = legs ? `LATE PUSH · peak ${last.peak_at_pct ?? "–"}%, Easy ${last.steady_peak_at_pct ?? "–"}%`
      : faded ? `FINISH ${signed(last.finish_pct, "%")} vs Easy` : null;
    if (note) text(note, W / 2, H - FOOT / 2 - 2, fit(note, 20, W - 24), C.amber, "center");
    else footer();
  } else if (coach && coach.stroke_curve && coach.stroke_curve.length) {
    // Easy: power, then pace and rate, each stroke over your fresh Easy stroke, and the cue. In a Recovery
    // stretch the same view, nothing judged: RECOVERY in place of the cue.
    const recovering = coach.intensity === "Recovery";
    const [label, cueColour] = recovering ? ["RECOVERY", null]
      : CUES[coach.cue] || [coach.waiting || (coach.warming_up ? "warming up" : "learning your Easy stroke"), null];
    const watts = wk && wk.power_w != null ? wk.power_w : m.power_w;
    metricsTop([[rowing ? String(watts) : "–", "WATTS", !rowing ? C.faint : C.fg], rate(),
                wk ? [wkLeft(wk), "LEFT IN STEP", C.fg]
                   : [rowing ? fmtPace(m.pace_s_per_500m) : "paused", rowing ? "PACE /500m" : "", rowing ? C.fg : C.dim]],
               rowing ? watts : null);
    hrBottom();
    const top = TOP_H + 4, cueY = H - (hr ? HR_H : 8) - CUE_H - 4;
    const rhythm = rowing && !recovering ? coach.rhythm : null, RH = 24;  // the drive:recovery bar, as on the screen
    const curveH = cueY - top - 6 - (rhythm ? RH + 6 : 0);
    box(top, curveH, C.tile);
    plotCurve(g, 10, top, W - 20, curveH, coach.stroke_curve, coach.steady_curve, cueColour || C.blue, "both", false, 1, null, forceScale(st));
    if (rhythm) plotRhythm(g, 10, top + curveH + 6, W - 20, RH, rhythm);
    curveHead(recovering ? "RECOVERY" : "EASY", C.dim, top, true);
    box(cueY, CUE_H, cueColour || C.tile, 10);
    const size = cueColour ? Math.min(26, Math.floor((W - 40) / (label.length * 0.62))) : recovering ? 24 : 20;
    text(label, W / 2, cueY + CUE_H / 2, size, cueColour ? C.bg : recovering ? C.blue : C.dim, "center", !!cueColour || recovering);
  } else {
    const pwr = rowing ? powerNow(st, wk && wk.power_w != null ? wk.power_w : m.power_w) : null;
    text(rowing ? wkWatts(`${m.power_w} W`) : "–", W / 2, H * 0.28, 92, !rowing ? C.faint : pwr ? pwr.colour : C.fg, "center");
    if (wk) text(`${wkLeft(wk)} left in step`, W / 2, H * 0.52, 34, C.fg, "center");
    else text(rowing ? `${fmtPace(m.pace_s_per_500m)} /500m · ${rateValue(st).toFixed(1)} spm` : "paused",
              W / 2, H * 0.52, 30, rowing ? C.fg : C.dim, "center", false);
    if (coach && coach.intensity === "Recovery") text("RECOVERY", W / 2, H * 0.70, 30, C.blue, "center");
    else text(coach ? (coach.mode === "warmup" ? "coach: learning your Easy rowing" : `coach ready · Easy average ${coach.steady_power_w} W`)
                    : "coach off", W / 2, H * 0.70, 22, C.dim, "center", false);
    footer();
  }
}

// Safari opens a floating window only straight from the tap: nothing may be awaited before the
// request (13 Dec, iPad: "not triggered by a user activation"). So the video plays, muted, from the
// start, and the tap only asks for the window.
function preparePip() {
  pipVideo.srcObject = pipCanvas.captureStream(10);  // a new stroke shows within 0.1 s
  drawPipView();  // a first frame, so the video has a size
  pipVideo.play().catch(() => { /* tried again on the tap */ });
}

function togglePip() {
  const failed = (e) => alert(`This browser would not open a floating window (${e.message || e}).`);
  try {
    if (document.pictureInPictureElement || pipVideo.webkitPresentationMode === "picture-in-picture") {
      if (document.exitPictureInPicture && document.pictureInPictureElement) document.exitPictureInPicture().catch(failed);
      else pipVideo.webkitSetPresentationMode("inline");
      return;
    }
    pipOn = true; drawPip();
    if (pipVideo.paused) pipVideo.play().catch(() => {});
    if (pipVideo.requestPictureInPicture) pipVideo.requestPictureInPicture().catch(failed);
    else pipVideo.webkitSetPresentationMode("picture-in-picture");
  } catch (e) {
    failed(e);
  }
}
if (pipSupported) {
  preparePip();
  $("float").hidden = false;
  $("float").addEventListener("click", togglePip);
  const shapeBtn = $("pipShapeBtn");
  const showShape = () => { shapeBtn.textContent = `Shape: ${pipShape}`; };
  shapeBtn.hidden = false; showShape();
  shapeBtn.addEventListener("click", () => {
    pipShape = { wide: "tall", tall: "half", half: "wide" }[pipShape];
    try { localStorage.setItem("pipShape", pipShape); } catch (e) { /* not kept: fine */ }
    setPipSize(); showShape(); drawPip();  // an open floating window takes the new shape
  });
  pipVideo.addEventListener("leavepictureinpicture", () => { pipOn = false; });
  pipVideo.addEventListener("webkitpresentationmodechanged", () => {
    if (pipVideo.webkitPresentationMode !== "picture-in-picture") pipOn = false;
  });
}
// A still canvas can stall the stream: redraw a little more often than the data changes.
setInterval(drawPip, 500);

// ------------------------------------------------------------------ full screen
// Over plain http on a home network Chrome can't install the page as an app, so it opens with
// the address bar; full screen hides it (and the status bar) until you leave it. Not offered
// where the browser can't, or when the page already runs as an installed app without bars.
//
// A page can't go to full screen by itself, only from a tap. So the choice is kept on the device: once
// you tapped Full screen, the first tap anywhere brings it back each time the page opens, until you tap
// Exit full screen. However it was opened: an app installed on a Galaxy Tab A9+ (24 Dec 2026) kept its
// bars and didn't say it was an app.

const fsElement = () => document.fullscreenElement || document.webkitFullscreenElement;
const fsEnabled = document.fullscreenEnabled || document.webkitFullscreenEnabled;
const standalone = window.matchMedia("(display-mode: standalone), (display-mode: fullscreen)").matches;
// An iPad's own bar stays in an app ("standalone" in navigator), and a computer's window is no screen
const androidApp = standalone && !("standalone" in navigator) && window.matchMedia("(pointer: coarse)").matches;
const barsLeft = () => androidApp && !fsElement() && window.innerHeight < screen.height - 8;
let leftFull = false, wantFull = false;
try { wantFull = localStorage.getItem("fullScreen") === "on"; } catch (e) { /* storage off: ask each time */ }
function showFullButton() {
  put($("full"), fsElement() ? "Exit full screen" : "Full screen");
  hide($("full"), !fsEnabled || (standalone && !fsElement() && !barsLeft()));
  hide($("fullHint"), !fsEnabled || (standalone && !barsLeft()) || !!fsElement() || reviewing ||
    !!(state && (state.rowing || (state.session && state.session.session))));  // not in a pause: it pushed Done aside
}
function chooseFull() {  // by the button: remembered on this device
  wantFull = !fsElement();
  try { localStorage.setItem("fullScreen", wantFull ? "on" : "off"); } catch (e) { /* not kept: fine */ }
  toggleFull();
}
async function toggleFull() {
  try {
    if (fsElement()) await (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    else {
      const el = document.documentElement;
      await (el.requestFullscreen ? el.requestFullscreen({ navigationUI: "hide" }) : el.webkitRequestFullscreen());
    }
  } catch (e) { /* refused (not from a tap, or not allowed here): nothing changes */ }
}
if (fsEnabled) {
  $("full").addEventListener("click", chooseFull);
  $("fullHint").addEventListener("click", chooseFull);
  showFullButton();
  // left by a swipe or Back: not again until the page is opened anew
  const changed = () => { leftFull = !fsElement(); showFullButton(); };
  document.addEventListener("fullscreenchange", changed);
  document.addEventListener("webkitfullscreenchange", changed);
  window.addEventListener("resize", showFullButton);
  document.addEventListener("click", (e) => {
    if (leftFull || fsElement() || !(standalone ? barsLeft() : wantFull)) return;
    // a link may open another page, which leaves full screen again; the buttons do it themselves
    if (!e.target.closest("a[href], #full, #fullHint")) toggleFull();
  }, true);  // before the Options button, which keeps its tap to itself
}

// ------------------------------------------------------------------ app install and screen awake
// Both need a secure context: https, or (on a home network) Chrome's
// "Insecure origins treated as secure" flag listing this page's address. Over plain
// http without the flag they are simply left out.

if (window.isSecureContext && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

// Only while rowing (25 Dec 2026, David): waiting for the rower or for the Pi, the screen may go dark.
// A short pause still counts, and so does a dropped connection; a workout's rests may last longer.
const AWAKE_PAUSE_S = 120, AWAKE_REST_S = 600;
let awakeUntil = 0, wakeLock = null, askingLock = false;
const awakeWanted = () => performance.now() / 1000 < awakeUntil;
function noteRowing(st) {  // every fresh answer of the Pi
  if (st.stage === null || st.age_s === null || st.age_s > STALE_S) return;  // old news
  const resting = !!(st.coach && st.coach.workout && st.coach.workout.state === "running");
  if (st.rowing) awakeUntil = performance.now() / 1000 + (resting ? AWAKE_REST_S : AWAKE_PAUSE_S);
  else if (st.session && !st.session.session) awakeUntil = 0;  // Done
}
async function keepAwake() {
  if (!awakeWanted()) { if (wakeLock) wakeLock.release().catch(() => {}); return; }
  if (!("wakeLock" in navigator) || document.visibilityState !== "visible" || wakeLock || askingLock) return;
  askingLock = true;
  try {
    wakeLock = await navigator.wakeLock.request("screen");
    // No "screen on" in the header (21 Dec 2026, David: what is it for?): nothing to do about it
    wakeLock.addEventListener("release", () => { wakeLock = null; });
  } catch (e) { /* not allowed here (battery saver, not secure, ...): the screen times out as usual */ }
  askingLock = false;
}

// Over plain http (no wake lock) a silent video keeps the screen on. Browsers count it only when
// (their sources, 25 Dec 2026, after a tablet went dark in the middle of a row):
// - Chrome (video_wake_lock.cc): it covers over 20 % of the view. So it lies over the whole page,
//   invisible and out of reach of taps. Muted, it may start without a tap.
// - Safari (HTMLMediaElement::shouldDisableSleep): it has sound that isn't muted (this one's is
//   silence) and no loop. So there it jumps back before its end. It may only start by itself after
//   a tap has started it once: the first tap does, also before rowing, and stops it again.
const AWAKE_MP4 = "data:video/mp4;base64,AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAZWbW9vdgAAAGxtdmhkAAAAAAAAAAAAAAAAAAAD6AAAD6AAAQAAAQAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAwAAAqN0cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAABAAAAAAAAD6AAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAABAAAAAQAAAAAAAkZWR0cwAAABxlbHN0AAAAAAAAAAEAAA+gAACAAAABAAAAAAIbbWRpYQAAACBtZGhkAAAAAAAAAAAAAAAAAABAAAABAABVxAAAAAAALWhkbHIAAAAAAAAAAHZpZGUAAAAAAAAAAAAAAABWaWRlb0hhbmRsZXIAAAABxm1pbmYAAAAUdm1oZAAAAAEAAAAAAAAAAAAAACRkaW5mAAAAHGRyZWYAAAAAAAAAAQAAAAx1cmwgAAAAAQAAAYZzdGJsAAAAwnN0c2QAAAAAAAAAAQAAALJhdmMxAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAABAAEABIAAAASAAAAAAAAAABFUxhdmM2MC4zMS4xMDIgbGlieDI2NAAAAAAAAAAAAAAAGP//AAAAOGF2Y0MBZAAK/+EAGWdkAAqscgRewEQAAAMABAAAAwAIPEiWEYABAAho6EOBlEyEwP34+AAAAAAQcGFzcAAAAAEAAAABAAAAFGJ0cnQAAAAAAAAF4gAABeIAAAAYc3R0cwAAAAAAAAABAAAABAAAQAAAAAAUc3RzcwAAAAAAAAABAAAAAQAAAChjdHRzAAAAAAAAAAMAAAABAACAAAAAAAEAAQAAAAAAAgAAQAAAAAAoc3RzYwAAAAAAAAACAAAAAQAAAAIAAAABAAAAAgAAAAEAAAABAAAAJHN0c3oAAAAAAAAAAAAAAAQAAALHAAAADgAAAA4AAAAOAAAAHHN0Y28AAAAAAAAAAwAABoYAAAlwAAAJngAAAt10cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAACAAAAAAAAD6AAAAAAAAAAAAAAAAEBAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAkZWR0cwAAABxlbHN0AAAAAAAAAAEAAA+gAAAEAAABAAAAAAJVbWRpYQAAACBtZGhkAAAAAAAAAAAAAAAAAAAfQAAAgQBVxAAAAAAALWhkbHIAAAAAAAAAAHNvdW4AAAAAAAAAAAAAAABTb3VuZEhhbmRsZXIAAAACAG1pbmYAAAAQc21oZAAAAAAAAAAAAAAAJGRpbmYAAAAcZHJlZgAAAAAAAAABAAAADHVybCAAAAABAAABxHN0YmwAAAB+c3RzZAAAAAAAAAABAAAAbm1wNGEAAAAAAAAAAQAAAAAAAAAAAAEAEAAAAAAfQAAAAAAANmVzZHMAAAAAA4CAgCUAAgAEgICAF0AVAAAAAAAfQAAAASAFgICABRWIVuUABoCAgAECAAAAFGJ0cnQAAAAAAAAfQAAAASAAAAAgc3R0cwAAAAAAAAACAAAAIAAABAAAAAABAAABAAAAADRzdHNjAAAAAAAAAAMAAAABAAAAAQAAAAEAAAACAAAACAAAAAEAAAADAAAAGAAAAAEAAACYc3RzegAAAAAAAAAAAAAAIQAAABUAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAABxzdGNvAAAAAAAAAAMAAAlbAAAJfgAACawAAAAac2dwZAEAAAByb2xsAAAAAgAAAAH//wAAABxzYmdwAAAAAHJvbGwAAAABAAAAIQAAAAEAAABidWR0YQAAAFptZXRhAAAAAAAAACFoZGxyAAAAAAAAAABtZGlyYXBwbAAAAAAAAAAAAAAAAC1pbHN0AAAAJal0b28AAAAdZGF0YQAAAAEAAAAATGF2ZjYwLjE2LjEwMAAAAAhmcmVlAAADjm1kYXQAAAKxBgX//63cRem95tlIt5Ys2CDZI+7veDI2NCAtIGNvcmUgMTY0IHIzMTA4IDMxZTE5ZjkgLSBILjI2NC9NUEVHLTQgQVZDIGNvZGVjIC0gQ29weWxlZnQgMjAwMy0yMDIzIC0gaHR0cDovL3d3dy52aWRlb2xhbi5vcmcveDI2NC5odG1sIC0gb3B0aW9uczogY2FiYWM9MSByZWY9MTYgZGVibG9jaz0xOi0zOi0zIGFuYWx5c2U9MHgzOjB4MTMzIG1lPXVtaCBzdWJtZT0xMCBwc3k9MSBwc3lfcmQ9Mi4wMDowLjcwIG1peGVkX3JlZj0xIG1lX3JhbmdlPTI0IGNocm9tYV9tZT0xIHRyZWxsaXM9MiA4eDhkY3Q9MSBjcW09MCBkZWFkem9uZT0yMSwxMSBmYXN0X3Bza2lwPTEgY2hyb21hX3FwX29mZnNldD0tNCB0aHJlYWRzPTEgbG9va2FoZWFkX3RocmVhZHM9MSBzbGljZWRfdGhyZWFkcz0wIG5yPTAgZGVjaW1hdGU9MSBpbnRlcmxhY2VkPTAgYmx1cmF5X2NvbXBhdD0wIGNvbnN0cmFpbmVkX2ludHJhPTAgYmZyYW1lcz04IGJfcHlyYW1pZD0yIGJfYWRhcHQ9MiBiX2JpYXM9MCBkaXJlY3Q9MyB3ZWlnaHRiPTEgb3Blbl9nb3A9MCB3ZWlnaHRwPTIga2V5aW50PTI1MCBrZXlpbnRfbWluPTEgc2NlbmVjdXQ9NDAgaW50cmFfcmVmcmVzaD0wIHJjX2xvb2thaGVhZD02MCByYz1jcmYgbWJ0cmVlPTEgY3JmPTUxLjAgcWNvbXA9MC42MCBxcG1pbj0wIHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlvPTEuNDAgYXE9MToxLjIwAIAAAAAOZYiBAANZz/7KT4FLnWcAAAAKQZoIbYgxnP+rgN4CAExhdmM2MC4zMS4xMDIAAjBADgAAAApBnhAnEGM5/+WBARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcAAAAKAZ4YTUgxnP/lgAEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBw==";
const SAFARI = /^Apple/.test(navigator.vendor || "");  // every browser on an iPhone or iPad
const awakeVideo = Object.assign(document.createElement("video"),
  { muted: !SAFARI, loop: !SAFARI, playsInline: true, src: AWAKE_MP4 });
awakeVideo.setAttribute("playsinline", ""); if (!SAFARI) awakeVideo.setAttribute("muted", "");
awakeVideo.style.cssText = "position:fixed;inset:0;width:100%;height:100%;object-fit:fill;opacity:0;pointer-events:none;z-index:-1";
if (SAFARI) {
  awakeVideo.addEventListener("timeupdate", () => { if (awakeVideo.currentTime > 2) awakeVideo.currentTime = 0.1; });
  // its silence goes beside music from another app, not in its place
  try { if (navigator.audioSession) navigator.audioSession.type = "ambient"; } catch (e) { /* older: as it is */ }
}
awakeVideo.setAttribute("aria-hidden", "true"); awakeVideo.tabIndex = -1;  // nothing to see or hear
document.body.appendChild(awakeVideo);
let videoTapped = !SAFARI;
function awakeByVideo(tapped) {
  if (wakeLock || "wakeLock" in navigator && window.isSecureContext) return;  // the real lock is there
  const wanted = awakeWanted() && document.visibilityState === "visible";
  if (awakeVideo.paused && (wanted || tapped && !videoTapped)) awakeVideo.play().catch(() => {});
  if (tapped) videoTapped = true;
  if (!wanted && !awakeVideo.paused) awakeVideo.pause();
}
function stayAwake() { keepAwake(); awakeByVideo(false); }  // after every look at the Pi, also a failed one
// touchend and click only: Safari doesn't take the start of a touch for a tap
for (const e of ["touchend", "click"]) document.addEventListener(e, () => awakeByVideo(true), { passive: true, capture: true });
document.addEventListener("visibilitychange", stayAwake);  // the lock is dropped whenever the page is hidden

// ------------------------------------------------------------------ drills, discard, done (Oarlink)
// SmartRowBridge had these on its screen's buttons; here they are on the page, behind the PIN of the
// login page.

function sessionButtons(st) {
  const s = st && st.session;
  hide($("drillBtn"), !s);
  hide($("discardBtn"), !(s && s.session));
  hide($("doneBtn"), !(s && s.session));
  if (s) {
    put($("drillBtn"), `Drills: ${s.drill ? "on" : "off"}`);
    $("drillBtn").classList.toggle("on", !!s.drill);
  }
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
    // The button says on or off; a word only on, on what it does (21 Dec 2026)
    if (action === "drill") note(answer.drill ? "Drills: saved, without the coach's analysis" : "");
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

poll();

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
        ? `Sending: ${h.rate} samples a second (${h.route}).` : "Not sending.";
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
  const day = (t) => t ? new Date(t * 1000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }) : "never";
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
      .map((w) => `<label><input type="checkbox" value="${esc(w)}">${esc(w)} <span class="csub">${counts[w]}</span></label>`).join("")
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
  const day = (t) => { const d = new Date(t * 1000); return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`; };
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
    <div class="ctop"><div><div class="ctitle">${c.fav ? `<span class="cstar" title="Bookmarked in Peloton">★</span> ` : ""}${esc(c.t)}</div>
      <div class="csub">${esc(c.i)} · ${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()} · ${esc(c.g)}${c.spm ? ` · ${c.spm} spm` : ""}${c.fp ? ` · ${c.fp === "Whole stroke" ? "whole stroke" : `the ${c.fp.toLowerCase()}`}` : ""}</div></div>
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
      <div class="ctop"><div class="ctitle">${esc(a.t)} + ${esc(b.t)}</div>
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
checkClasses();

// Options: how this screen works on this device, and Discard; a choice closes it, as does a tap
// outside it or Escape.
(function menu() {
  const btn = $("menuBtn"), nav = $("menu");
  const set = (open) => { nav.hidden = !open; btn.setAttribute("aria-expanded", String(open)); };
  btn.addEventListener("click", (e) => { e.stopPropagation(); set(nav.hidden); });
  nav.addEventListener("click", (e) => { if (e.target.closest("button, a")) set(false); });
  document.addEventListener("click", (e) => { if (!nav.hidden && !nav.contains(e.target)) set(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") set(false); });
})();

// A link or bookmark to one of the views (/#progress from Devices)
if (location.hash) route();

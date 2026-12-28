// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page (coach.js says where it comes from): a session's pictures, to share and for Strava.
// The files share one scope and are loaded in the order of coach.html.
"use strict";

// ------------------------------------------------------------------ the summary as a picture

function summaryCard(s) {
  const W = 1080, P = 48, iv = s.intervals || [];
  const cv = document.createElement("canvas");
  const g = cv.getContext("2d");
  const font = (size, bold) => { g.font = `${bold ? "700 " : ""}${size}px system-ui, "DejaVu Sans", sans-serif`; };
  const wrap = (text, width, size) => {  // lines of text that fit the width
    font(size, false);
    const words = tr(text).split(" "), lines = [];
    let line = "";
    for (const w of words) {
      const t = line ? `${line} ${w}` : w;
      if (g.measureText(t).width > width && line) { lines.push(line); line = w; } else line = t;
    }
    if (line) lines.push(line);
    return lines.map(window.oarlinkLang.keep);
  };
  const findings = (s.findings || []).map((f) => wrap(f, W - 2 * P - 34, 30));
  const cols = 2, cardW = (W - 2 * P - 24) / cols, cardH = 250, rows = Math.ceil(iv.length / cols);
  const H = 300 + 150 + 70 + findings.reduce((a, l) => a + l.length * 42 + 14, 0) + 40 +
            (iv.length ? 60 + rows * (cardH + 24) : 0) + 90;
  cv.width = W; cv.height = H;
  g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
  const text = (t, x, y, size, colour, bold = false, align = /** @type {CanvasTextAlign} */ ("left")) => {
    font(size, bold); g.fillStyle = colour; g.textAlign = align; g.textBaseline = "alphabetic"; g.fillText(t, x, y);
  };
  const tile = (x, y, w, h) => { g.fillStyle = C.tile; g.beginPath(); g.roundRect(x, y, w, h, 18); g.fill(); };

  let y = P + 40;
  text("SESSION SUMMARY", P, y, 26, C.dim, true);
  y += 62; text(fmtWhen(s.started_at), P, y, 52, C.fg, true);
  y += 50; text(`${fmtTime(s.rowing_s)} · ${fmtKm(s.distance_m)} · ${s.avg_power_w} W average · ${s.strokes} strokes`,
                P, y, 30, C.dim);
  y += 46;
  const stats = [["EASY", s.steady_power_w ? `${s.steady_power_w} W` : "\u2013"], ["INTERVALS", `${iv.length}`],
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
  const text = (t, x, y, size, colour, bold = false, align = /** @type {CanvasTextAlign} */ ("left")) => {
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
  /** @type {[number, string, CanvasTextAlign][]} */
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
  marks.forEach(([a, b]) => {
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
  /** @type {any[][]} a column: its name, and what it shows */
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
  /** @type {any[][]} a column: its name, and what it shows */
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
    for (const w of tr(t).split(" ")) {
      const next = line ? `${line} ${w}` : w;
      if (g.measureText(next).width > width && line) { lines.push(line); line = w; } else line = next;
    }
    return (line ? [...lines, line] : lines).map(window.oarlinkLang.keep);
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
  const chart = (box, values, colour, title, { fromZero = false, names = false, minStep = 0, yFmt = null, showX = false,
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
  /** @type {[string, string, boolean][]} */
  const note = [[`${SMOOTH_S}-second averages \u00b7 I1, I2\u2026 `, C.dim, false],
                                   ["green", C.green, true], [" clean strokes, ", C.dim, false],
                                   ["amber", C.amber, true], [" see its effort card", C.dim, false]];
  for (const [t, colour, bold] of note) {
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
    `<img src="${f.url}" alt="${window.oarlinkLang.keep(`${tr(f.title)}, ${fmtWhen(s.started_at)}`)}">`).join("");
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

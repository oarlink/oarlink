// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page (coach.js says where it comes from): the floating window, full screen, and the screen staying on.
// The files share one scope and are loaded in the order of coach.html.
"use strict";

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
const SAFARI = /^Apple/.test(navigator.vendor || "");  // every browser on an iPhone or iPad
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
        const dec = window.oarlinkLang.decimal + tenth, tw = g.measureText(dec).width;
        text(whole, cx - (ww + tw) / 2, 28, size, colour, "left", false);
        text(dec, cx - (ww + tw) / 2 + ww, 28 - size * 0.22, Math.round(size * 0.55), colour, "left", false);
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
// Chrome keeps the screen on for any live video that plays, however small or hidden (video_wake_lock.cc,
// is_media_stream): a tablet never went dark with this page open (27 Dec 2026). There a tap may start it,
// so it only plays while the window is open.
function restPip() { if (!SAFARI && !pipOn) pipVideo.pause(); }
function preparePip() {
  pipVideo.srcObject = pipCanvas.captureStream(10);  // a new stroke shows within 0.1 s
  drawPipView();  // a first frame, so the video has a size
  pipVideo.play().then(restPip).catch(() => { /* tried again on the tap */ });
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
    if (pipVideo.requestPictureInPicture) pipVideo.requestPictureInPicture().catch((e) => { pipOn = false; restPip(); failed(e); });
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
  pipVideo.addEventListener("leavepictureinpicture", () => { pipOn = false; restPip(); });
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
const AWAKE_MP4 = "data:video/mp4;base64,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";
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

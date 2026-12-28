// The phone on the handle: sends the accelerometer (without gravity) to Oarlink. Browsers give a
// page the motion sensors only over https; iPhones and iPads ask permission, from a tap.
//
// While you row it draws your last stroke: how fast the handle and the seat went, with your Easy stroke
// thin behind it. The drive is above the line, the way back below it. No numbers: the dashboard has them.
// What goes wrong takes the screen: one state in large words, with a sign and a colour, and read out.
// While the network is away the samples wait here, and go when it is back.
"use strict";
const $ = (id) => document.getElementById(id);
const BATCH = 40;  // samples a request at most: the server takes small requests only
const KEEP = 60000;  // samples kept while the network is away: over 15 minutes
const SWEEP_MS = 900;  // how long a new stroke takes to be drawn
const STILL = window.matchMedia("(prefers-reduced-motion: reduce)");  // then it is there at once
const QUIET_MS = 2000;  // no sample for this long: the phone stopped measuring
const queue = [];
let running = false, sending = false, refused = "";
let lastSample = 0, startedAt = 0, awaySince = 0, missed = 0, lost = false;
let offline = "";
let drawing = null, drawn = null;  // the stroke on the screen, and Oarlink's count at it
let reach = [];  // how fast the last strokes went, out and back (m/s): the drawing's scale
let sweepFrom = 0;  // when the stroke on the screen began to be drawn
let wakeLock = null, askingLock = false, mayGoOff = false;

if (!window.isSecureContext) {
  $("insecure").hidden = false;
  $("go").disabled = true;
  fetch("/api/handle").then((r) => r.json()).then((h) => {
    if (h.url) $("secure-link").href = h.url;
    else $("insecure").textContent = "Oarlink has no secure address for this page (see its log).";
  }).catch(() => {});
}

function onMotion(e) {
  const a = e.acceleration || {};
  if (a.x == null) return;
  queue.push([(performance.timeOrigin + e.timeStamp) / 1000, +a.x.toFixed(3), +a.y.toFixed(3), +a.z.toFixed(3)]);
  if (queue.length > KEEP) { lost = true; queue.splice(0, 1000); }
  lastSample = performance.now();
}

// The samples' own clock, not Date.now(): in Chrome it can stand still while the phone sleeps, and the
// samples then looked minutes old (25 Dec 2026)
const phoneNow = () => (performance.timeOrigin + performance.now()) / 1000;

async function post(part) {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 5000);
  try {
    return await fetch("/api/handle/samples", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: stop.signal,
      body: JSON.stringify({ now: phoneNow(), s: part, drawn }),
    });
  } finally { clearTimeout(timer); }
}

async function send() {
  if (sending) return;  // one at a time: two at once dropped samples that were never sent
  sending = true;
  try {
    while (queue.length) {
      const part = queue.slice(0, BATCH), until = part[part.length - 1][0];
      const r = await post(part);
      if (r.status === 401) return toLogin();
      if (r.status === 404) { offline = "off"; return; }
      if (!r.ok) throw new Error(`Oarlink answered ${r.status}`);
      let sent = 0;  // by time: the oldest may have been dropped meanwhile
      while (sent < queue.length && queue[sent][0] <= until) sent++;
      queue.splice(0, sent);
      offline = "";
      const answer = await r.json();
      if (answer.strokes !== drawn) {
        if (drawn !== null && answer.drawing) draw(answer.drawing);  // the first answer is of before Start
        drawn = answer.strokes;
      }
    }
  } catch (e) {
    offline = "away";
  } finally {
    sending = false;
  }
}

const secs = (ms) => { const s = Math.round(ms / 1000); return s < 90 ? `${s} s` : `${Math.round(s / 60)} min`; };
function now() {  // what is going on: [kind, title, text]
  if (refused) return ["bad", "Not measuring", refused];
  if (!running) {
    return queue.length ? ["wait", "Stopped, still sending", "Keep this page open until all is sent."]
      : ["idle", "Not measuring", "Tap Start before you strap the phone to the handle."];
  }
  const quiet = performance.now() - Math.max(lastSample, startedAt);
  if (quiet > QUIET_MS) {
    return ["bad", "Stopped measuring", lastSample ? "The phone gives no motion any more. Keep this page open with the screen on."
      : "This phone gives no motion here. Try another browser, such as Chrome or Safari."];
  }
  if (!lastSample) return ["wait", "Starting", "Waiting for the first motion."];
  if (offline === "off") {
    return ["bad", "Oarlink isn't using it", "Turn on the phone on the handle in Oarlink's Settings, Sensors on the rower."];
  }
  const gone = lost ? " Some of it is lost: Oarlink was out of reach too long."
    : missed ? ` ${secs(missed)} missed while the page was closed or the screen was off.` : "";
  if (offline) return ["wait", "No connection", "Row on: what is measured is kept." + gone];
  if (mayGoOff) {
    if (drawing) return ["good", "Measuring", "", "The screen may go off: turn off the phone's battery saver"];
    return ["wait", "Measuring, but the screen may go off", "Then the phone stops measuring. Turn off its battery saver, or let the screen stay on longer in its settings." + gone];
  }
  if (drawing) return ["good", "Measuring", "", gone.trim()];
  return ["good", "Ready to row", "Your first stroke appears here by itself." + gone];
}
function show() {
  const [kind, title, text, warning] = now();
  $("state").className = kind;
  const curve = running && kind === "good" && !!drawing;
  $("main").className = running ? `on ${kind}${curve ? " drawn" : ""}` : "";
  if (curve) {
    const under = tr(warning || "above the line: drive, below it: back");
    if ($("caption").textContent !== under) $("caption").textContent = under;
    $("caption").classList.toggle("warn", !!warning);
  }
  $("sign").textContent = { good: "\u2713", bad: "\u2717", wait: offline ? "\u26a0" : "\u2026", idle: "" }[kind];
  if ($("title").textContent !== tr(title)) {  // only a new state is read out, not every stroke
    $("title").textContent = tr(title);
    if (kind === "bad" && navigator.vibrate) navigator.vibrate([300, 150, 300]);
  }
  if ($("msg").textContent !== tr(text)) $("msg").textContent = tr(text);
}

// One stroke over the whole width, catch to catch. The scale fits the last 20, so strokes stay
// comparable, and a swing while the phone was strapped on doesn't keep the drawing small.
function draw(d) {
  const all = [d.handle, d.seat, d.easy_handle, d.easy_seat].flatMap((c) => c || []).filter((v) => v !== null);
  reach = [...reach.slice(-19), [Math.max(...all), Math.max(...all.map((v) => -v))]];
  const up = Math.max(1.5, ...reach.map((r) => r[0])), down = Math.max(1, ...reach.map((r) => r[1]));
  const y = (v) => 5 + (up - v) / (up + down) * 190;
  const path = (c) => {
    let pen = "M";  // a gap in the seat's readings is a gap in its line
    return (c || []).map((v, i) => {
      if (v === null) { pen = "M"; return ""; }
      const at = `${pen}${(i * 600 / (c.length - 1)).toFixed(1)} ${y(v).toFixed(1)}`;
      pen = "L";
      return at;
    }).join("");
  };
  for (const part of ["handle", "seat"]) $(`before-${part}`).setAttribute("d", $(`now-${part}`).getAttribute("d") || "");
  for (const [id, c] of [["now-handle", d.handle], ["now-seat", d.seat], ["easy-handle", d.easy_handle], ["easy-seat", d.seat && d.easy_seat]]) {
    $(id).setAttribute("d", path(c));
  }
  $("zero").setAttribute("y1", y(0)); $("zero").setAttribute("y2", y(0));
  $("legend-seat").hidden = !d.seat;
  $("legend-easy").hidden = !d.easy_handle;
  drawing = d;
  show();
  const running = sweepFrom > 0;
  sweepFrom = STILL.matches ? -SWEEP_MS : performance.now();
  if (!running) sweep();
}

// Strokes look alike, so a new one that is simply there can go unseen: it is drawn from left to right,
// and then stands still.
function sweep() {
  const part = Math.min(1, (performance.now() - sweepFrom) / SWEEP_MS), x = 620 * part;
  $("drawn-box").setAttribute("width", 20 + x);
  $("to-come-box").setAttribute("x", part < 1 ? x + 12 : 620);
  if (part < 1) requestAnimationFrame(sweep); else sweepFrom = 0;
}

// Start fills the whole screen, where the browser can (an iPhone's can't): more room for the drawing, and
// no address bar to touch by accident. Stop gives the bars back. Left by the button: not again by itself.
const isFull = () => !!(document.fullscreenElement || document.webkitFullscreenElement);
const canFull = !!(document.fullscreenEnabled || document.webkitFullscreenEnabled)
  && !window.matchMedia("(display-mode: standalone)").matches;
async function setFull(on) {
  if (!canFull || on === isFull()) return;
  const page = document.documentElement;
  try {
    if (!on) await (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    else if (page.requestFullscreen) await page.requestFullscreen({ navigationUI: "hide" });
    else await page.webkitRequestFullscreen();
  } catch (e) { /* refused: the button is still there */ }
  if (on && !running) setFull(false);  // stopped meanwhile
}
function showFull() {
  const label = tr(isFull() ? "Exit full screen" : "Full screen");
  $("full").hidden = !canFull;
  $("full").setAttribute("aria-label", label);
  $("full").title = label;
}
for (const type of ["fullscreenchange", "webkitfullscreenchange"]) document.addEventListener(type, showFull);
showFull();
$("full").addEventListener("click", () => {
  try { localStorage.setItem("handleFullScreen", isFull() ? "off" : "on"); } catch (e) { /* not kept: fine */ }
  setFull(!isFull());
});
const wantsFull = () => { try { return localStorage.getItem("handleFullScreen") !== "off"; } catch (e) { return true; } };

setInterval(show, 1000);
setInterval(() => { if (queue.length) send(); }, 200);  // after Stop too, until all is sent

// A phone can refuse to keep its screen on, or take that back (saving its battery): ask again, and say so
async function keepAwake() {
  if (!running || wakeLock || askingLock || document.visibilityState !== "visible") return;
  askingLock = true;
  try {
    const lock = await navigator.wakeLock.request("screen");
    lock.addEventListener("release", () => { if (wakeLock === lock) wakeLock = null; });
    if (running) wakeLock = lock; else lock.release().catch(() => {});
    mayGoOff = false;
  } catch (e) {
    mayGoOff = true;
  } finally {
    askingLock = false;
  }
}
setInterval(keepAwake, 5000);
document.addEventListener("visibilitychange", () => {
  if (!running) return;
  if (document.visibilityState === "hidden") { awaySince = performance.now(); return; }
  const gone = awaySince ? performance.now() - Math.max(awaySince, lastSample) : 0;
  if (gone > QUIET_MS) missed += gone;
  awaySince = 0;
  keepAwake();
});
window.addEventListener("beforeunload", (e) => { if (running || queue.length) e.preventDefault(); });

$("go").addEventListener("click", async () => {
  if (running) {
    window.removeEventListener("devicemotion", onMotion);
    running = false;
    $("go").textContent = "Start"; $("go").classList.remove("on");
    if (wakeLock) wakeLock.release().catch(() => {});
    mayGoOff = false;
    setFull(false);
    return show();
  }
  refused = "";
  try {
    const motion = /** @type {any} */ (window.DeviceMotionEvent);
    if (motion && motion.requestPermission) {  // iPhone and iPad
      const answer = await motion.requestPermission();
      if (answer !== "granted") refused = "The phone didn't allow motion. Tap Start again and allow it. If it doesn't ask, allow the motion sensors for this page in the browser's settings.";
    }
  } catch (e) {
    refused = `The phone didn't allow motion (${e.message || e}).`;
  }
  if (refused) return show();
  window.addEventListener("devicemotion", onMotion);
  running = true;
  startedAt = performance.now(); lastSample = 0; missed = 0; lost = false;
  drawing = drawn = null; reach = [];
  for (const part of ["handle", "seat"]) $(`now-${part}`).setAttribute("d", "");  // of the row before
  $("go").textContent = "Stop"; $("go").classList.add("on");
  show();
  if (wantsFull()) setFull(true);
  keepAwake();
});

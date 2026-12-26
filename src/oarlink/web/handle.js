// The phone on the handle: sends the accelerometer (without gravity) to Oarlink. Browsers give a
// page the motion sensors only over https; iPhones and iPads ask permission, from a tap.
//
// Nobody looks at this screen while rowing, so what goes wrong has to be plain at a glance when the
// phone is in your hand again: one state in large words, with a sign and a colour, and read out.
// While the network is away the samples wait here, and go when it is back.
"use strict";
const $ = (id) => document.getElementById(id);
const BATCH = 40;  // samples a request at most: the server takes small requests only
const KEEP = 60000;  // samples kept while the network is away: over 15 minutes
const QUIET_MS = 2000;  // no sample for this long: the phone stopped measuring
let queue = [], count = 0, running = false, sending = false, refused = "";
let lastSample = 0, startedAt = 0, awaySince = 0, missed = 0, lost = false;
let offline = "", strokes = 0, strokesFrom = null;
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
  count++;
}

// The samples' own clock, not Date.now(): in Chrome it can stand still while the phone sleeps, and the
// samples then looked minutes old (25 Dec 2026)
const phoneNow = () => (performance.timeOrigin + performance.now()) / 1000;

async function post(part) {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 5000);
  try {
    return await fetch("/api/handle/samples", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: stop.signal,
      body: JSON.stringify({ now: phoneNow(), s: part }),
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
      if (strokesFrom === null) strokesFrom = answer.strokes;
      strokes = answer.strokes - strokesFrom;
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
  if (offline) return ["wait", "Measuring, not sending", "Oarlink is out of reach. What is measured stays here and goes when it is back." + gone];
  if (mayGoOff) {
    return ["wait", "Measuring, but the screen may go off", "Then the phone stops measuring. Turn off its battery saver, or let the screen stay on longer in its settings." + gone];
  }
  return ["good", "Measuring", (strokes ? `${strokes} stroke${strokes === 1 ? "" : "s"} timed.` : "Your strokes are counted once you row.") + gone];
}
function show() {
  const [kind, title, text] = now();
  $("state").className = kind;
  $("sign").textContent = { good: "\u2713", bad: "\u2717", wait: "\u2026", idle: "" }[kind];
  if ($("title").textContent !== tr(title)) {  // only a new state is read out, not every stroke
    $("title").textContent = tr(title);
    if (kind === "bad" && navigator.vibrate) navigator.vibrate([300, 150, 300]);
  }
  if ($("msg").textContent !== tr(text)) $("msg").textContent = tr(text);
}

setInterval(() => { $("rate").textContent = running ? count : "–"; count = 0; show(); }, 1000);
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
    return show();
  }
  refused = "";
  try {
    if (typeof DeviceMotionEvent !== "undefined" && DeviceMotionEvent.requestPermission) {
      const answer = await DeviceMotionEvent.requestPermission();
      if (answer !== "granted") refused = "The phone didn't allow motion. Tap Start again and allow it. If it doesn't ask, allow the motion sensors for this page in the browser's settings.";
    }
  } catch (e) {
    refused = `The phone didn't allow motion (${e.message || e}).`;
  }
  if (refused) return show();
  window.addEventListener("devicemotion", onMotion);
  running = true;
  startedAt = performance.now(); lastSample = 0; missed = 0; lost = false; strokes = 0; strokesFrom = null;
  $("go").textContent = "Stop"; $("go").classList.add("on");
  show();
  keepAwake();
});

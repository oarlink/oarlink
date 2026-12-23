// The phone on the handle: sends the accelerometer (without gravity) to Oarlink. Browsers give a
// page the motion sensors only over https; iPhones and iPads ask permission, from a tap.
"use strict";
const $ = (id) => document.getElementById(id);
const BATCH = 40;  // samples a request at most: the server takes small requests only
let queue = [], count = 0, running = false, failures = 0;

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
  count++;
}

async function send() {
  while (queue.length) {
    const part = queue.slice(0, BATCH);
    try {
      const r = await fetch("/api/handle/samples", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ now: Date.now() / 1000, s: part }),
      });
      if (r.status === 401) return toLogin();
      if (!r.ok) throw new Error(`Oarlink answered ${r.status}`);
      queue = queue.slice(part.length);
      failures = 0;
      $("msg").textContent = "Sending to Oarlink.";
    } catch (e) {
      failures++;
      if (queue.length > 3000) queue = queue.slice(-3000);  // ~50 s kept while the network is away
      $("msg").textContent = `Not reaching Oarlink (${e.message}); trying again.`;
      return;
    }
  }
}

setInterval(() => { if (running) { $("rate").textContent = count; count = 0; } }, 1000);
setInterval(() => { if (running) send(); }, 200);

let wakeLock = null;
async function keepAwake() {
  if (!navigator.wakeLock) return;
  try { wakeLock = await navigator.wakeLock.request("screen"); } catch (e) { /* not given: fine */ }
}
document.addEventListener("visibilitychange", () => {
  if (running && document.visibilityState === "visible") keepAwake();
});

$("go").addEventListener("click", async () => {
  if (running) {
    window.removeEventListener("devicemotion", onMotion);
    running = false;
    $("go").textContent = "Start"; $("go").classList.remove("on");
    $("rate").textContent = "–"; $("msg").textContent = "Stopped.";
    if (wakeLock) wakeLock.release().catch(() => {});
    return;
  }
  try {
    if (typeof DeviceMotionEvent !== "undefined" && DeviceMotionEvent.requestPermission) {
      const answer = await DeviceMotionEvent.requestPermission();
      if (answer !== "granted") { $("msg").textContent = "Motion not allowed; allow it and tap Start again."; return; }
    }
  } catch (e) {
    $("msg").textContent = `Motion not allowed (${e.message || e}).`;
    return;
  }
  window.addEventListener("devicemotion", onMotion);
  running = true;
  $("go").textContent = "Stop"; $("go").classList.add("on");
  $("msg").textContent = "Waiting for the first samples.";
  keepAwake();
});

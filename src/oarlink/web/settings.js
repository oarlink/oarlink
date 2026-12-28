// SPDX-License-Identifier: GPL-3.0-only
// Oarlink web page. Everything from the server goes in with textContent, never as HTML.
"use strict";

const $ = (id) => document.getElementById(id);
const show = (id, text) => put($(id), text);
const say = (text, ok = false) => { show("message", text || ""); putClass($("message"), ok ? "ok" : ""); };
// After a restart the banner follows Oarlink until it answers again (20 Dec 2026: it said
// "Restarting…" once, at the bottom, and never whether Oarlink came back)
let restartWatch = null;
function watchRestart(text) { restartWatch = { since: Date.now(), down: false }; say(text || "Oarlink restarts…"); }

function clock(seconds) {
  if (seconds == null) return "–";
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const mm = String(m).padStart(h ? 2 : 1, "0"), ss = String(r).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

// The coach's line: the effort being rowed, or between efforts the intensity, the cue, the
// rhythm and a planned workout's step; the last effort's result.
// "just now", "12 min ago", "3 h ago", "2 days ago": when a battery was last heard
function ago(t) {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

function coachText(c) {
  if (!c) return "off";
  if (c.mode === undefined) return `waiting ${c.waiting}`;
  const parts = [];
  if (c.live) {
    parts.push(`I${c.live.index} ${c.intensity}, ${clock(c.live.elapsed_s)}, ${c.live.power_w} W: ${c.cue || "…"}`);
  } else {
    parts.push(c.cue ? `${c.intensity || "Easy"}: ${c.cue}` : c.drift || (c.waiting === "back to Easy" ? (c.intensity || "Easy") : c.waiting));
    if (c.steady_power_w) parts.push(`Easy ${c.steady_power_w} W${c.ftp ? `, FTP ${c.ftp} W` : ""}`);
    if (c.rhythm) parts.push(`rhythm 1:${c.rhythm.ratio.toFixed(1)}`);
    if (c.easy_reference) parts.push(`Easy reference: ${c.easy_reference}`);
  }
  const w = c.workout;
  if (w && w.state === "running") {
    parts.push(`${w.name} step ${w.step}/${w.steps}` + (w.target_w ? ` at ${w.target_w} W` : "") +
      (w.kind === "time" ? `, ${clock(w.left)} left` : `, ${w.left} m left`));
  } else if (w) {
    parts.push(`${w.name}: ${w.state}`);
  }
  if (c.last && !c.live) parts.push(`last: I${c.last.index} ${c.last.intensity} ${c.last.power_w} W, finish ${c.last.rating}`);
  if (c.seat_sensor) parts.push(`seat sensor: ${c.seat_sensor}`);
  return parts.filter(Boolean).join(" · ");
}

// What the coach uses now, and where each came from (these settings, intervals.icu, or worked
// out from the maximum heart rate).
function numbersText(c) {
  if (!c) return "";
  const from = (where) => (where ? ` (${where})` : "");
  const parts = [
    (c.ftp_w ? `FTP ${c.ftp_w} W${from(c.ftp_from)}` : "no FTP") + (c.ftp_next_w ? `, from the next session ${c.ftp_next_w} W` : ""),
    c.w_prime_j ? `W' ${(c.w_prime_j / 1000).toFixed(1)} kJ${from(c.w_prime_from)}` : "no W'",
    c.max_hr ? `max heart rate ${c.max_hr}` : "no maximum heart rate",
    c.hr_zone_tops ? `zones ${c.hr_zone_tops.join("/")} bpm${from(c.hr_zones_from)}` : "no heart-rate zones",
  ];
  return `In use: ${parts.join(" · ")}.`;
}

// `waitMs`: give up after this long without an answer (an error without a status, as when the Pi is off)
async function api(path, body, waitMs) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    keepalive: true,  // a change made just before leaving the page still arrives
  };
  const stop = waitMs ? new AbortController() : null;
  if (stop) options.signal = stop.signal;
  const timer = stop && setTimeout(() => stop.abort(), waitMs);
  let response, data;
  try {
    response = await fetch(path, options);
    data = await response.json().catch((e) => { if (stop && stop.signal.aborted) throw e; return {}; });
  } finally {
    clearTimeout(timer);
  }
  if (response.status === 401) { toLogin(); return new Promise(() => {}); }  // this page goes: nothing to say
  if (!response.ok) {
    const e = new Error(data.error || response.statusText);
    e.status = response.status;
    e.data = data;
    throw e;
  }
  return data;
}

// The Bluetooth devices per dongle: how many places each has and what each device does now
// (20 Dec 2026: a device without a place showed only in the log)
const STATE_TEXT = { connected: "", advertising: "offered", "no place": "NO PLACE", waiting: "waiting" };
function radiosText(devices, places) {
  const byRadio = {};
  for (const d of devices) (byRadio[d.radio || "dongle"] = byRadio[d.radio || "dongle"] || []).push(d);
  return Object.entries(byRadio).map(([radio, list]) => {
    const apps = list.reduce((n, d) => n + (d.apps || 0), 0);
    const items = list.map((d) => `${d.name || d.label}: ${d.apps ? `${d.apps} app(s)` : STATE_TEXT[d.state] || d.state || "–"}`);
    return `Dongle ${radio} (${places || 3} places, for apps and for offering devices; ${apps} app(s) now): ${items.join(", ")}`;
  }).join("; ");
}

// The Pi itself (pi_health.py); what is wrong with it is also under Alerts, with what to do
function piText(p) {
  if (!p) return "–";
  const size = (mb) => (mb >= 1000 ? `${(mb / 1000).toFixed(1)} GB` : `${mb} MB`);
  return [
    p.temperature_c != null && `${p.temperature_c} °C`,
    p.free_mb != null && `${size(p.free_mb)} free on the SD card`,
    p.memory_mb != null && `${size(p.memory_mb)} memory free`,
    p.low_power != null && (p.low_power ? "too little power" : "power OK"),
    p.hitches ? `held up ${p.hitches} time${p.hitches === 1 ? "" : "s"} in 10 min, at most ${p.longest_hitch_s} s` : "keeping up",
  ].filter(Boolean).join(", ");
}

// The security updates of the Pi's system (system_updates.py): only where there is something to switch
const OS_NOT_ON = {
  "own": "This Pi installs updates by itself already; that stays as it is.",
  "no-security-archive": "This version of Raspberry Pi OS has no security updates of its own to install.",
  "not-installed": "Turning them on failed: Debian's unattended-upgrades could not be installed. Check the Pi's internet connection and try again.",
  "no-timer": "Turning them on failed. On the Pi, this says why: journalctl -u oarlink-os-updates-request",
};
function osUpdates(u) {
  hide($("os-updates"), !u);
  if (!u) return;
  const busy = Boolean(u.asked) && !u.stuck, box = $("os-switch");
  box.checked = busy ? u.asked === "on" : u.on;
  box.setAttribute("aria-disabled", String(busy));
  hide($("os-restart"), !u.on || !u.restart_needed);
  hide($("os-waiting"), !u.on || !u.waiting);
  if (u.asked) {
    put($("os-text"), u.stuck ? "The last change was not made. On the Pi, this says why: journalctl -u oarlink-os-updates-request"
      : u.asked === "on" ? "Turning on. This can take a few minutes." : "Turning off. An update that is being installed is finished first.");
    return;
  }
  if (!u.on) { put($("os-text"), OS_NOT_ON[u.reason] || ""); return; }
  const n = u.installed.length;
  put($("os-text"), !u.time ? "On. The first time is the coming night."
    : !u.ok ? `The last time, ${ago(u.time)}, it failed: ${u.message}. Oarlink tries again the next night.`
    : `On. Last looked ${ago(u.time)}: all installed.${n && u.installed_at ? ` The last ${n === 1 ? "one" : n} came ${ago(u.installed_at)}.` : ""}`);
  $("os-waiting").innerHTML = `${u.waiting} other update${u.waiting === 1 ? " waits" : "s wait"} for you, such as a new kernel. `
    + "On the Pi, when you have time to check it afterwards: <code>sudo apt update &amp;&amp; sudo apt full-upgrade</code>";
}

$("os-switch").addEventListener("click", (e) => {
  if (e.target.getAttribute("aria-disabled") === "true") e.preventDefault();  // still at the last change
});
$("os-switch").addEventListener("change", async (e) => {
  const on = e.target.checked;
  try {
    await api("/api/system-updates", { on });
    osUpdates({ installed: [], on: !on, asked: on ? "on" : "off" });
  } catch (err) {
    e.target.checked = !on;
    say(err.message);
  }
});

async function refresh() {
  try {
    const s = await api("/api/status");
    const m = s.metrics || {};
    const rower = s.source.name.replace(" (chosen automatically)", "");  // how it was chosen is under Rower
    show("source", s.source.connected ? `${rower} connected` : /^looking/.test(rower) ? "Looking for a rower" : `${rower} not connected`);
    osUpdates(s.system_updates);
    show("now-state", m.state || "–");
    show("now-distance", m.distance_m != null ? `${Math.round(m.distance_m)} m` : "–");
    show("now-elapsed", clock(m.elapsed_s));
    show("now-strokes", m.strokes != null ? String(m.strokes) : "–");
    show("now-rate", m.stroke_rate_spm != null ? `${m.stroke_rate_spm.toFixed(1)} /min` : "–");
    show("now-pace", m.pace_s_per_500m ? clock(m.pace_s_per_500m) : "–");
    show("now-power", m.power_w != null ? `${Math.round(m.power_w)} W` : "–");
    show("now-batteries", (s.batteries || []).map((b) =>
      `${b.name} ${b.percent != null ? b.percent + "%" : b.status}${b.level !== "ok" ? ` (${b.level})` : ""}` +
      (b.time ? (b.stale ? `, not seen for ${ago(b.time).replace(" ago", "")}` : `, ${ago(b.time)}`) : ""))
      .join(", ") || "– (none reported yet)");
    show("now-hr", m.heart_rate_bpm ? `${m.heart_rate_bpm} bpm (${m.heart_rate_source})` : "–");
    show("now-outputs", Object.entries(s.outputs || {}).map(([key, value]) =>
      value && value.failed ? `${key} (did not start: ${value.failed})`
      : value && value.connected === false && value.broker  // MQTT (14 Dec 2026 trial: a refusal showed nowhere)
        ? `${key} (${value.broker}: not connected${value.error ? `, ${value.error}` : ""})`
      : value && value.devices && key === "ble"
        ? radiosText(value.devices, value.places) || "Bluetooth: nothing offered to apps now"  // before: ", ANT+" (25 Dec 2026)
      : value && value.devices && value.devices.length
        ? `${key} (${value.devices.map((d) => d.label + (d.apps ? `: ${d.apps} app(s)` : "")).join(", ")})`
        : key).join(", ") || "–");
    const rec = (s.outputs || {}).sessions;
    show("now-session", !rec ? "not saved" :
      rec.current ? `${rec.current}: ${rec.strokes} strokes` : rec.last_saved ? `last saved: ${rec.last_saved}` : "–");
    show("now-coach", coachText((s.outputs || {}).coach));
    put($("coach-numbers"), numbersText((s.outputs || {}).coach));
    const ups = Object.entries((rec && rec.uploads) || {})
      .map(([name, u]) => `${name}: ${u.set_up ? (u.last || "set up") : "not set up"}`);
    show("now-uploads", ups.join("; ") || "–");
    const cl = s.claude;  // only when Claude's reports are on
    show("now-claude", !cl ? "off" : cl.problem ? `not written: ${cl.problem}` : cl.last || "no session yet");
    show("now-pi", piText(s.pi));
    hide($("claude-problem"), !(cl && cl.problem));
    put($("claude-problem"), cl && cl.problem ? `The last report was not written: ${cl.problem}.` : "");
    showSettings();  // (also redraws the sections' states)
    if (window.saveUnanswered) window.saveUnanswered();  // the Pi answers: a change it missed goes again
    if (!formFilled) { fillForm(); loadUpdate(); }
    if (updateWatch) {
      restartWatch = null;  // the update says itself how it ends
      loadUpdate();
    }
    if (restartWatch && (restartWatch.down || Date.now() - restartWatch.since > 25000)) {
      restartWatch = null;
      say("Oarlink runs again.", true);
      formFilled = false;  // filled afresh: nothing waits for a restart now
      setTimeout(() => { if (!restartWatch && $("message").className === "ok") say(""); }, 6000);
    }
  } catch (e) {
    show("source", "Oarlink does not answer (restarting?)");
    if (updateWatch) say(`Installing Oarlink ${updateWatch.version}: Oarlink is restarting…`);
    else if (restartWatch) { restartWatch.down = true; say("Oarlink is restarting…"); }
  }
}

let formFilled = false;
function showSettings() {
  if (!$("settings").hidden) return;  // once: settings-nav.js then says which part shows
  $("settings").hidden = false;
  $("pi-actions").hidden = false;
  loadBackup();
}

// Updates (selfupdate.py): Oarlink checks PyPI; installing hands a checked wheel to a helper,
// which installs it, restarts Oarlink and watches that it keeps running; if not, it puts the version
// from before back. While that runs the banner says so; how it went comes from the helper.
const UPDATE_WITHIN_MS = 15 * 60 * 1000;
let updateWatch = null, update = null;
function drawUpdate(u) {
  update = u;
  if (u.pending && !updateWatch) updateWatch = { from: u.current, version: null, since: Date.now() };  // asked for elsewhere
  const checked = u.checked_at ? `, checked ${ago(u.checked_at)}` : "";
  show("upd-text", u.error ? `Running Oarlink ${u.current}. ${u.error[0].toUpperCase()}${u.error.slice(1)}.`
    : !u.latest ? `Running Oarlink ${u.current}. Not checked yet.`
    : u.newer ? `Oarlink ${u.latest} is available. Running ${u.current}${checked}.`
    : `Oarlink ${u.current} is the newest${checked}.`);
  hide($("upd-notes"), !u.notes);
  put($("upd-notes"), u.notes || "");
  hide($("upd-link"), !u.newer);
  if (u.notes_url) $("upd-link").href = u.notes_url;
  hide($("upd-install"), !u.newer || u.pending);
  put($("upd-install"), `Install ${u.latest || ""}`);
  hide($("upd-back"), !u.back || u.pending);
  put($("upd-back"), `Back to ${u.back || ""}`);
  const r = u.result;
  hide($("upd-result"), !r);
  if (r) {
    putClass($("upd-result"), r.ok ? "" : "bad");
    put($("upd-result"), r.ok ? `Last update: Oarlink ${r.version} installed, ${ago(r.time)}.`
      : `The update to ${r.version || "a new version"} failed: ${r.message}. ${r.put_back ? `Oarlink ${r.put_back} was put back` : "Oarlink was left as it was"}.`);
  }
  hide($("upd-system"), !(u.system_files || []).length);
  putRows($("upd-files"), (u.system_files || []).map((name) => `<li><code>${escHtml(name)}</code></li>`));
  $("upd-command").value = u.system_command || "";
  if (updateWatch) watchUpdate(u, r);
}
function watchUpdate(u, r) {
  const w = updateWatch;
  if (!u.pending && r) {
    updateWatch = null;
    if (r.ok && u.current !== w.from) { location.reload(); return; }  // the new version's own page, with the result
    formFilled = false;
    say($("upd-result").textContent, r.ok);
  } else if (Date.now() - w.since > UPDATE_WITHIN_MS) {
    updateWatch = null;
    say("The update has not finished after a quarter of an hour. On the Pi, this says why: journalctl -u oarlink-update");
  } else if (u.current !== w.from) {
    say(`Oarlink ${u.current} has started. Checking for half a minute that it keeps running…`);
  } else {
    say(`Installing${w.version ? ` Oarlink ${w.version}` : " an update"}. This takes a few minutes; Oarlink restarts by itself.`);
  }
}
async function loadUpdate(check) {
  try {
    drawUpdate(await api(check ? "/api/update/check" : "/api/update", check ? {} : undefined));
  } catch (e) {
    show("upd-text", `Updates: ${e.message}`);
  }
}
async function install(version, question) {
  if (!confirm(question)) return;
  try {
    if (!(await notMidRow("/api/update/install", { version }))) return;
    updateWatch = { from: update.current, version, since: Date.now() };
    loadUpdate();
  } catch (e) {
    say(e.message);
  }
}

function drawLinks(links) {
  const l = links || {};
  // Linked: who as, and Unlink. Not linked: the form to link, at once (no fold to open first)
  const put = (id, form, link, linked, missing, optional = false) => {
    const ok = Boolean(link && link.linked);
    $(id).textContent = ok ? linked : missing;
    $(id).className = ok ? "ok" : optional ? "" : "warn";  // an optional one missing is no warning
    $(form).hidden = ok;
  };
  const as = (x) => (x && x.name ? ` as ${x.name}` : "");
  put("ln-intervals", "lf-intervals", l.intervals, `Linked${as(l.intervals)}.`, "Not linked yet: link it here.");
  put("ln-strava", "lf-strava", l.strava, `Linked${as(l.strava)}.`, "Not linked yet: link it here.");
  put("ln-claude", "lf-claude", l.claude, "Key saved.", "No key yet: enter it here.");
  put("ln-mqtt", "lf-mqtt", l.mqtt, "saved.", "none saved.", true);
  put("ln-peloton", "lf-peloton", l.peloton, `Signed in${as(l.peloton)}.`, "Not signed in yet: follow the steps here.");
  for (const b of document.querySelectorAll("button.forget")) b.hidden = !(l[b.dataset.service] && l[b.dataset.service].linked);
  for (const el of document.querySelectorAll(".cb-domain")) el.textContent = location.hostname;
}

// The settings file was damaged at start (settings.py load_or_recover): say so until it is saved again.
function settingsProblem(text) {
  $("settings-problem").hidden = !text;
  $("settings-problem").textContent = text ? `The settings file was damaged (${text}). It is kept as settings.toml.bad; ` +
    "what could still be read is used below. Check the settings; the next change you make repairs the file." : "";
}

async function fillForm() {
  const answer = await api("/api/settings");
  const { settings, links, settings_problem: problem } = answer;
  settingsProblem(problem);
  drawLinks(links);
  $("source-kind").value = settings.source.kind;
  $("rower-address").value = settings.source.rower_address;
  $("ftms").checked = settings.outputs.ftms;
  $("pm5").checked = settings.outputs.pm5;
  // cps and csc are part of the bike now (16 December 2026)
  const profile = settings.outputs.one_radio_profile;
  $("one-radio-profile").value = profile === "cps" || profile === "csc" ? "bike" : profile;
  $("bike-name").textContent = `${settings.outputs.name || "Oarlink"} Bike`;
  $("cps").checked = settings.outputs.cps;
  $("csc").checked = settings.outputs.csc;
  $("ftms-bike").checked = settings.outputs.ftms_bike;
  $("wheel-mm").value = settings.outputs.wheel_mm;
  $("ant").checked = settings.outputs.ant;
  $("smartrow_copy").checked = settings.outputs.smartrow_copy;
  $("heart_rate_sensor").checked = settings.outputs.heart_rate_sensor;
  $("hr-name").textContent = `${settings.outputs.name || "Oarlink"} HR`;
  $("seat_pod_copy").checked = settings.outputs.seat_pod_copy;
  $("name").value = settings.outputs.name;
  $("ant-strap").checked = settings.heart_rate.ant_strap;
  $("ble-strap").checked = settings.heart_rate.ble_strap;
  $("ble-beside-ant").checked = settings.heart_rate.ble_beside_ant;
  $("save-sessions").checked = settings.sessions.save;
  $("raw-data").checked = settings.sessions.raw_data;
  const pause = String(settings.sessions.pause_min);
  if (![...$("pause-min").options].some((o) => o.value === pause)) $("pause-min").add(new Option(`${pause} minutes`, pause));  // from the file
  $("pause-min").value = pause;
  $("coach-on").checked = settings.coach.enabled;
  $("coach-ftp").value = settings.coach.ftp_w;
  $("coach-sensitivity").value = settings.coach.sensitivity;
  $("coach-w-prime").value = settings.coach.w_prime_j;
  $("coach-max-hr").value = settings.coach.max_hr;
  $("coach-weight").value = settings.coach.weight_kg || 0;
  $("coach-hr-zones").value = settings.coach.hr_zones;
  $("coach-workouts").value = settings.coach.workouts;
  const seat = settings.coach.seat_sensor;
  $("coach-seat-kind").value = seat.startsWith("/dev/") ? "port" : seat;
  $("coach-seat").value = seat.startsWith("/dev/") ? seat : "";
  $("seat-pod-address").value = settings.coach.seat_pod_address || "";
  $("pod-beside").checked = settings.coach.pod_beside;
  $("handle-on").checked = settings.handle.enabled;
  const phyphox = settings.handle.phyphox, known = phyphox === "off" || phyphox === "auto";
  $("handle-phyphox-kind").value = known ? phyphox : "address";
  $("handle-phyphox").value = known ? "" : phyphox;
  $("coach-technique").value = settings.coach.technique_level || "easy";
  $("claude-on").checked = settings.claude.enabled;
  $("claude-goal").value = settings.claude.goal || "";
  $("claude-per-week").value = settings.claude.sessions_per_week || "";
  $("claude-effort").value = settings.claude.effort;
  if (![...$("claude-model").options].some((o) => o.value === settings.claude.model)) {
    $("claude-model").add(new Option(settings.claude.model, settings.claude.model));  // set in the file
  }
  $("claude-model").value = settings.claude.model;
  $("strap-address").value = settings.heart_rate.strap_address;
  $("temperature-ant").checked = settings.temperature.ant;
  $("temperature-number").value = settings.temperature.sensor_number;
  $("ant-strap-number").value = settings.heart_rate.ant_strap_number;
  $("witmotion-on").checked = settings.witmotion.enabled;
  $("witmotion-address").value = settings.witmotion.address;
  $("ant-device-number").value = settings.outputs.ant_device_number;
  $("claude-key").textContent = "";
  $("mqtt").checked = settings.mqtt.enabled;
  $("mqtt-broker").value = settings.mqtt.broker;
  $("mqtt-port").value = settings.mqtt.port;
  $("mqtt-tls").checked = settings.mqtt.tls;
  $("mqtt-username").value = settings.mqtt.username;
  $("mqtt-topic").value = settings.mqtt.topic;
  $("peloton").checked = settings.peloton.enabled;
  $("mcp-on").checked = Boolean(settings.mcp && settings.mcp.enabled);
  mcpState();
  $("peloton-calendar").checked = settings.peloton.calendar;
  $("intervals").checked = settings.uploads.intervals;
  $(settings.uploads.intervals_mode === "note" ? "im-note" : "im-activity").checked = true;
  $("strava").checked = settings.uploads.strava;
  for (const [id, key] of Object.entries(RADIO_PICKS)) $(id).dataset.want = settings.radio[key] || "";
  showDependents();
  formFilled = true;
  refreshRadios();
  return answer;
}

// Restarting or stopping while a session is being rowed: the server refuses it (409) until asked
// here, as a session can have begun since the page last looked. null: not done.
async function notMidRow(path, body) {
  try {
    return await api(path, body);
  } catch (e) {
    if (e.status !== 409 || !e.data.session_running) throw e;
    return confirm(`${e.message} Go on?`) ? api(path, { ...body, during_session: true }) : null;
  }
}

async function act(path, body, question) {
  if (question && !confirm(question)) return;
  try {
    const r = await notMidRow(path, body || {});
    if (!r) return;
    if (r.restarting) watchRestart(path === "/api/restart" ? "Oarlink restarts…" : null);
    else say(path === "/api/shutdown" ? "The Pi shuts down. Take its power off once the green light has stopped flashing." : "Done", true);
  } catch (e) {
    say(e.message);
  }
}

// Linking a service: the key is checked with it, saved on the Pi, and its use switched on.
async function link(button, path, body, field) {
  button.disabled = true;
  say("Checking…");
  try {
    const r = await api(path, body);
    if (field) $(field).value = "";
    say(`Linked${r.name ? ` as ${r.name}` : ""}.`, true);
    formFilled = false;
    refresh();
  } catch (e) {
    say(e.message);
  } finally {
    button.disabled = false;
  }
}
$("b-intervals").addEventListener("click", () => link($("b-intervals"), "/api/link/intervals", { api_key: $("k-intervals").value }, "k-intervals"));
// A copy of all sessions, and back (session_backup.py)
const megabytes = (b) => (b < 1e6 ? "less than 1 MB" : `${Math.round(b / 1e6)} MB`);
const sessionsText = (n) => `${n} session${n === 1 ? "" : "s"}`;
async function loadBackup() {
  try {
    const c = await api("/api/sessions/contents");
    put($("backup-what"), (c.sessions ? `${sessionsText(c.sessions)} on the Pi's SD card. ` : "No sessions on this Pi yet. ")
      + "Keep a copy somewhere else, in case the card fails or you set up a new one.");
    hide($("backup-get"), !c.sessions);
    hide($("backup-get-raw"), !c.raw_bytes);
    put($("backup-get-raw"), `With the sensors' raw data (${megabytes(c.bytes + c.raw_bytes)} before packing)`);
  } catch (e) { /* the text in the page still fits */ }
}
$("backup-put").addEventListener("click", () => $("backup-file").click());
$("backup-file").addEventListener("change", async () => {
  const file = $("backup-file").files[0];
  if (!file) return;
  const tell = (text) => put($("backup-state"), text);
  $("backup-put").disabled = true;
  tell(`Putting back the sessions in ${file.name}. Keep this page open…`);
  try {
    const r = await fetch("/api/sessions/restore", { method: "POST", headers: { "Content-Type": "application/zip" }, body: file });
    if (r.status === 401) { toLogin(); return; }
    const a = await r.json().catch(() => ({}));
    if (!r.ok) { tell(a.error || `Oarlink answered ${r.status}. Try again.`); return; }
    tell([
      a.added ? `${sessionsText(a.added)} put back.` : "Nothing to put back.",
      a.already && `${sessionsText(a.already)} already on the Pi, left as ${a.already === 1 ? "it was" : "they were"}.`,
      a.unreadable && `${sessionsText(a.unreadable)} could not be read.`,
    ].filter(Boolean).join(" "));
    loadBackup();
  } catch (e) {
    tell("Can't reach Oarlink. Check that the Pi is on, then choose the file again: what is back already is left as it is.");
  } finally {
    $("backup-put").disabled = false;
    $("backup-file").value = "";  // the same file can be chosen again
  }
});

$("b-claude").addEventListener("click", () => link($("b-claude"), "/api/link/claude", { api_key: $("k-claude").value }, "k-claude"));
$("b-peloton").addEventListener("click", () => link($("b-peloton"), "/api/link/peloton", { pasted: $("k-peloton").value }, "k-peloton"));
$("b-mqtt").addEventListener("click", async () => {
  try {
    const r = await api("/api/link/mqtt", { password: $("k-mqtt").value });
    $("k-mqtt").value = "";
    drawLinks(await api("/api/links"));
    window.restartWaits(r.needs_restart);
    say("Password saved.", true);
  } catch (e) { say(e.message); }
});
$("peloton-copy").addEventListener("click", () => {  // plain http: no clipboard API, the older way
  const box = $("peloton-line");
  box.focus(); box.select();
  let done = false;
  try { done = document.execCommand("copy"); } catch (e) { done = false; }
  say(done ? "Copied." : "Selected: copy it with your keyboard or the menu.", done);
});
$("b-strava").addEventListener("click", async () => {
  try {
    const r = await api("/api/link/strava", { client_id: $("k-strava-id").value, client_secret: $("k-strava-secret").value });
    window.top.location.href = r.url;  // to Strava, which sends the browser back here
  } catch (e) { say(e.message); }
});
for (const b of document.querySelectorAll("button.forget")) {
  b.addEventListener("click", async () => {
    if (!confirm(`Unlink ${b.dataset.service}? Its key is removed from the Pi.`)) return;
    try { await api("/api/link/forget", { service: b.dataset.service }); formFilled = false; refresh(); say("Unlinked"); }
    catch (e) { say(e.message); }
  });
}
{  // back from Strava (connections.py): say how it went
  const outcome = new URLSearchParams(location.search).get("strava");
  const text = { linked: "Strava is linked. Sessions you row from now on go there.",
    refused: "Strava was not allowed: tick the permissions and try again.",
    expired: "That Strava link was too old or unknown: start it again.",
    failed: "Strava did not accept it: check the Client ID, the Secret and the callback domain." }[outcome];
  if (text) {
    $("strava-result").textContent = text;
    $("strava-result").className = outcome === "linked" ? "ok" : "warn";
    $("strava-result").hidden = false;
    history.replaceState(null, "", "/settings#uploads");
  }
}

// Every setting as the form has it now (settings-save.js saves what changed).
function formSettings() {
  return {
    source: { kind: $("source-kind").value, rower_address: $("rower-address").value.trim() },
    outputs: {
      ftms: $("ftms").checked,
      pm5: $("pm5").checked,
      one_radio_profile: $("one-radio-profile").value,
      cps: $("cps").checked,
      csc: $("csc").checked,
      ftms_bike: $("ftms-bike").checked,
      wheel_mm: parseInt($("wheel-mm").value, 10) || 2096,
      ant: $("ant").checked,
      smartrow_copy: $("smartrow_copy").checked,
      heart_rate_sensor: $("heart_rate_sensor").checked,
      seat_pod_copy: $("seat_pod_copy").checked,
      name: $("name").value.trim(),
      ant_device_number: parseInt($("ant-device-number").value, 10) || 0,
    },
    heart_rate: {
      ant_strap: $("ant-strap").checked,
      ble_strap: $("ble-strap").checked,
      ble_beside_ant: $("ble-beside-ant").checked,
      strap_address: $("strap-address").value.trim().toUpperCase(),
      ant_strap_number: parseInt($("ant-strap-number").value, 10) || 0,
    },
    sessions: { save: $("save-sessions").checked, raw_data: $("raw-data").checked, pause_min: parseInt($("pause-min").value, 10) || 10 },
    witmotion: { enabled: $("witmotion-on").checked, address: $("witmotion-address").value.trim().toUpperCase() },
    handle: {
      enabled: $("handle-on").checked,
      phyphox: $("handle-phyphox-kind").value === "address" ? ($("handle-phyphox").value.trim() || "off")
        : $("handle-phyphox-kind").value,
    },
    coach: {
      enabled: $("coach-on").checked,
      ftp_w: parseInt($("coach-ftp").value, 10) || 0,
      sensitivity: $("coach-sensitivity").value,
      w_prime_j: parseInt($("coach-w-prime").value, 10) || 0,
      max_hr: parseInt($("coach-max-hr").value, 10) || 0,
      weight_kg: parseFloat($("coach-weight").value) || 0,
      hr_zones: $("coach-hr-zones").value.replace(/\s+/g, ""),
      workouts: $("coach-workouts").value.trim(),
      seat_sensor: $("coach-seat-kind").value === "port" ? ($("coach-seat").value.trim() || "auto")
        : $("coach-seat-kind").value,
      seat_pod_address: $("seat-pod-address").value.trim().toUpperCase(),
      pod_beside: $("pod-beside").checked,
      technique_level: $("coach-technique").value,
    },
    mqtt: {
      enabled: $("mqtt").checked,
      broker: $("mqtt-broker").value.trim(),
      port: parseInt($("mqtt-port").value, 10) || 1883,
      tls: $("mqtt-tls").checked,
      username: $("mqtt-username").value.trim(),
      topic: $("mqtt-topic").value.trim(),
    },
    uploads: { intervals: $("intervals").checked, intervals_mode: $("im-note").checked ? "note" : "activity", strava: $("strava").checked },
    temperature: {
      ant: $("temperature-ant").checked,
      sensor_number: parseInt($("temperature-number").value, 10) || 0,
    },
    claude: {
      enabled: $("claude-on").checked, effort: $("claude-effort").value, model: $("claude-model").value,
      goal: $("claude-goal").value.trim(), sessions_per_week: parseInt($("claude-per-week").value, 10) || 0,
    },
    peloton: { enabled: $("peloton").checked, calendar: $("peloton-calendar").checked },
    mcp: { enabled: $("mcp-on").checked },
    radio: { rower: radioPick("radio-rower"), strap: radioPick("radio-strap"), seat_pod: radioPick("radio-seat-pod") },
  };
}

$("upd-check").addEventListener("click", () => { show("upd-text", "Checking…"); loadUpdate(true); });
$("upd-install").addEventListener("click", () => install(update.latest,
  `Install Oarlink ${update.latest}? Oarlink restarts when it is done.`));
$("upd-back").addEventListener("click", () => install(update.back,
  `Go back to Oarlink ${update.back}? Oarlink restarts when it is done.`));
setInterval(() => { if (!$("pi-actions").hidden) loadUpdate(); }, 3000);  // local: PyPI only once a day or on Check now
$("shutdown").addEventListener("click", () =>
  act("/api/shutdown", {}, "Shut down the Pi? Oarlink stops until the Pi gets power again."));
$("logout").addEventListener("click", async () => {
  if (!confirm("Log out on this device? It needs the PIN again to open Oarlink.")) return;
  try { await api("/api/logout", {}); toLogin(); } catch (e) { say(e.message); }
});

refresh();
setInterval(refresh, 1000);

// Fields that matter only when something is on show only then: data-show="id ..." (any of those
// checkboxes ticked), data-show-value="id=value", data-hide-value="id=value".
function showDependents() {
  for (const el of document.querySelectorAll("[data-show]")) {
    el.hidden = !el.dataset.show.split(" ").some((id) => $(id) && $(id).checked);
  }
  for (const el of document.querySelectorAll("[data-show-value]")) {
    const [id, value] = el.dataset.showValue.split("=");
    el.hidden = $(id).value !== value;
  }
  for (const el of document.querySelectorAll("[data-hide-value]")) {
    const [id, value] = el.dataset.hideValue.split("=");
    el.hidden = $(id).value === value;
  }
}
$("settings").addEventListener("change", showDependents);

// ------------------------------------------------------------------ Bluetooth radios
// What goes on which radio with the form as it is (radio_layout.py), before saving (open point 14,
// 21 Dec 2026): each dongle offers 3 devices to apps, the Pi's own radio 1 on its own.
const RADIO_PICKS = { "radio-rower": "rower", "radio-strap": "strap", "radio-seat-pod": "seat_pod" };
const radioPick = (id) => $(id).dataset.want !== undefined ? $(id).dataset.want : $(id).value;
const escHtml = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function radioRow(r) {
  const list = (items) => escHtml(window.oarlinkLang.keep(items.map((x) => tr(x)).join(", ")));  // each by itself: a name can hold a comma
  if (r.missing) return `<li class="warn"><b>${escHtml(r.label)}:</b> ${list(r.missing)}</li>`;
  const parts = [];
  if (r.apps) {
    const over = r.apps.over.length ? ` <b>No place: ${list(r.apps.over)}.</b>` : "";
    parts.push(`offers to apps: ${list(r.apps.items) || "nothing"} (${r.apps.used} of ${r.apps.limit})${over}`);
  }
  if (r.reads) {
    const tested = r.reads.shared ? `tested beside an app: ${r.reads.limit}` : `tested without loss up to ${r.reads.limit}`;
    parts.push(`reads: ${list(r.reads.items) || "nothing yet"} (${r.reads.used}; ${tested})`);
  }
  const warn = (r.apps && r.apps.over.length) || (r.reads && r.reads.used > r.reads.limit);
  return `<li${warn ? ' class="warn"' : ""}><b>${escHtml(r.label)}</b> ${parts.join("; ") || "not used"}</li>`;
}

function fillPicks(adapters) {
  for (const id of Object.keys(RADIO_PICKS)) {
    const sel = $(id), want = radioPick(id);
    const opts = [["", "Automatic (the radio for sources)"], ...adapters.map((a) => [a.mac || a.name, a.label])];
    if (want && !opts.some(([v]) => v.toUpperCase() === want.toUpperCase())) opts.push([want, `${want} (not found)`]);
    sel.innerHTML = opts.map(([v, t]) => `<option value="${escHtml(v)}">${escHtml(t)}</option>`).join("");
    sel.value = opts.find(([v]) => v.toUpperCase() === want.toUpperCase())?.[0] ?? "";
    delete sel.dataset.want;
  }
}

let radioAsk = 0;
async function refreshRadios() {
  if (!formFilled) return [];
  const ask = ++radioAsk;
  try {
    const r = await api("/api/radio-plan", formSettings());
    if (ask !== radioAsk) return [];
    if (r.adapters.length) fillPicks(r.adapters);
    window.radioAdapters = r.adapters;  // settings-rules.js: without a dongle, the one-radio choice
    if (window.applyRules) window.applyRules();
    const over = r.radios.flatMap((x) => x.missing || (x.apps ? x.apps.over : []));
    $("radio-plan").innerHTML = r.error ? `<li class="warn">${escHtml(r.error)}</li>`
      : r.radios.map(radioRow).join("") || "<li>No Bluetooth radio found.</li>";
    $("radio-hint").hidden = !over.length;
    return over;
  } catch (e) {
    $("radio-plan").innerHTML = `<li class="warn">${escHtml(e.message)}</li>`;
    return [];
  }
}
let radioTimer = null;
$("settings").addEventListener("change", () => { clearTimeout(radioTimer); radioTimer = setTimeout(refreshRadios, 250); });

// AI assistants (open point 13, 21 Dec 2026): a key for the MCP server, shown once, with the line for
// Claude Code. The page is plain http in the home network, where the clipboard API is not offered,
// so Copy selects the text and copies it the older way.
async function mcpState() {
  try {
    const r = await api("/api/mcp");
    const when = (t) => new Date(t * 1000).toLocaleString(window.oarlinkLang.locale, { dateStyle: "medium", timeStyle: "short" });
    $("mcp-state").textContent = !r.key_set ? "No key yet: make one."
      : `A key is set, made ${r.created_at ? when(r.created_at) : "before dates were kept"}; ` +
        (r.last_used_at ? `last used ${when(r.last_used_at)} (to within 10 minutes).` : "not used yet.") +
        " A new key stops the old one.";
    $("mcp-key-button").textContent = r.key_set ? "Make a new key" : "Make a key";
    $("mcp-remove").hidden = !r.key_set;
  } catch (e) { /* Oarlink restarting */ }
}
$("mcp-key-button").addEventListener("click", async () => {
  try {
    const r = await api("/api/mcp/key", {});
    const url = `${location.protocol}//${location.host}/mcp`;
    $("mcp-url").textContent = url;
    $("mcp-command").value = `claude mcp add --transport http oarlink ${url} --header "Authorization: Bearer ${r.key}"`;
    $("mcp-key-box").hidden = false;
    $("mcp-command").focus();
    $("mcp-command").select();
    mcpState();
  } catch (e) {
    say(`No key made: ${e.message}`);
  }
});
$("mcp-remove").addEventListener("click", async () => {
  if (!confirm("Remove the key? Every AI assistant using it is refused until you make a new one.")) return;
  try {
    await api("/api/mcp/remove", {});
    $("mcp-key-box").hidden = true;
    $("mcp-command").value = "";
    say("Key removed. No assistant can read your sessions now.", true);
    mcpState();
  } catch (e) { say(`Not removed: ${e.message}`); }
});
for (const [button, field] of [["mcp-copy", "mcp-command"], ["upd-copy", "upd-command"]]) {
  $(button).addEventListener("click", () => {
    const box = $(field);
    box.focus();
    box.select();
    let done = false;
    try { done = document.execCommand("copy"); } catch (e) { done = false; }
    say(done ? "Copied." : "Selected: copy it with your keyboard or the menu.", done);
  });
}

// SPDX-License-Identifier: GPL-3.0-only
// Each change is saved as it is made (22 Dec 2026, after David's remarks: tick boxes that did nothing
// until "Save and restart", and a restart for a body weight). A switch works at once; what Oarlink
// can only use after a restart is counted in the bar at the bottom, which offers one. Only what
// changed is sent, so two pages open beside each other don't undo each other.
"use strict";

(() => {
  let saved = null;        // the form as last saved, per "section.key", as JSON
  let onPi = {};           // the settings as the Pi gave them
  let waiting = [];        // what a restart is needed for
  let rowing = false;
  let failed = "";         // why the last change is not saved
  let unanswered = false;  // the Pi gave no answer to it: sent again once it does
  let slow = false;        // the save under way takes longer than a moment
  const SLOW_MS = 1000, GIVE_UP_MS = 10000;  // 24 Dec 2026: a save without an answer hung the page, which said "Saved."
  let busy = null;         // the save under way
  /** @type {any} true, or the button that asked for it */
  let again = false;
  // A change made while logged out, over the login page and back (this tab only)
  const UNSENT = "unsentSettings";
  function keepUnsent(body) {
    try { if (body) sessionStorage.setItem(UNSENT, JSON.stringify(body)); else sessionStorage.removeItem(UNSENT); }
    catch (e) { /* storage off: the change is made again */ }
  }
  function takeUnsent() {
    try { const text = sessionStorage.getItem(UNSENT); keepUnsent(null); return text ? JSON.parse(text) : null; }
    catch (e) { return null; }
  }
  let justSaved = null;    // "Saved." for a moment after each change
  const refused = new Map();  // a value that was turned down: not sent again until it changes

  // What the Pi switches off while it can't apply (settings.py tidy). The page remembers these, so
  // turning Save sessions off and on again brings Strava back.
  const FOLLOWS = new Set(["heart_rate.ble_beside_ant", "coach.pod_beside", "outputs.smartrow_copy", "outputs.seat_pod_copy",
    "uploads.intervals", "uploads.strava", "claude.enabled"]);

  // A choice that needs one more answer before it can be used: kept on the page until then
  /** @type {[() => boolean, string[], string][]} */
  const NEEDS = [
    [() => $("mqtt").checked && !$("mqtt-broker").value.trim(), ["mqtt.enabled"], "Fill in the MQTT broker to turn this on."],
    [() => $("source-kind").value === "kettler" && !$("rower-address").value.trim(), ["source.kind", "source.rower_address"],
      "Fill in the Kettler's Bluetooth address, under Oarlink and the Pi, Advanced."],
    [() => $("handle-on").checked && $("handle-phyphox-kind").value === "address" && !$("handle-phyphox").value.trim(),
      ["handle.phyphox"], "Fill in the address phyphox shows."],
    [() => $("coach-on").checked && $("coach-seat-kind").value === "port" && !$("coach-seat").value.trim(),
      ["coach.seat_sensor"], "Fill in the lidar's port."],
  ];

  const flat = (settings) => {
    const out = {};
    for (const [section, values] of Object.entries(settings)) {
      for (const [key, value] of Object.entries(values)) out[`${section}.${key}`] = JSON.stringify(value);
    }
    return out;
  };
  const form = () => flat(formSettings());
  const missing = () => NEEDS.filter(([needs]) => needs());

  function changes(now) {
    const held = new Set(missing().flatMap(([, keys]) => keys));
    return Object.keys(now).filter((k) => now[k] !== saved[k] && refused.get(k) !== now[k] && !held.has(k));
  }

  function draw() {
    const n = waiting.length, need = missing();
    const text = slow ? "Saving…"
      : failed ? `Not saved: ${failed}`
      : need.length ? need[0][2]
      : n ? `Saved. ${n} change${n > 1 ? "s need" : " needs"} a restart.`
      : justSaved ? "Saved." : "Changes are saved as you make them.";
    if ($("changes").textContent !== tr(text)) $("changes").textContent = tr(text);
    $("changes").className = failed ? "warn" : n || need.length ? "" : "muted";
    $("save-again").hidden = !failed;
    $("restart-now").hidden = !n;
    $("changes").closest(".actions").classList.toggle("dirty", Boolean(n || failed || need.length));
  }

  async function send(target) {
    const now = form();
    const keys = changes(now);
    if (!keys.some((k) => !FOLLOWS.has(k)) && !(target && keys.length)) {
      if (unanswered) { unanswered = false; failed = ""; keepUnsent(null); }  // put back as it was
      return;
    }
    const body = {};
    for (const k of keys) {
      const [section, key] = k.split(".");
      (body[section] = body[section] || {})[key] = JSON.parse(now[k]);
    }
    try {
      // Logged out meanwhile: api() goes to the login, and the change is saved on coming back
      keepUnsent(body);
      const r = await api("/api/settings", body, GIVE_UP_MS);
      keepUnsent(null);
      unanswered = false;
      const before = onPi;
      onPi = flat(r.settings);
      for (const k of keys) saved[k] = now[k];
      for (const k of FOLLOWS) saved[k] = onPi[k];
      waiting = r.needs_restart || [];
      rowing = r.session_running;
      failed = "";
      clearTimeout(justSaved);
      justSaved = setTimeout(() => { justSaved = null; draw(); }, 4000);
      settingsProblem(null);
      if (target && window.settingsFields) window.settingsFields.errorAt(target, "");
      // changed elsewhere (another tablet) since this page was filled: show it here too
      const other = Object.keys(now).some((k) => !keys.includes(k) && !FOLLOWS.has(k) && onPi[k] !== before[k]);
      if (other) await fillForm();
    } catch (e) {
      unanswered = !e.status;
      if (!unanswered) keepUnsent(null);  // without an answer it is kept, also over a reload
      if (e.status === 400) {  // this value can't be: say so where it was typed, and keep the rest going
        const why = e.message.replace(/^\w+\.\w+:? /, "");
        for (const k of keys) if (!FOLLOWS.has(k)) refused.set(k, now[k]);
        if (target && window.settingsFields) window.settingsFields.errorAt(target, `Not saved: ${why}.`);
        else failed = why;
        if (target && target.type === "checkbox") { target.checked = !target.checked; if (window.applyRules) window.applyRules(); }
      } else {
        failed = e.status ? e.message : "Oarlink does not answer. It is tried again by itself.";
      }
    }
  }

  // One save at a time; changes made meanwhile go with the next
  function save(target) {
    if (!saved) return Promise.resolve();
    if (busy) { again = target || true; return busy; }
    const timer = setTimeout(() => { slow = true; draw(); }, SLOW_MS);
    busy = (async () => {
      try {
        let t = target;
        do {
          again = false;
          await send(t);
          t = again === true ? null : again;
        } while (again);
      } finally {
        clearTimeout(timer);
        busy = null;
        slow = false;
        draw();
      }
    })();
    return busy;
  }

  window.saveUnanswered = () => { if (unanswered && !busy) save($("save-again")); };  // as the button does

  function changedAt(target) {
    if (!saved || !target.id && !target.name) return;
    if (target.type === "password" || target.type === "file" || target.readOnly) return;  // these have their own button
    if (target.type === "number" && window.settingsFields) {
      const problem = window.settingsFields.check(target);
      window.settingsFields.errorAt(target, problem);
      if (problem) {  // not sent, also not along with the next change
        const now = form();
        for (const k of changes(now)) if (!FOLLOWS.has(k)) refused.set(k, now[k]);
        draw();
        return;
      }
    }
    draw();
    save(target);
  }
  // after settings-rules.js and showDependents have seen the change
  $("settings").addEventListener("change", (e) => { const t = e.target; setTimeout(() => changedAt(t), 0); });
  $("settings").addEventListener("submit", (e) => e.preventDefault());
  $("save-again").addEventListener("click", () => save($("save-again")));

  // Every button that restarts Oarlink says so first, and what that means for a session being rowed.
  // The restart bar has said it already, so it asks only when there is more to know.
  async function restartWith(path, question, more) {
    await save();  // a field left by this tap
    if (failed) return;
    const parts = question ? [question] : [];
    try { rowing = (await api("/api/settings")).session_running; } catch (e) { /* the restart says so itself */ }
    if (rowing) parts.push("A session is being rowed: it is saved as it is, and rowing on starts a new one.");
    if (more) parts.push(...await more());
    act(path, rowing ? { during_session: true } : {}, parts.length ? parts.join(" ") + (question ? "" : " Restart now?") : null);
  }
  $("restart-now").addEventListener("click", () => restartWith("/api/restart", "", async () => {
    const over = await refreshRadios();
    return over.length ? [`No place on the Bluetooth radios for: ${over.join(", ")}. Oarlink starts without them.`] : [];
  }));
  $("restart").addEventListener("click", () => restartWith("/api/restart", "Restart Oarlink?"));
  $("forget").addEventListener("click", () => restartWith("/api/forget-rower",
    "Look for another rower? Oarlink restarts for this (about 10 s). Switch on the rower you want, and the other one off."));

  // The settings and what waits for a restart, each time the form is filled
  const original = window.fillForm;
  window.fillForm = async function (...args) {
    let lost = "";
    const body = takeUnsent();
    if (body) {
      try { await api("/api/settings", body); } catch (e) { lost = `${e.message}. Make your last change again.`; }
    }
    const answer = await original.apply(this, args);
    saved = form();
    onPi = flat(answer.settings);
    waiting = answer.needs_restart || [];
    rowing = answer.session_running;
    failed = lost;
    unanswered = false;
    refused.clear();
    draw();
    return answer;
  };
  window.restartWaits = (keys) => { waiting = keys || waiting; draw(); };  // a password with its own button
})();

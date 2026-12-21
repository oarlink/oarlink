// SPDX-License-Identifier: GPL-3.0-only
// What can apply, given the rest of the form (21 Dec 2026, after David's remark: the page let you keep
// a Bluetooth strap connected beside ANT+ while no Bluetooth strap was on). A choice that cannot
// apply is hidden (it depends on another choice on this page) or shown greyed with the reason (it
// waits for something done elsewhere: a link, a key). settings.py's tidy() does the same on save,
// so a setting that cannot apply is never kept.
"use strict";

(() => {
  const on = (id) => Boolean($(id) && $(id).checked);
  const val = (id) => ($(id) ? $(id).value : "");
  const kind = () => val("source-kind");
  const NO_BLUETOOTH = ["s4", "pm_usb", "flywheel"];  // rowers on a cable or a GPIO pin
  const NOT_BLE = [...NO_BLUETOOTH, "kettler", "nordictrack"];  // and the two read another way
  const CURVE = ["auto", "smartrow", "pm5", "pm_usb", "flywheel"];
  const seatPod = () => on("coach-on") && val("coach-seat-kind") === "pod";
  const linked = (id) => /^linked/.test($(id).textContent);
  const dongles = () => (window.radioAdapters || []).filter((a) => /^Dongle/.test(a.label)).length;

  // [the input, when it can apply]: hidden otherwise
  const SHOW = [
    ["ble-beside-ant", () => on("ant-strap") && on("ble-strap")],
    ["heart_rate_sensor", () => (on("ftms") || on("pm5")) && (on("ant-strap") || on("ble-strap"))],
    ["smartrow_copy", () => ["auto", "smartrow"].includes(kind()) && (on("ftms") || on("pm5"))],
    ["seat_pod_copy", () => seatPod() && (on("ftms") || on("pm5"))],
    ["one-radio-profile", () => window.radioAdapters === undefined || dongles() === 0],
    ["coach-seat-kind", () => on("coach-on")],
    ["coach-technique", () => on("coach-on") && val("coach-seat-kind") !== "off"],
    ["coach-seat", () => on("coach-on") && val("coach-seat-kind") === "port"],
    ["intervals-mode", () => on("intervals") && on("save-sessions")],
    ["rower-address", () => !NO_BLUETOOTH.includes(kind())],
    ["radio-rower", () => !NOT_BLE.includes(kind())],
    ["strap-address", () => on("ble-strap")],
    ["radio-strap", () => on("ble-strap")],
    ["seat-pod-address", seatPod],
    ["radio-seat-pod", seatPod],
    ["ant-strap-number", () => on("ant-strap")],
    ["temperature-number", () => on("temperature-ant")],
    ["ant-device-number", () => on("ant")],
    ["witmotion-address", () => on("witmotion-on")],
  ];
  // [the input, when it can be chosen, why not]: greyed with the reason otherwise
  const ENABLE = [
    ["intervals", () => on("save-sessions") && linked("ln-intervals"),
      () => (on("save-sessions") ? "Link intervals.icu below first." : "Needs Save sessions.")],
    ["strava", () => on("save-sessions") && linked("ln-strava"),
      () => (on("save-sessions") ? "Link Strava below first." : "Needs Save sessions.")],
    ["claude-on", () => on("save-sessions") && /^saved/.test($("ln-claude").textContent),
      () => (on("save-sessions") ? "Enter Claude's key below first." : "Needs Save sessions.")],
  ];

  const holder = (id) => { const el = $(id); return el ? el.closest("label") || el : null; };

  function apply() {
    showDependents();  // the page's own: a field shown only with its switch
    for (const [id, can] of SHOW) {
      const h = holder(id);
      if (!h) continue;
      const own = h.matches("[data-show], [data-show-value], [data-hide-value]");
      h.hidden = (own && h.hidden) || !can();
    }
    for (const [id, can, why] of ENABLE) {
      const input = $(id), h = holder(id);
      if (!input || !h) continue;
      const ok = can();
      input.disabled = !ok;
      if (!ok) input.checked = false;  // what cannot apply is not kept
      h.classList.toggle("cannot", !ok);
      let note = h.querySelector(".why");
      if (!note) { note = document.createElement("span"); note.className = "why"; h.append(note); }
      note.textContent = ok ? "" : ` ${why()}`;
    }
    // the coach without a force curve stays quiet: say so where it is turned on
    const quiet = on("coach-on") && !CURVE.includes(kind());
    let warn = $("coach-no-curve");
    if (!warn) {
      warn = document.createElement("p");
      warn.id = "coach-no-curve";
      warn.className = "warn";
      holder("coach-on").after(warn);
    }
    warn.hidden = !quiet;
    warn.textContent = quiet ? "This rower sends no force curve, so the coach will stay quiet. Choose a SmartRow, a Concept2 or a flywheel sensor under Rower." : "";
    // the seat sensor and its targets belong to the coach
    let seatNote = $("seat-needs-coach");
    if (!seatNote) {
      seatNote = document.createElement("p");
      seatNote.id = "seat-needs-coach";
      seatNote.className = "muted";
      seatNote.textContent = "The seat sensor is for the coach: turn the coach on to choose one.";
      holder("coach-seat-kind").before(seatNote);
    }
    seatNote.hidden = on("coach-on");
  }

  window.applyRules = apply;
  $("settings").addEventListener("change", () => setTimeout(apply, 0));  // after showDependents
  const original = window.fillForm;
  window.fillForm = async function (...args) {
    const r = await original.apply(this, args);
    apply();
    return r;
  };
  const originalLinks = window.drawLinks;
  window.drawLinks = function (...args) {
    const r = originalLinks.apply(this, args);
    apply();
    return r;
  };
})();

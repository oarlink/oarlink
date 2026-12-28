// SPDX-License-Identifier: GPL-3.0-only
// What can apply, given the rest of the form (21 Dec 2026, after David's remark: the page let you keep
// a Bluetooth strap connected beside ANT+ while no Bluetooth strap was on). A choice that cannot
// apply is hidden (it depends on another choice on this page) or shown greyed with the reason (it
// waits for something done elsewhere: a link, a key). settings.py's tidy() does the same on save,
// so a setting that cannot apply is never kept on the Pi; the page remembers it, and it comes back
// when it can apply again.
"use strict";

(() => {
  const on = (id) => Boolean($(id) && $(id).checked);
  const val = (id) => ($(id) ? $(id).value : "");
  const kind = () => val("source-kind");
  const NO_BLUETOOTH = ["s4", "pm_usb", "flywheel", "waterrower_a1", "fdf"];  // rowers on a cable or a GPIO pin
  const NOT_BLE = [...NO_BLUETOOTH, "kettler", "nordictrack"];  // and the two read another way
  const CURVE = ["auto", "smartrow", "pm5", "pm_usb", "flywheel"];
  const seatPod = () => on("coach-on") && val("coach-seat-kind") === "pod";
  const podBeside = () => on("raw-data") && on("coach-on") && !["off", "pod"].includes(val("coach-seat-kind"));
  const anyPod = () => seatPod() || (podBeside() && on("pod-beside"));
  const dongles = () => (window.radioAdapters || []).filter((a) => /^Dongle/.test(a.label)).length;

  const canCopy = () => window.radioAdapters === undefined || dongles() > 0;  // the built-in radio can't offer a copy

  // [the input, when it can apply]: hidden otherwise
  /** @type {[string, () => boolean][]} */
  const SHOW = [
    ["ble-beside-ant", () => on("ant-strap") && on("ble-strap")],
    ["smartrow_copy", () => ["auto", "smartrow"].includes(kind()) && canCopy()],
    ["seat_pod_copy", () => seatPod() && canCopy()],
    ["one-radio-profile", () => window.radioAdapters === undefined || dongles() === 0],
    ["coach-seat-kind", () => on("coach-on")],
    ["coach-technique", () => on("coach-on") && val("coach-seat-kind") !== "off"],
    ["coach-seat", () => on("coach-on") && val("coach-seat-kind") === "port"],
    ["rower-address", () => !NO_BLUETOOTH.includes(kind())],
    ["radio-rower", () => !NOT_BLE.includes(kind())],
    ["strap-address", () => on("ble-strap")],
    ["radio-strap", () => on("ble-strap")],
    ["pod-beside", podBeside],
    ["seat-pod-address", anyPod],
    ["radio-seat-pod", anyPod],
    ["ant-strap-number", () => on("ant-strap")],
    ["temperature-number", () => on("temperature-ant")],
    ["ant-device-number", () => on("ant")],
    ["witmotion-address", () => on("raw-data") && on("witmotion-on")],
  ];
  // [the input, when it can be chosen, why not]: greyed with the reason otherwise
  /** @type {[string, () => boolean, () => string][]} */
  const ENABLE = [
    // 21 Dec 2026 (David): choose first, link after; the linking shows under the tick
    ["claude-on", () => on("save-sessions"), () => "Needs Save sessions (Sessions and uploads)."],
    ["raw-data", () => on("save-sessions"), () => "Needs Save sessions (Sessions and uploads)."],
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
      if (!ok && !input.disabled) { input.dataset.was = input.checked ? "1" : ""; input.checked = false; }
      if (ok && input.disabled) input.checked = input.dataset.was === "1";
      input.disabled = !ok;
      h.classList.toggle("cannot", !ok);
      let note = h.querySelector(".why");
      if (!note) { note = document.createElement("span"); note.className = "why"; (h.querySelector(".txt") || h).append(note); }
      note.textContent = ok ? "" : ` ${why()}`;
    }
    // a rower to wire to the Pi: how, before anyone does
    $("brand-note").hidden = kind() !== "ble_rower";
    $("a1-note").hidden = kind() !== "waterrower_a1";
    $("fdf-note").hidden = kind() !== "fdf";
    $("flywheel-note").hidden = kind() !== "flywheel";
    $("forget").hidden = NO_BLUETOOTH.includes(kind());  // on a wire there is one rower: none to look for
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
    // What the Pi says counts, not what stood here before. The list of links can come in first: with
    // the form still empty, the rules then greyed these switches and remembered them as off, and the
    // page showed "off" for something that was on (23 Dec 2026, David: the raw data).
    for (const [id, can] of ENABLE) {
      const input = $(id);
      if (!input || !input.disabled) continue;
      if (can()) input.disabled = false;
      else if (input.checked) { input.dataset.was = "1"; input.checked = false; }
    }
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

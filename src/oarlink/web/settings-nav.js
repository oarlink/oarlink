// SPDX-License-Identifier: GPL-3.0-only
// Settings in two columns (UX review U2, 21 Dec 2026): the sections on the left with their state,
// one section at a time on the right, instead of one page of about four screens. The form stays
// one form, so saving is unchanged; the save bar says how many changes there are and can undo them.
// Also U8: the rower is chosen by its kind first, then the model when there is one.
"use strict";

(() => {
  // the live numbers last but one, before Oarlink and the Pi: they are for looking things up
  const LAST = { details: 1, "pi-actions": 2 };
  const sections = [...document.querySelectorAll("[data-section]")].sort((a, b) => (LAST[a.id] || 0) - (LAST[b.id] || 0));
  const nav = document.createElement("nav");
  nav.id = "side";
  nav.setAttribute("aria-label", "Settings sections");
  const title = $("settings-title");
  title.after(nav);
  const wrap = document.createElement("div");
  wrap.className = "split";
  nav.before(wrap);
  const panes = document.createElement("div");
  panes.id = "panes";
  wrap.append(nav, panes);
  panes.append($("settings"), $("pi-actions"), $("details"));
  document.body.classList.add("two-columns");

  let current = sessionStorage.getItem("settings-section") || "rower";
  const val = (id) => ($(id) ? $(id).value : "");
  const on = (id) => Boolean($(id) && $(id).checked);
  const picked = (id) => { const el = $(id); return el && el.selectedOptions[0] ? el.selectedOptions[0].textContent : ""; };

  // The short state beside each section's name
  const STATE = {
    rower: () => (val("source-kind") === "auto" ? "Find it myself" : picked("rower-model") || picked("rower-type")),
    apps: () => {
      const n = ["ftms", "pm5", "heart_rate_sensor", "ant", "smartrow_copy", "seat_pod_copy"].filter(on).length
        + (on("ftms-bike") || on("cps") || on("csc") ? 1 : 0);
      return n ? `${n} on` : "none";
    },
    "heart-rate": () => [on("ant-strap") && "ANT+", on("ble-strap") && "Bluetooth"].filter(Boolean).join(" and ") || "off",
    radios: () => ($("radio-hint") && !$("radio-hint").hidden ? "no place left" : ""),
    coach: () => (on("coach-on") ? (Number(val("coach-ftp")) ? `FTP ${val("coach-ftp")} W` : "on") : "off"),
    sensors: () =>
      [picked("coach-seat-kind").split(" (")[0].replace("A lidar (TF-Luna), found by itself", "Lidar"), on("witmotion-on") && "WitMotion"]
        .filter(Boolean).join(", "),
    uploads: () => [on("intervals") && "intervals.icu", on("strava") && "Strava"].filter(Boolean).join(", ") || (on("save-sessions") ? "saved" : "off"),
    claude: () => (on("claude-on") ? "on" : "off"),
    "home-assistant": () => (on("mqtt") ? "on" : "off"),
    "peloton-part": () => (on("peloton") ? "on" : "off"),
    advanced: () => "",
    "pi-actions": () => "",
    details: () => "",
  };

  function drawNav() {
    nav.replaceChildren(...sections.map((s) => {
      const a = document.createElement("a");
      a.href = `#${s.id}`;
      a.dataset.id = s.id;
      if (s.id === current) a.setAttribute("aria-current", "page");
      const name = document.createElement("span");
      name.textContent = s.dataset.section;
      const state = document.createElement("small");
      state.textContent = (STATE[s.id] || (() => ""))();
      if (state.textContent === "no place left") state.className = "warn";
      a.append(name, state);
      return a;
    }));
  }

  function apply() {
    const loggedIn = !$("settings").hidden || !$("pi-actions").hidden;
    wrap.hidden = !loggedIn;
    title.hidden = !loggedIn;
    if (!loggedIn) return;
    if (!sections.some((s) => s.id === current)) current = "rower";
    for (const s of sections) s.hidden = s.id !== current;
    $("settings").hidden = false;  // the form holds most sections, and the save bar
    $("pi-actions").hidden = current !== "pi-actions";
    $("details").hidden = current !== "details";
    drawNav();
  }

  nav.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-id]");
    if (!a) return;
    e.preventDefault();
    current = a.dataset.id;
    sessionStorage.setItem("settings-section", current);
    history.replaceState(null, "", `#${current}`);
    apply();
    window.scrollTo(0, 0);
  });

  // A link such as /settings#coach (the Devices page) opens that section
  const fromHash = () => {
    const id = location.hash.slice(1);
    if (sections.some((s) => s.id === id)) current = id;
  };
  fromHash();
  window.addEventListener("hashchange", () => { fromHash(); apply(); });

  // Login, logout and filling the form are in settings.js: apply after each
  const wrapFn = (name, after) => {
    const original = window[name];
    window[name] = async function (...args) {
      const result = await original.apply(this, args);
      after();
      return result;
    };
  };

  // ---------------------------------------------------------------- changes and Undo
  let baseline = null;
  const snapshot = () => JSON.stringify(formSettings());
  function countChanges() {
    if (baseline === null) return 0;
    const a = JSON.parse(baseline), b = JSON.parse(snapshot());
    let n = 0;
    for (const part of Object.keys(b)) {
      for (const key of Object.keys(b[part] || {})) {
        if (JSON.stringify((a[part] || {})[key]) !== JSON.stringify(b[part][key])) n++;
      }
    }
    return n;
  }
  function drawChanges() {
    const n = countChanges();
    $("changes").textContent = n ? `${n} change${n > 1 ? "s" : ""} · saving restarts Oarlink (about 10 s)` : "No changes";
    $("undo").hidden = !n;
    drawNav();
  }
  wrapFn("fillForm", () => { syncRowerFromKind(); baseline = snapshot(); drawChanges(); apply(); });
  wrapFn("loggedIn", apply);
  $("settings").addEventListener("input", drawChanges);
  $("settings").addEventListener("change", drawChanges);
  $("undo").addEventListener("click", () => { fillForm(); say("Changes undone.", true); });

  // ---------------------------------------------------------------- U8: the rower by its kind
  const TYPES = {
    auto: ["auto"],
    smartrow: ["smartrow"],
    s4: ["s4"],
    concept2: ["pm5", "pm_usb"],
    ftms: ["ftms"],
    brand: ["ble_rower", "domyos", "echelon", "sportstech", "sportsplus", "fitplus", "fitshow", "pafers", "iconsole",
      "proform", "proform_sport_rl", "proform_750r", "proform_pfrw48120"],
    flywheel: ["flywheel"],
    other: ["kettler", "nordictrack"],
  };
  const kinds = $("source-kind");
  const label = (kind) => { const o = [...kinds.options].find((x) => x.value === kind); return o ? o.textContent : kind; };

  function fillModels(type, kind) {
    const list = TYPES[type] || [];
    $("rower-model").replaceChildren(...list.map((k) => {
      const o = document.createElement("option");
      o.value = k;
      o.textContent = k === "ble_rower" ? "Any of these that can be found" : label(k);
      return o;
    }));
    $("rower-model-row").hidden = list.length < 2;
    $("rower-model").value = list.includes(kind) ? kind : list[0];
  }
  function syncRowerFromKind() {
    const kind = kinds.value;
    const type = Object.keys(TYPES).find((t) => TYPES[t].includes(kind)) || "auto";
    $("rower-type").value = type;
    fillModels(type, kind);
  }
  $("rower-type").addEventListener("change", () => {
    fillModels($("rower-type").value, kinds.value);
    kinds.value = $("rower-model").value;
    kinds.dispatchEvent(new Event("change", { bubbles: true }));
  });
  $("rower-model").addEventListener("change", () => {
    kinds.value = $("rower-model").value;
    kinds.dispatchEvent(new Event("change", { bubbles: true }));
  });

  apply();
})();

// SPDX-License-Identifier: GPL-3.0-only
// Settings in two columns (UX review U2, 21 Dec 2026): the sections on the left with their state,
// one section at a time on the right, instead of one page of about four screens. The form stays
// one form, so saving is unchanged; the save bar says how many changes there are and can undo them.
// Also U8: the rower is chosen by its kind first, then the model when there is one.
"use strict";

(() => {
  // Six groups, by what you come to do (21 Dec 2026, David: 15 sections made a long list, several
  // with a setting or two). Each group shows its parts one under the other, each with its heading.
  const GROUPS = [
    ["rower", "Rower", ["rower"]],
    ["apps", "Apps and watches", ["apps", "radios"]],
    ["heart-rate", "Heart rate and room", ["heart-rate"]],
    ["coach", "Coach", ["coach", "sensors", "claude"]],
    ["uploads", "Sessions and services", ["uploads", "home-assistant", "peloton-part", "ai"]],
    ["pi-actions", "Oarlink and the Pi", ["pi-actions", "advanced", "details"]],
  ];
  const parts = [...document.querySelectorAll("[data-section]")];
  for (const p of parts) {  // a part not placed above gets a group of its own, at the end
    if (!GROUPS.some(([, , ids]) => ids.includes(p.id))) GROUPS.push([p.id, p.dataset.section, [p.id]]);
  }
  const groupOf = (id) => (GROUPS.find(([gid, , ids]) => gid === id || ids.includes(id)) || [])[0];
  const sections = GROUPS.map(([id, name]) => ({ id, dataset: { section: name } }));  // the nav's entries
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

  let current = groupOf(sessionStorage.getItem("settings-section") || "rower") || "rower";
  // A phone or a tablet upright (21 Dec 2026): the list of sections first, then one section with a
  // way back, instead of the list above the form and the chosen section a scroll away
  const narrow = window.matchMedia("(max-width: 900px)");
  let listOpen = narrow.matches && !location.hash;
  const back = document.createElement("button");
  back.type = "button";
  back.className = "back";
  back.textContent = "\u2039 All settings";
  back.hidden = true;
  panes.prepend(back);
  const val = (id) => ($(id) ? $(id).value : "");
  const on = (id) => Boolean($(id) && $(id).checked);
  const picked = (id) => { const el = $(id); return el && el.selectedOptions[0] ? el.selectedOptions[0].textContent : ""; };

  // The short state beside each section's name
  const PART_STATE = {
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
    claude: () => "",
    "home-assistant": () => "",
    "peloton-part": () => "",
    ai: () => "",
    advanced: () => "",
    "pi-actions": () => "",
    details: () => "",
  };
  // A group's state: the first part with something to say; a warning from any part first
  const STATE = Object.fromEntries(GROUPS.map(([gid, , ids]) => [gid, () => {
    const said = ids.map((id) => (PART_STATE[id] || (() => ""))()).filter(Boolean);
    return said.find((t) => t === "no place left") || said[0] || "";
  }]));

  // The links are made once and then only updated: the status, read every second, redraws this,
  // and a link replaced between finger down and up loses the tap (21 Dec 2026)
  function drawNav() {
    if (nav.children.length !== sections.length) {
      nav.replaceChildren(...sections.map((s) => {
        const a = document.createElement("a");
        a.href = `#${s.id}`;
        a.dataset.id = s.id;
        const name = document.createElement("span");
        name.textContent = s.dataset.section;
        a.append(name, document.createElement("small"));
        return a;
      }));
    }
    const list = narrow.matches && listOpen;
    sections.forEach((s, i) => {
      const a = nav.children[i], state = a.querySelector("small");
      if (s.id === current && !list) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
      const text = (STATE[s.id] || (() => ""))();
      if (state.textContent !== text) state.textContent = text;
      state.className = text === "no place left" ? "warn" : "";
    });
  }

  function apply() {
    const loggedIn = !$("settings").hidden || !$("pi-actions").hidden;
    wrap.hidden = !loggedIn;
    title.hidden = !loggedIn;
    if (!loggedIn) return;
    if (!sections.some((s) => s.id === current)) current = "rower";
    const list = narrow.matches && listOpen;
    for (const p of parts) p.hidden = list || groupOf(p.id) !== current;
    $("settings").hidden = false;  // the form holds most sections, and the save bar
    nav.hidden = narrow.matches && !listOpen;
    back.hidden = !narrow.matches || listOpen;
    drawNav();
    if (!list) scrollToPart();
  }

  nav.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-id]");
    if (!a) return;
    e.preventDefault();
    current = a.dataset.id;
    listOpen = false;
    sessionStorage.setItem("settings-section", current);
    history.replaceState(null, "", `#${current}`);
    apply();
    window.scrollTo(0, 0);
  });

  // A link such as /settings#coach (the Devices page) opens that section
  // A part's own id (#sensors) opens its group and scrolls to it
  let scrollTo = null;
  const fromHash = () => {
    const id = location.hash.slice(1), group = groupOf(id);
    if (group) { current = group; listOpen = false; scrollTo = id !== group ? id : null; }
  };
  fromHash();
  window.addEventListener("hashchange", () => { fromHash(); apply(); });
  const scrollToPart = () => {
    if (scrollTo && $(scrollTo)) { $(scrollTo).scrollIntoView({ block: "start" }); scrollTo = null; }
  };
  back.addEventListener("click", () => {
    listOpen = true;
    history.replaceState(null, "", location.pathname);
    apply();
    window.scrollTo(0, 0);
  });
  narrow.addEventListener("change", apply);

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
    $("changes").closest(".actions").classList.toggle("dirty", n > 0);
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

// SPDX-License-Identifier: GPL-3.0-only
// Number fields (21 Dec 2026, after David's remark: a 0 to clear by hand before typing, and an
// error in the settings file's own words). Common practice for forms (NN/g, GOV.UK design system):
// - "not set" is an empty field with a placeholder that says what happens then, not a 0 to know about;
// - the unit beside the field, the explanation under it, the label short;
// - a wrong value said at the field, in words, before saving, not as a message from the server.
"use strict";

(() => {
  const numbers = () => [...$("settings").querySelectorAll('input[type="number"]')];

  function fill() {
    for (const input of numbers()) {
      if (input.dataset.empty !== undefined) {
        input.placeholder = input.dataset.empty;
        if (Number(input.value) === 0) input.value = "";
      }
    }
  }

  function errorAt(input, text) {
    const holder = input.closest("label") || input.parentElement;
    let el = holder.querySelector(".field-error");
    if (!el) {
      el = document.createElement("small");
      el.className = "field-error";
      el.setAttribute("role", "alert");
      holder.append(el);
    }
    el.textContent = text || "";
    el.hidden = !text;
    input.setAttribute("aria-invalid", text ? "true" : "false");
  }

  function check(input) {
    const raw = input.value.trim();
    if (raw === "" || input.closest("[hidden]")) return "";
    const v = Number(raw.replace(",", "."));
    const lo = input.min !== "" ? Number(input.min) : null, hi = input.max !== "" ? Number(input.max) : null;
    const name = (input.closest("label")?.querySelector(".name")?.textContent || "This").trim();
    const unit = input.closest(".unit-input")?.querySelector(".unit")?.textContent || "";
    const range = `${lo ?? ""} to ${hi ?? ""}${unit ? ` ${unit}` : ""}`;
    const empty = input.dataset.empty !== undefined ? ", or leave it empty" : "";
    if (!Number.isFinite(v)) return `${name}: a number, please${empty}.`;
    if ((lo !== null && v < lo) || (hi !== null && v > hi)) return `${name}: ${range}${empty}.`;
    return "";
  }

  // before settings.js sends the form: stop at the first wrong field and show it
  $("settings").addEventListener("submit", (event) => {
    let first = null;
    for (const input of numbers()) {
      const problem = check(input);
      errorAt(input, problem);
      if (problem && !first) first = input;
    }
    if (first) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const section = first.closest("[data-section]");
      if (section && section.hidden) location.hash = section.id;  // settings-nav.js opens it
      setTimeout(() => first.focus(), 50);
    }
  }, true);
  $("settings").addEventListener("input", (e) => {
    if (e.target.matches('input[type="number"]')) errorAt(e.target, "");
  });

  const original = window.fillForm;
  window.fillForm = async function (...args) {
    const r = await original.apply(this, args);
    fill();
    return r;
  };
})();

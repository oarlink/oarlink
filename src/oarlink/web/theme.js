// SPDX-License-Identifier: GPL-3.0-only
// Light, dark or the device's own setting, chosen per device (21 Dec 2026). Loaded in the head of
// every page, before it is drawn, so a page never flashes in the other theme. Dark is the default:
// the rowing screen was made dark to read from the seat.
"use strict";

(() => {
  const KEY = "oarlink-theme";
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  const choice = () => {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "system" ? v : "dark";
  };
  const resolved = () => (choice() === "system" ? (media.matches ? "dark" : "light") : choice());

  function apply() {
    const theme = resolved(), root = document.documentElement;
    const changed = root.dataset.theme !== theme;
    root.dataset.theme = theme;
    root.style.colorScheme = theme;  // the browser's own parts: scroll bars, pickers, form controls
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === "dark" ? "#000000" : "#ffffff";
    if (changed) window.dispatchEvent(new CustomEvent("oarlink-theme", { detail: theme }));
  }

  media.addEventListener("change", apply);
  window.addEventListener("storage", (e) => { if (e.key === KEY) apply(); });  // another tab chose
  document.addEventListener("DOMContentLoaded", apply);  // the theme-color tag, once it is there
  window.oarlinkTheme = {
    choice,
    now: resolved,
    set(value) { localStorage.setItem(KEY, value); apply(); },
    LABELS: { dark: "Dark", light: "Light", system: "As the device" },
  };
  apply();
})();

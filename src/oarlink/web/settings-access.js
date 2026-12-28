// SPDX-License-Identifier: GPL-3.0-only
// Who can open Oarlink (28 Dec 2026): another PIN, and logging out the other devices. Until then
// both took a command on the Pi, and a tablet that was given away stayed logged in for six months.
"use strict";

(() => {
  const error = (text, field) => {
    $("pin-error").textContent = text || "";
    $("pin-error").hidden = !text;
    for (const id of ["pin-now", "pin-new", "pin-again"]) $(id).setAttribute("aria-invalid", String(Boolean(text) && id === field));
    if (field) $(field).focus();
  };

  async function draw() {
    try {
      const n = (await api("/api/login")).other_devices || 0;
      $("others-text").textContent = !n ? "No other device is logged in."
        : n === 1 ? "One other device is logged in." : `${n} other devices are logged in.`;
      $("logout-others").hidden = !n;
    } catch (e) { /* Oarlink restarting */ }
  }

  $("logout-others").addEventListener("click", async () => {
    if (!confirm("Log out every device but this one? They need the PIN again.")) return;
    try {
      await api("/api/logout/others", {});
      say("The other devices are logged out.", true);
      draw();
    } catch (e) { say(e.message); }
  });

  $("pin-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const [pin, fresh, again] = ["pin-now", "pin-new", "pin-again"].map((id) => $(id).value.trim());
    if (!pin) return error("Enter your current PIN.", "pin-now");
    if (!/^\d{6,12}$/.test(fresh)) return error("A PIN is 6 to 12 digits.", "pin-new");
    if (fresh !== again) return error("The two new PINs differ.", "pin-again");
    error("");
    $("pin-save").disabled = true;
    try {
      await api("/api/pin", { pin, new: fresh });
      $("pin-form").reset();
      $("pin-change").open = false;
      say("The PIN is changed. Your other devices log in with the new one.", true);
      draw();
    } catch (e) {
      if (e.data && e.data.wait_s) error("Too many wrong PINs. You can try again in a minute.", "pin-now");
      else if (e.status === 403) { $("pin-now").value = ""; error("Your current PIN is not right.", "pin-now"); }
      else error(e.status ? e.message : "Can't reach Oarlink. Your PIN may not have changed.");
    } finally {
      $("pin-save").disabled = false;
    }
  });

  draw();
})();

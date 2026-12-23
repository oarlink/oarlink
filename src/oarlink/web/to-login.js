// SPDX-License-Identifier: GPL-3.0-only
// The server answered 401: this device is not logged in (any more). To the login page, which comes
// back here. Settings and Devices can lie in a frame over the live page (nav.js): then the whole
// window goes, or the login would show under the live page's bar.
"use strict";

window.toLogin = (() => {
  let going = false;
  return () => {
    if (going) return;
    going = true;
    const next = location.pathname + location.search + location.hash;
    window.top.location.replace(`/login?next=${encodeURIComponent(next)}`);
  };
})();

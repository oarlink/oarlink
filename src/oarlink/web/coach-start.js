// SPDX-License-Identifier: GPL-3.0-only
// Part of the coach page (coach.js says where it comes from): what starts once the other files are there.
// The files share one scope and are loaded in the order of coach.html.
"use strict";

// Everything is loaded: ask the Pi, and go to the view in the address
loadSessions();
setInterval(loadSessions, 30000);
poll();
checkClasses();

// A link or bookmark to one of the views (/#progress from Devices)
if (location.hash) route();

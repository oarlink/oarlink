// SPDX-License-Identifier: GPL-3.0-only
// Writing to a page that follows the row: only what differs from what is there. A page looks several
// times a second; writing the same words again shows nothing new, but tells a screen reader each time
// that the page changed (23 Dec 2026, with TalkBack: the buttons on Live and Devices could not be
// pressed, and Devices was read out by itself).
"use strict";

const drawnHtml = new WeakMap();  // element -> the HTML it was given: innerHTML reads back differently

function put(el, text) {
  const words = String(text ?? "");
  if (el.textContent !== words || el.childElementCount) el.textContent = words;
  drawnHtml.delete(el);
}
function putHtml(el, html) {
  if (drawnHtml.get(el) === html) return;
  el.innerHTML = html;
  drawnHtml.set(el, html);
}
function putClass(el, name) { if (el.className !== name) el.className = name; }
function hide(el, on) { if (el.hidden !== Boolean(on)) el.hidden = Boolean(on); }
// A list, the HTML of one element for each row: only the rows that differ are made anew
function putRows(el, rows) {
  while (el.children.length > rows.length) el.lastElementChild.remove();
  rows.forEach((html, k) => {
    const old = el.children[k];
    if (old && drawnHtml.get(old) === html) return;
    const box = document.createElement("template");
    box.innerHTML = html;
    const row = box.content.firstElementChild;
    drawnHtml.set(row, html);
    if (old) old.replaceWith(row); else el.append(row);
  });
}

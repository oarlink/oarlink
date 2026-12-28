// SPDX-License-Identifier: GPL-3.0-only
// The pages in another language than English (25 Dec 2026). The English text is the key: the pages, the
// scripts and the server go on writing English, and what reaches the page is looked up in the language's
// catalog (web/lang/nl.json) before it is drawn. What has no translation stays in English. The server puts
// the catalog in front of this script (window.oarlinkCatalog; none for English) and picks the language:
// this device's choice (a cookie), else the browser's.
//
// A key may hold {0}, {1}...: "{0} strokes" fits "12 strokes", and what it holds is looked up as well. Tags
// inside a sentence are <0>...</0>, <1/>..., so that a sentence is translated whole (lang_keys.py makes the
// same keys from the sources, and tests/test_lang.py says which have no translation). A translation may also
// say {1?a:b}: a when hole 1 holds something, else b ("{0} ha{1?len:al}" for "{0} stroke{1}").
// translate="no" on an element: what is in it is a name, not Oarlink's words.
"use strict";

window.oarlinkLang = (() => {
  const catalog = window.oarlinkCatalog || null;
  const COOKIE = "oarlink-lang";
  const code = catalog ? catalog.code : "en";
  const choice = () => (document.cookie.match(/(?:^|; )oarlink-lang=(\w+)/) || [])[1] || "system";
  const api = {
    code,
    choice,
    set(value) {
      const age = value === "system" ? 0 : 400 * 86400;  // the longest a browser keeps one
      document.cookie = `${COOKIE}=${value}; path=/; max-age=${age}; samesite=strict`;
      window.top.location.reload();
    },
    t: (text) => text,
    number: (text) => text,
    keep: (text) => text,
    // dates and speech: the catalog's, or English when that was chosen, else the browser's own
    locale: catalog ? catalog.locale : choice() === "en" ? "en-GB" : undefined,
    decimal: catalog ? catalog.decimal : ".",
    missed: new Set(),  // English that had no translation, for the tests
    half: new Set(),  // English left inside a translated sentence: a name, or a fault (tests/test_lang.py)
  };
  // Every <select data-lang> chooses the language for this device; the names are in their own language
  const pickers = () => {
    for (const sel of document.querySelectorAll("select[data-lang]")) {
      const names = Object.entries({ en: "English", ...window.oarlinkLanguages });
      sel.replaceChildren(new Option(api.t("As the browser"), "system"), ...names.map(([v, name]) => {
        const o = new Option(name, v);
        o.lang = v;
        o.translate = false;
        return o;
      }));
      sel.value = choice();
      sel.addEventListener("change", (e) => { e.stopPropagation(); api.set(sel.value); });
    }
  };
  document.addEventListener("DOMContentLoaded", pickers);
  if (!catalog) return api;
  document.documentElement.lang = code;

  // ------------------------------------------------------------------ words

  const words = new Map(Object.entries(catalog.words).filter(([, out]) => out.trim()));  // empty: not translated yet
  // A paragraph is also known by its sentences: a page may put one more behind them
  // (No lookbehind in any pattern: Safari before iOS 16.4 can't read it, and then no page works at all.)
  function sentences(text) {
    const parts = [];
    let start = 0;
    for (const m of text.matchAll(/[.!?:] (?=[\p{Lu}\d])/gu)) {
      parts.push(text.slice(start, m.index + 1));
      start = m.index + 2;
    }
    return [...parts, text.slice(start)];
  }
  // replace(), but not where `before` fits what stands just before the match
  const replaced = (text, pattern, before, by) => text.replace(pattern, (m, ...rest) => {
    const at = rest[rest.length - 2];
    return before.test(text.slice(Math.max(0, at - 2), at)) ? m : by(...rest);
  });
  for (const [key, out] of [...words]) {
    const from = sentences(key), to = sentences(out);
    if (from.length > 1 && from.length === to.length && !/[{<]/.test(key)) from.forEach((x, k) => { if (!words.has(x)) words.set(x, to[k]); });
  }
  for (const [key, out] of [...words]) {  // and without its full stop
    if (key.endsWith(").") && out.endsWith(".") && !words.has(key.slice(0, -1))) words.set(key.slice(0, -1), out.slice(0, -1));
  }
  // "\u00b7 paused" is also said without its dot, once a line is split at the dots
  for (const [key, out] of [...words]) {
    const lead = /^[\u00b7,;:] ?/.exec(key);
    const bare = lead && key.slice(lead[0].length);
    if (bare && !words.has(bare) && out.startsWith(lead[0])) words.set(bare, out.slice(lead[0].length));
  }
  const LETTERS = /\p{L}{2,}/u;
  const said = new Set();  // what came out: not looked up again when it is read back from the page
  const escape = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
  const patterns = [...words.keys()].filter((k) => /\{\d\}/.test(k)).map((key) => {
    const order = [];
    const source = key.split(/(\{\d\})/).map((part) => {
      if (!/^\{\d\}$/.test(part)) return escape(part);
      order.push(part);
      return "(.*?)";
    }).join("");
    return { key, order, re: new RegExp(`^${source}$`, "su"), weight: key.replace(/\{\d\}/g, "").length };
  }).filter((p) => LETTERS.test(p.key.replace(/\{\d\}|<\/?\d+\/?>/g, " "))).sort((a, b) => b.weight - a.weight);
  const NUMBER = /(\d{1,3},\d{3}|\d+)(\.\d+)?(?![.,]?\d|\.\w)/gu;
  const TIME = /(\d+:\d+)\.(\d+)(?!\d|\.\d)/g;  // 2:05.3, and a ratio, 1:2.4

  // 1,234.5 as the language writes it; a version (0.2.1) or an address stays as it is
  const number = (text) => replaced(replaced(text, TIME, /[\d.:]$/, (clock, rest) => clock + catalog.decimal + rest),
    NUMBER, /(?:[\p{L}\d.,:]|\d[-/])$/u, (whole, rest) => whole.replace(/,/g, catalog.thousands) + (rest ? catalog.decimal + rest.slice(1) : ""));

  // Units, zones and I1, I2: the same in every language
  const SAME = /(km|cm|mm|kg|kJ|spm|bpm|min|ms|GB|MB|am|pm|PM\d|Easy|Moderate|Challenging|Max|Recovery|Endurance|FTP|HRV|ANT|USB|Oarlink|Bluetooth)(?![\p{L}])/gu;
  const plain = (text) => !LETTERS.test(replaced(text, SAME, /\p{L}$/u, () => " "));

  // The pattern that fits a text. Whole: only when every hole's words are known too. A short pattern
  // ("{0} of {1}") is always held to that, or it would match half of any sentence.
  const LONG = 9;
  const shapes = new Map();  // a text with its numbers left out -> the pattern that fits it, or null
  function fit(text, whole) {
    const shape = `${whole ? "w" : ""}${text.replace(/\d+/g, "0")}`;
    const use = (p) => {
      const m = p.re.exec(text);
      if (!m) return null;
      const held = {}, left = [];
      for (const [k, name] of p.order.entries()) {
        const [, before, core, after] = /^(\s*)(.*?)(\s*)$/su.exec(m[k + 1]);
        const said = core && look(core, whole || p.weight < LONG);
        if (said === null && (whole || p.weight < LONG)) return null;
        if (core && said === null) left.push(core);
        held[name[1]] = before + (said ?? core) + after;
      }
      left.forEach((x) => api.half.add(x));
      return words.get(p.key).replace(/\{(\d)(?:\?([^:}]*):([^}]*))?\}/g,
        (_, hole, some, none) => some === undefined ? held[hole] ?? "" : held[hole] ? some : none);
    };
    const last = shapes.get(shape);
    if (last === null) return null;
    if (last) { const out = use(last); if (out !== null) return out; }
    if (shapes.size > 5000) shapes.clear();
    for (const p of patterns) {
      const out = use(p);
      if (out !== null) { shapes.set(shape, p); return out; }
    }
    shapes.set(shape, null);
    return null;
  }

  // Where a line may be cut: its parts are often written apart and put together
  /** @type {[any, string][]} what to cut at (a function, a text or a pattern), and what joins it again */
  const SPLITS = [[sentences, " "], [" \u00b7 ", " \u00b7 "], [/; /, "; "], [/, /, ", "], [/ (?=\([^()]*\)$)/, " "],
    [" and ", ` ${words.get("and") || "and"} `], [" or ", ` ${words.get("or") || "or"} `]];
  const cut = (text, by) => (typeof by === "function" ? by(text) : text.split(by));
  // One piece of text, or null when there is nothing for it (whole: not even for a part of it)
  const looked = new Map();
  function look(text, whole = false) {
    const id = (whole ? "w" : "p") + text;
    let out = looked.get(id);
    if (out !== undefined) return out;
    if (looked.size > 20000) looked.clear();
    looked.set(id, null);  // a text is no part of itself
    out = lookUp(text, whole);
    looked.set(id, out);
    return out;
  }
  function lookUp(text, whole) {
    if (plain(text)) return words.get(text) ?? number(text);
    const known = words.get(text);
    if (known !== undefined) return known;
    if (said.has(text)) return text;
    for (const [split, join] of SPLITS) {
      const parts = cut(text, split);
      if (parts.length < 2) continue;
      const got = [];
      for (const x of parts) { const y = look(x, true); if (y === null) break; got.push(y); }
      if (got.length === parts.length) return got.join(join);
    }
    const fitted = fit(text, true) ?? (whole ? null : fit(text, false));
    if (fitted !== null) return fitted;
    const end = /^(.+)([.:])$/su.exec(text) || /^\((.+)(\))$/su.exec(text);
    const inner = end && look(end[1], true);
    if (inner) return (end[2] === ")" ? "(" : "") + inner + end[2];
    const lead = /^([\u00b7,;:] ?)(.+)$/su.exec(text), rest = lead && look(lead[2], true);
    if (rest) return lead[1] + rest;
    if (whole) return null;
    for (const [split, join] of SPLITS.slice(0, 3)) {  // whole sentences, or what stands between dots
      const parts = cut(text, split), got = parts.map((x) => look(x));
      if (parts.length < 2 || got.every((x, k) => x === null || plain(parts[k]))) continue;
      parts.forEach((x, k) => { if (got[k] === null) api.missed.add(x); });
      return got.map((x, k) => x ?? parts[k]).join(join);
    }
    return null;
  }
  let done = new Map(), before = new Map();  // two rounds: what is on the page now is always in one of them
  function t(text, quiet) {
    if (typeof text !== "string" || !text) return text;
    let out = done.get(text) ?? before.get(text);
    if (out !== undefined) return out;
    const core = text.replace(/\s+/g, " ").trim();
    let got = look(core, quiet === true);
    if (got === null) {
      if (quiet === true) return text;  // a line being measured, word by word
      if (!said.has(core)) api.missed.add(core);
      got = core;
    }
    out = got === core ? text : /^\s*/.exec(text)[0] + got + /\s*$/.exec(text)[0];
    if (done.size > 5000) { before = done; done = new Map(); said.clear(); }
    done.set(text, out);
    if (got !== core) { said.add(got); done.set(out, out); }
    return out;
  }
  api.t = t;
  api.number = number;
  // Text that was translated and then cut into lines: said as it is
  api.keep = (text) => { said.add(text); done.set(text, text); return text; };

  // What doesn't go through the page: a canvas, and the browser's own questions
  const canvas = CanvasRenderingContext2D.prototype;
  for (const name of ["fillText", "strokeText", "measureText"]) {
    const draw = canvas[name];
    canvas[name] = function (text, ...where) { return draw.call(this, t(String(text), name === "measureText"), ...where); };
  }
  for (const name of ["confirm", "alert"]) {
    const ask = window[name].bind(window);
    window[name] = (text) => ask(t(String(text)));
  }

  // ------------------------------------------------------------------ the page

  const INLINE = new Set(["A", "B", "STRONG", "EM", "I", "SMALL", "SPAN", "BR", "CODE", "KBD", "LABEL"]);
  const LEAVE = "script, style, code, kbd, textarea, svg, canvas, [translate='no']";
  const ATTRIBUTES = ["title", "placeholder", "aria-label", "alt", "aria-roledescription", "aria-valuetext"];
  const own = (el) => [...el.childNodes].some((n) => n.nodeType === 3 && LETTERS.test(n.data));
  // Its words are its own business: they are looked up apart from the sentence around it
  const apart = (el) => el.id || !INLINE.has(el.tagName) || el.matches(LEAVE) || el.children.length || !el.textContent.trim();
  const drawn = new WeakMap();  // an element whose sentence was put in: the text it then had

  function sentence(el) {  // text with tags in it: whole, or false when the catalog hasn't got it
    if (![...el.children].every((c) => INLINE.has(c.tagName) || c.matches("input, button, select, svg, img, output"))) return false;
    if (drawn.get(el) === el.textContent) return true;
    const kids = [...el.children];
    let k = 0;
    const key = [...el.childNodes].map((n) => {
      if (n.nodeType === 3) return n.data;
      if (n.nodeType !== 1) return "";
      const i = k++;
      return apart(n) ? `<${i}/>` : `<${i}>${n.textContent}</${i}>`;
    }).join("").replace(/\s+/g, " ").trim();
    const known = words.get(key) ?? fit(key);
    if (known === null || known === undefined) return false;
    const before = /^\s*/.exec(el.textContent)[0] && " ", put = [];
    for (const part of known.split(/(<\d+\/>|<\d+>.*?<\/\d+>)/)) {
      const m = /^<(\d+)(?:\/>|>(.*?)<\/\d+>)$/.exec(part);
      if (!m) { if (part) put.push(document.createTextNode(part)); said.add(part.trim()); continue; }
      if (m[2]) said.add(m[2].trim());
      const kid = kids[Number(m[1])];
      if (!kid) continue;
      if (m[2] !== undefined && kid.textContent !== m[2]) kid.textContent = m[2];
      put.push(kid);
    }
    el.replaceChildren(...(before ? [before] : []), ...put);
    if (![...el.children].some((c) => c.id)) drawn.set(el, el.textContent);
    return true;
  }
  function texts(el) {
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.data.trim()) continue;
      const out = t(n.data);
      if (out !== n.data) n.data = out;
    }
  }
  function attributes(el) {
    for (const name of ATTRIBUTES) {
      const v = el.getAttribute(name);
      if (!v) continue;
      const out = t(v);
      if (out !== v) el.setAttribute(name, out);
    }
  }
  function one(el) {
    attributes(el);
    if (el.matches("script, style, code, kbd, textarea, canvas")) return;
    if (el.childElementCount && own(el) && sentence(el)) return;
    texts(el);
  }
  function all(root) {
    if (root.closest("[translate='no'], svg")) return;
    one(root);
    for (const el of root.querySelectorAll("*")) if (!el.closest("[translate='no'], svg")) one(el);
  }

  const observer = new MutationObserver((changes) => {
    const seen = new Set();
    for (const c of changes) {
      if (c.type === "attributes") { if (!c.target.closest("[translate='no']")) attributes(c.target); continue; }
      const el = c.type === "characterData" ? c.target.parentElement : c.target;
      if (el && el.isConnected) seen.add(el);
      for (const n of c.addedNodes) if (n.nodeType === 1 && n.isConnected) seen.add(n);
    }
    // only the outermost: all() goes through what is in them
    const added = new Set(changes.flatMap((c) => [...c.addedNodes]));
    for (const el of seen) if (added.has(el)) all(el); else if (!el.closest("[translate='no'], svg")) one(el);
    observer.takeRecords();  // its own
  });
  const watch = () => observer.observe(document.documentElement,
    { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES });

  // The page as the server sent it, before it is shown: no English first
  document.documentElement.style.visibility = "hidden";
  const start = () => {
    try {
      if (document.title) document.title = t(document.title);
      all(document.body);
      watch();
    } finally {
      document.documentElement.style.visibility = "";  // whatever happens: a page in English over none
    }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
  return api;
})();
window.tr = window.oarlinkLang.t;

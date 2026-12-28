// SPDX-License-Identifier: GPL-3.0-only
// The pages' scripts through ESLint (28 Dec 2026: Python had ruff and mypy, these 4,600 lines had nothing).
//
// They are plain scripts that share one scope per page, in the order the page loads them. So each page is
// checked as a whole: its scripts one after the other, and what ESLint says is put back to file and line.
// A name nobody declares, a value nobody uses or a second function of the same name is then seen, also
// across files.
//
//     npm install --no-save eslint@10.17.0 && node .github/scripts/lint_pages.mjs
import { readFileSync } from "node:fs";
import { Linter } from "eslint";

const WEB = new URL("../../src/oarlink/web/", import.meta.url);
const read = (name) => readFileSync(new URL(name, WEB), "utf8");
const PAGES = ["coach.html", "settings.html", "devices.html", "setup.html", "login.html", "handle.html"];
const BROWSER = `window document location history navigator localStorage sessionStorage console fetch URL URLSearchParams
  Option Image Blob File FileReader AbortController MutationObserver IntersectionObserver ResizeObserver performance
  CanvasRenderingContext2D HTMLElement Node NodeFilter Element Event CustomEvent MediaStream MediaMetadata Audio AudioContext
  speechSynthesis SpeechSynthesisUtterance screen requestAnimationFrame cancelAnimationFrame setTimeout clearTimeout setInterval
  clearInterval alert confirm getComputedStyle matchMedia ShadowRoot DOMParser TextEncoder TextDecoder structuredClone
  queueMicrotask HTMLCanvasElement ClipboardItem CSS Intl self caches FormData Path2D AbortSignal DeviceMotionEvent
  tr toLogin`.split(/\s+/);
const RULES = {
  "no-undef": "error", "no-redeclare": "error", "no-dupe-keys": "error", "no-dupe-args": "error", "no-dupe-else-if": "error",
  "no-duplicate-case": "error", "no-unreachable": "error", "no-const-assign": "error", "no-func-assign": "error",
  "no-self-assign": "error", "no-self-compare": "error", "no-unsafe-finally": "error", "no-unsafe-negation": "error",
  "no-unsafe-optional-chaining": "error", "no-sparse-arrays": "error", "no-loss-of-precision": "error", "use-isnan": "error",
  "valid-typeof": "error", "no-cond-assign": ["error", "except-parens"], "no-constant-condition": ["error", { checkLoops: false }],
  "no-eval": "error", "no-implied-eval": "error", "no-new-func": "error", "no-var": "error", "prefer-const": ["error", { destructuring: "all" }],
  eqeqeq: ["error", "always", { null: "ignore" }], "no-async-promise-executor": "error", "no-unused-expressions": ["error", { allowShortCircuit: true, allowTernary: true }],
  "no-unused-vars": ["error", { args: "after-used", argsIgnorePattern: "^_", caughtErrors: "none", ignoreRestSiblings: true }],
  "no-useless-escape": "error", "no-empty": ["error", { allowEmptyCatch: true }], "no-fallthrough": "error", "no-inner-declarations": "off",
  "no-use-before-define": ["error", { functions: false, classes: false, variables: false }],
};

// What is said about a file -> how many pages say it. A name in a shared file that one page leaves unused
// is no fault: only when every page with that file does.
const said = new Map(), pagesWith = new Map();
for (const page of PAGES) {
  const names = [...read(page).matchAll(/<script src="\/([\w-]+\.js)"/g)].map((m) => m[1]);
  for (const name of names) pagesWith.set(name, (pagesWith.get(name) || 0) + 1);
  const lines = [], from = [];  // line of the whole -> [file, its line]
  for (const name of names) {
    read(name).split("\n").forEach((text, n) => { lines.push(text.replace(/^"use strict";$/, "")); from.push([name, n + 1]); });
  }
  const found = new Linter().verify(lines.join("\n"), {
    languageOptions: { ecmaVersion: 2022, sourceType: "script", globals: Object.fromEntries(BROWSER.map((x) => [x, "readonly"])) },
    linterOptions: { reportUnusedDisableDirectives: "error" },
    rules: RULES,
  });
  for (const m of found) {
    const [file, line] = from[(m.line || 1) - 1] || [page, 0];
    const text = `${file}:${line}: ${m.message} (${m.ruleId || "syntax"})`;
    said.set(text, { file, n: (said.get(text)?.n || 0) + 1, everywhere: m.ruleId === "no-unused-vars" });
  }
}
const wrong = [...said].filter(([, s]) => !s.everywhere || s.n === pagesWith.get(s.file)).map(([text]) => text);
for (const text of wrong) console.log(text);
console.log(wrong.length ? `${wrong.length} problem(s)` : `${PAGES.length} pages checked, nothing found`);
process.exit(wrong.length ? 1 : 0);

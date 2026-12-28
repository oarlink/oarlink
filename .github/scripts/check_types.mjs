// SPDX-License-Identifier: GPL-3.0-only
// The pages' scripts through TypeScript: a wrong kind of value, a missing argument, a misspelt field. They
// stay plain JavaScript and nothing is built: what TypeScript can't work out is said in a comment
// (/** @type */) or in pages.d.ts. Each page is checked as a whole, as in lint_pages.mjs.
//
//     npm install --no-save typescript@7.1.2 && node .github/scripts/check_types.mjs
import { execFile } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = fileURLToPath(new URL("../../src/oarlink/web/", import.meta.url));
const KNOWN = fileURLToPath(new URL("pages.d.ts", import.meta.url));
const TSC = join("node_modules", "typescript", "bin", "tsc");
const PAGES = ["coach", "settings", "devices", "setup", "login", "handle"];
const OPTIONS = {
  allowJs: true, checkJs: true, noEmit: true, strict: false, target: "es2022", lib: ["es2023", "dom", "dom.iterable"], types: [],
  moduleDetection: "legacy", module: "preserve",
};

const dir = mkdtempSync(join(tmpdir(), "oarlink-types-"));
const check = (page) => new Promise((done) => {
  const html = readFileSync(join(WEB, `${page}.html`), "utf8");
  const files = [...html.matchAll(/<script src="\/([\w-]+\.js)"/g)].map((m) => join(WEB, m[1]));
  const config = join(dir, `${page}.json`);
  writeFileSync(config, JSON.stringify({ compilerOptions: OPTIONS, files: [KNOWN, ...files] }));
  execFile(process.execPath, [TSC, "-p", config, "--pretty", "false"], { maxBuffer: 1 << 26 }, (error, out, err) => {
    const lines = `${out}\n${err}`.split("\n").filter((l) => /error TS\d+/.test(l));
    // one that failed without saying where: never a pass
    done(error && !lines.length ? [`${page}: ${err || out || error.message}`] : lines);
  });
});
const said = (await Promise.all(PAGES.map(check))).flat();
rmSync(dir, { recursive: true, force: true });

const wrong = [...new Set(said.map((l) => l.trim().replace(/^.*?([\w.-]+\(\d+,\d+\))/, (_, at) => basename(at))))];
for (const text of wrong) console.log(text);
console.log(wrong.length ? `${wrong.length} problem(s)` : `${PAGES.length} pages checked, nothing found`);
process.exit(wrong.length ? 1 : 0);

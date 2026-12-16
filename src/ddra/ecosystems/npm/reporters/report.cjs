"use strict";
// The one report our four reporters write:
//   {"format": "ddra-npm-report", "version": 1, "runner": ..., "tests": [entry, ...]}
// entry: {"kind": "test" | "runner", "project": name or "", "file": path relative to the working directory,
//         "titles": [suite titles..., test title], "state": passed | failed | skipped | error | collect_error}.
// kind "runner" marks an entry the runner made, not a test: a failing hook or suite, a file that throws at import
// or fails outside its tests. Its titles name the hook or suite, or are [] for the file.
// Each reporter lists one project's file in declared order (not run order), so `#n` for repeated names is stable.
// ddra.verification.npm_report reads it. The write is synchronous and happens once, at run end, so a run that
// ends early leaves no report, and the check fails closed.
// The path is read once, when the reporter loads (before any test code runs in this process).
const fs = require("node:fs");
const path = require("node:path");

const TARGET = process.env.DDRA_NPM_REPORT || "/tmp/ddra-report/npm.json";
const CWD = process.cwd();
const RANK = { passed: 0, skipped: 1, failed: 2, error: 3, collect_error: 4 };

function relative(file) {
  if (typeof file !== "string" || file === "") return "";
  const name = file.startsWith("file://") ? new URL(file).pathname : file;
  return path.relative(CWD, path.resolve(CWD, name)).split(path.sep).join("/");
}

function make(kind, project, file, titles, state) {
  return { kind, project: String(project || ""), file: relative(file), titles: titles.map(String), state };
}

function test(project, file, titles, state) {
  return make("test", project, file, titles, state);
}

function runnerMade(project, file, titles, state) {
  return make("runner", project, file, titles, state);
}

// The worse of two states for one test reported twice (mocha: done() called twice).
function worst(a, b) {
  return RANK[b] > RANK[a] ? b : a;
}

function write(runner, tests) {
  const body = JSON.stringify({ format: "ddra-npm-report", version: 1, runner, tests });
  fs.mkdirSync(path.dirname(TARGET), { recursive: true });
  fs.writeFileSync(TARGET, body + "\n");
}

module.exports = { relative, runnerMade, test, worst, write };

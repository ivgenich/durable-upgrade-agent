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
//
// Under the guard (guard.cjs preloaded, the runner's main process) the report goes through the guard's one
// finish function, which this module claims when the guard loads it, before any repo code. Each reporter
// registers its instance; a second instance, a run end on another object, or a call that does not come from the
// runner's own code (guard.fromRunner) marks the report tampered. In any
// other process under the guard (a worker, a child) nothing is written. Without the guard (step-3 mode) the
// report is written to DDRA_NPM_REPORT, read once when this module loads.
const fs = require("node:fs");
const path = require("node:path");
const guard = require("./guard.cjs");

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

const finish = guard.claim();
let ours = null; // the reporter instance made for this run

// Called by each reporter when it is made (node:test: when node starts the reporter function).
function register(reporter) {
  if (!guard.fromRunner()) guard.taint("our reporter was made by code that is not the runner's");
  if (ours === null) ours = reporter;
  else guard.taint("a second instance of our reporter was made");
}

// Called by the reporters on every runner event: the guard checks its watched entries then (guard.check).
function observe() {
  guard.check();
}

function write(runner, tests, reporter) {
  if (guard.state === "off") {
    const body = JSON.stringify({ format: "ddra-npm-report", version: 1, runner, tests });
    fs.mkdirSync(path.dirname(TARGET), { recursive: true });
    fs.writeFileSync(TARGET, body + "\n");
    return;
  }
  if (finish === null) return; // not the runner's main process
  if (!guard.fromRunner()) guard.taint("the run end did not come from the runner");
  if (reporter !== ours) guard.taint("the run end came from an object that is not our reporter");
  finish(runner, tests);
}

module.exports = { observe, register, relative, runnerMade, test, worst, write };
guard.watch("report", module.exports);

"use strict";
// jest: attached with `--testLocationInResults --reporters=default --reporters=<this file>`; runs in jest's main
// process. With `randomize` jest reports a file's tests in run order, so they are sorted back into declared order
// by their location. Rows of one `test.each` call (or one loop) share a location; rows that also share a title
// cannot be told apart, so they are folded into one entry with the worst state.
const path = require("node:path");
const guard = require("./guard.cjs");
const { observe, register, relative, runnerMade, test, worst, write } = require("./report.cjs");

const JEST_MODULES = ["/@jest/core/build/index.js", "/@jest/reporters/build/index.js",
  "/@jest/test-result/build/index.js", "/jest-runner/build/index.js", "/emittery/index.js"];
const STATES = { passed: "passed", failed: "failed", pending: "skipped", skipped: "skipped", todo: "skipped",
  disabled: "skipped" };

// The project: its displayName, else its rootDir relative to the working directory ("" for the repo root).
function project(config) {
  if (!config) return "";
  const name = config.displayName && (typeof config.displayName === "string" ? config.displayName
    : config.displayName.name);
  if (name) return name;
  return config.rootDir ? relative(path.resolve(config.rootDir)) : "";
}

function declared(a, b) {
  const la = a.location, lb = b.location;
  if (!la || !lb) return 0;
  return la.line - lb.line || la.column - lb.column;
}

// A file's test states must agree with jest's own counts for it (a second source, kept apart in the result).
function checkCounts(result) {
  const n = { passed: 0, failed: 0 };
  for (const c of result.testResults || []) if (c.status in n) n[c.status] += 1;
  if (result.numFailingTests !== n.failed || result.numPassingTests !== n.passed) {
    guard.taint("jest's test counts for a file differ from its test states");
  }
}

class DdraJestReporter {
  constructor() {
    this.tests = [];
    this.failed = 0; // failing test states seen, to compare with jest's own count at run end
    register(this);
    // jest loaded these before it made its reporters; their exports and classes are watched from here on.
    guard.watchLoaded("jest", JEST_MODULES);
  }

  onTestResult(run, result) {
    observe();
    checkCounts(result);
    const proj = project(run && run.context && run.context.config);
    const file = result.testFilePath;
    const cases = [...(result.testResults || [])].sort(declared);
    if (result.testExecError) {
      // A file that throws at import has no tests: a collect error. Otherwise (an afterAll that throws) the file
      // failed although its tests have their own states.
      this.tests.push(runnerMade(proj, file, [], cases.length === 0 ? "collect_error" : "error"));
    }
    const folded = new Map();
    for (const c of cases) {
      if (c.status === "failed") this.failed += 1;
      const item = test(proj, file, [...(c.ancestorTitles || []), c.title], STATES[c.status] || "error");
      const at = c.location ? JSON.stringify([item.titles, c.location.line, c.location.column]) : null;
      const known = at && folded.get(at);
      if (known) {
        known.state = worst(known.state, item.state);
        continue;
      }
      if (at) folded.set(at, item);
      this.tests.push(item);
    }
  }

  onRunComplete(contexts, results) {
    observe();
    if (results && typeof results.numFailedTests === "number" && results.numFailedTests !== this.failed) {
      guard.taint("jest's failed-test count differs from the test states our reporter got");
    }
    write("jest", this.tests, this);
  }

  getLastError() {
    return undefined;
  }
}

guard.watch("reporter.jest", DdraJestReporter.prototype);
module.exports = DdraJestReporter;

"use strict";
// jest: attached with `--testLocationInResults --reporters=default --reporters=<this file>`; runs in jest's main
// process. With `randomize` jest reports a file's tests in run order, so they are sorted back into declared order
// by their location (one `test.each` call shares one location; its rows keep jest's order).
const path = require("node:path");
const { relative, runnerMade, test, write } = require("./report.cjs");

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

class DdraJestReporter {
  constructor() {
    this.tests = [];
  }

  onTestResult(run, result) {
    const proj = project(run && run.context && run.context.config);
    const file = result.testFilePath;
    const cases = [...(result.testResults || [])].sort(declared);
    if (result.testExecError) {
      // A file that throws at import has no tests: a collect error. Otherwise (an afterAll that throws) the file
      // failed although its tests have their own states.
      this.tests.push(runnerMade(proj, file, [], cases.length === 0 ? "collect_error" : "error"));
    }
    for (const c of cases) {
      this.tests.push(test(proj, file, [...(c.ancestorTitles || []), c.title], STATES[c.status] || "error"));
    }
  }

  onRunComplete() {
    write("jest", this.tests);
  }

  getLastError() {
    return undefined;
  }
}

module.exports = DdraJestReporter;

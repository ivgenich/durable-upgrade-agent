"use strict";
// jest: attached with `--reporters=default --reporters=<this file>`; runs in jest's main process.
const { entry, write } = require("./report.cjs");

const STATES = { passed: "passed", failed: "failed", pending: "skipped", skipped: "skipped", todo: "skipped",
  disabled: "skipped" };

class DdraJestReporter {
  constructor() {
    this.tests = [];
  }

  onTestResult(_test, result) {
    const file = result.testFilePath;
    const cases = result.testResults || [];
    if (result.testExecError) {
      // A file that throws at import has no tests: a collect error. Otherwise (an afterAll that throws) the file
      // failed although its tests have their own states: an error entry for the file.
      this.tests.push(entry(file, [], cases.length === 0 ? "collect_error" : "error"));
    }
    for (const c of cases) {
      this.tests.push(entry(file, [...(c.ancestorTitles || []), c.title], STATES[c.status] || "error"));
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

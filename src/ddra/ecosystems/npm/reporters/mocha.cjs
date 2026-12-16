"use strict";
// mocha: attached with `--reporter <this file>`. mocha takes one reporter, so this one also starts mocha's own
// spec reporter (resolved from the working directory, the same copy mocha itself runs) for the usual output.
const { entry, write } = require("./report.cjs");

function spec() {
  try {
    return require(require.resolve("mocha", { paths: [process.cwd()] })).reporters.Spec;
  } catch {
    return null;
  }
}

function titles(runnable) {
  return typeof runnable.titlePath === "function" ? runnable.titlePath() : [runnable.title];
}

function file(runnable) {
  return runnable.file || (runnable.parent && runnable.parent.file) || "";
}

class DdraMochaReporter {
  constructor(runner, options) {
    const Spec = spec();
    if (Spec) new Spec(runner, options); // eslint-disable-line no-new
    const tests = [];
    const add = (runnable, state) => tests.push(entry(file(runnable), titles(runnable), state));
    runner.on("pass", (test) => add(test, "passed"));
    // A failing hook is keyed by the hook ('"before all" hook for "x"'); the tests under it never run.
    runner.on("fail", (test) => add(test, test.type === "hook" ? "error" : "failed"));
    runner.on("pending", (test) => add(test, "skipped"));
    runner.once("end", () => write("mocha", tests));
  }
}

module.exports = DdraMochaReporter;

"use strict";
// mocha: attached with `--reporter <this file>`. mocha takes one reporter, so this one also starts mocha's own
// spec reporter (resolved from the working directory, the same copy mocha itself runs) for the usual output.
// mocha runs a file's tests in declared order (it has no shuffle), serial or --parallel.
const { runnerMade, test, worst, write } = require("./report.cjs");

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

// By runnable type: a test; a hook (keyed by the hook, '"before all" hook for "x"'; the tests under it never
// run); anything else is mocha's own runnable for an error outside any test (with --parallel, a file that throws
// at import), which is a collect error.
function make(runnable, state) {
  if (runnable.type === "test") return test("", file(runnable), titles(runnable), state);
  if (runnable.type === "hook") return runnerMade("", file(runnable), titles(runnable), "error");
  return runnerMade("", file(runnable), titles(runnable), "collect_error");
}

class DdraMochaReporter {
  constructor(runner, options) {
    const Spec = spec();
    if (Spec) new Spec(runner, options); // eslint-disable-line no-new
    const tests = [];
    const seen = new Map(); // one entry per runnable: a test reported twice (done() twice) keeps its worst state
    const add = (runnable, state) => {
      const id = runnable.__mocha_id__ || runnable;
      const known = seen.get(id);
      if (known) {
        known.state = worst(known.state, make(runnable, state).state);
        return;
      }
      const item = make(runnable, state);
      seen.set(id, item);
      tests.push(item);
    };
    runner.on("pass", (t) => add(t, "passed"));
    runner.on("fail", (t) => add(t, "failed"));
    runner.on("pending", (t) => add(t, "skipped"));
    runner.once("end", () => write("mocha", tests));
  }
}

module.exports = DdraMochaReporter;

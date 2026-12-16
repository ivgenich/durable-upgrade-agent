"use strict";
// mocha: attached with `--reporter <this file>`. mocha takes one reporter, so this one also starts mocha's own
// spec reporter (resolved from the working directory, the same copy mocha itself runs) for the usual output.
//
// Order: at run end the tests are listed by walking mocha's suite tree (declared order: a suite's tests, then its
// suites), so `#n` never follows run order. With --parallel the main process has no tree (files load in workers),
// and tests are listed in event order, which is each file's declared order (mocha has no shuffle).
//
// A failing hook stops the tests under its suite. They are listed as tests with state error (a skipped one stays
// skipped), so a target under a broken hook cannot vanish unseen. With --parallel the hook's suite is not known in
// this process, so a failing hook leaves no report at all, and the check fails closed.
const guard = require("./guard.cjs");
const { observe, register, runnerMade, test, worst, write } = require("./report.cjs");
// mocha's classes, watched from when mocha loads this file (before it loads any test file).
const WATCHED = ["Runner", "Runnable", "Test", "Hook", "Suite", "Mocha", "Context"];

function mocha() {
  try {
    return require(require.resolve("mocha", { paths: [process.cwd()] }));
  } catch {
    return null;
  }
}

function spec() {
  const m = mocha();
  return m && m.reporters ? m.reporters.Spec : null;
}

function titles(runnable) {
  return typeof runnable.titlePath === "function" ? runnable.titlePath() : [runnable.title];
}

function file(runnable) {
  return runnable.file || (runnable.parent && runnable.parent.file) || "";
}

function key(runnable) {
  return runnable.__mocha_id__ || runnable;
}

// By runnable type: a test; a hook (keyed by the hook, '"before all" hook for "x"'); anything else is mocha's own
// runnable for an error outside any test (with --parallel, a file that throws at import): a collect error.
function make(runnable, state) {
  if (runnable.type === "test") return test("", file(runnable), titles(runnable), state);
  if (runnable.type === "hook") return runnerMade("", file(runnable), titles(runnable), "error");
  return runnerMade("", file(runnable), titles(runnable), "collect_error");
}

// A test whose pass event came while mocha itself marked it failed: the events were changed on the way.
function checkStates(order) {
  for (const [runnable, item] of order) {
    if (runnable.type === "test" && item.state === "passed" && runnable.state === "failed") {
      guard.taint("a test reported as passed has mocha's own state failed");
      return;
    }
  }
}

function* walk(suite) {
  for (const t of suite.tests || []) yield t;
  for (const s of suite.suites || []) yield* walk(s);
}

class DdraMochaReporter {
  constructor(runner, options) {
    register(this);
    const Spec = spec();
    if (Spec) new Spec(runner, options); // eslint-disable-line no-new
    const seen = new Map(); // one entry per runnable: a test reported twice (done() twice) keeps its worst state
    const order = [];
    const stopped = new Set(); // tests under a failed hook's suite
    let blind = false;
    const add = (runnable, state) => {
      observe();
      const item = make(runnable, state);
      const known = seen.get(key(runnable));
      if (known) {
        known.state = worst(known.state, item.state);
        return;
      }
      seen.set(key(runnable), item);
      order.push([runnable, item]);
    };
    guard.listen(runner, "pass", (t) => add(t, "passed"));
    guard.listen(runner, "fail", (t) => {
      add(t, "failed");
      if (t.type !== "hook") return;
      const suite = t.parent;
      if (!suite || !Array.isArray(suite.tests)) blind = true;
      else for (const s of walk(suite)) stopped.add(s);
    });
    guard.listen(runner, "pending", (t) => add(t, "skipped"));
    guard.listenOnce(runner, "end", () => {
      observe();
      if (blind) return;
      checkStates(order);
      const tests = [];
      const listed = new Set();
      for (const t of walk(runner.suite || {})) {
        const item = seen.get(key(t));
        if (item) tests.push(item);
        else if (stopped.has(t)) tests.push(test("", file(t), titles(t), t.pending ? "skipped" : "error"));
        if (item) listed.add(item);
      }
      for (const [, item] of order) if (!listed.has(item)) tests.push(item);
      write("mocha", tests, this);
    });
  }
}

function watchMocha() {
  const m = mocha();
  if (!m) return;
  for (const name of WATCHED) if (m[name]) guard.watch(`mocha.${name}.prototype`, m[name].prototype);
  if (m.reporters && m.reporters.Base) guard.watch("mocha.reporters.Base.prototype", m.reporters.Base.prototype);
}

watchMocha();
guard.watch("reporter.mocha", DdraMochaReporter.prototype);
module.exports = DdraMochaReporter;

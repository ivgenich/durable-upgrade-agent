// vitest: attached with `--reporter=default --reporter=<this file>`; runs in vitest's main process. The module's
// task tree is in declared order even with `sequence.shuffle` (checked on 5.1.2), so it is walked, not the run.
import { createRequire } from "node:module";

const load = createRequire(import.meta.url);
const guard = load("./guard.cjs");
const { observe, register, runnerMade, test, write } = load("./report.cjs");
// "pending" at run end means the test never finished (an interrupted run): not a pass.
const STATES = { passed: "passed", failed: "failed", skipped: "skipped" };

function titles(task) {
  const out = [task.name];
  for (let p = task.parent; p && p.type === "suite"; p = p.parent) out.unshift(p.name);
  return out;
}

// A test meant to run (mode "run") that vitest skipped because a hook above it failed (a beforeAll in a describe,
// at file top level, or in a setup file: the error sits on that suite or on the module) never ran: an error, like
// a Python fixture error. A test skipped on purpose has mode skip or todo; one that called ctx.skip() has no
// failed suite or module above it.
function state(t) {
  const s = t.result().state;
  if (s === "skipped" && t.options.mode === "run" && underFailedSuite(t)) return "error";
  return STATES[s] || "error";
}

function underFailedSuite(t) {
  for (let p = t.parent; p && (p.type === "suite" || p.type === "module"); p = p.parent) {
    if (p.errors().length > 0) return true;
  }
  return false;
}

export default class DdraVitestReporter {
  constructor() {
    register(this);
  }

  onTestCaseResult() {
    observe();
  }

  onTestRunEnd(testModules) {
    observe();
    const tests = [];
    for (const mod of testModules) {
      const proj = (mod.project && mod.project.name) || "";
      let count = 0;
      for (const t of mod.children.allTests()) {
        count += 1;
        tests.push(test(proj, mod.moduleId, titles(t), state(t)));
      }
      // A suite that fails on its own (a beforeAll that throws): a runner-made entry, besides its tests' errors.
      for (const suite of mod.children.allSuites()) {
        if (suite.errors().length > 0) tests.push(runnerMade(proj, mod.moduleId, titles(suite), "error"));
      }
      if (count === 0 && mod.state() === "failed") {
        tests.push(runnerMade(proj, mod.moduleId, [], "collect_error"));
      } else if (mod.errors().length > 0) {
        tests.push(runnerMade(proj, mod.moduleId, [], "error"));
      }
    }
    write("vitest", tests, this);
  }
}

guard.watch("reporter.vitest", DdraVitestReporter.prototype);

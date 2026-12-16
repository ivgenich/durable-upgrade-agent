// vitest: attached with `--reporter=default --reporter=<this file>`; runs in vitest's main process.
import { createRequire } from "node:module";

const { entry, write } = createRequire(import.meta.url)("./report.cjs");
// "pending" at run end means the test never finished (an interrupted run): not a pass.
const STATES = { passed: "passed", failed: "failed", skipped: "skipped" };

function titles(task) {
  const out = [task.name];
  for (let p = task.parent; p && p.type === "suite"; p = p.parent) out.unshift(p.name);
  return out;
}

export default class DdraVitestReporter {
  onTestRunEnd(testModules) {
    const tests = [];
    for (const mod of testModules) {
      let count = 0;
      for (const test of mod.children.allTests()) {
        count += 1;
        tests.push(entry(mod.moduleId, titles(test), STATES[test.result().state] || "error"));
      }
      // A suite that fails on its own (a beforeAll that throws): an error entry keyed by the suite. Its tests are
      // reported as skipped.
      for (const suite of mod.children.allSuites()) {
        if (suite.errors().length > 0) tests.push(entry(mod.moduleId, titles(suite), "error"));
      }
      if (count === 0 && mod.state() === "failed") {
        tests.push(entry(mod.moduleId, [], "collect_error"));
      } else if (mod.errors().length > 0) {
        tests.push(entry(mod.moduleId, [], "error"));
      }
    }
    write("vitest", tests);
  }
}

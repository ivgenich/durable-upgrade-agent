// vitest: attached with `--reporter=default --reporter=<this file>`; runs in vitest's main process. The module's
// task tree is in declared order even with `sequence.shuffle` (checked on 5.1.2), so it is walked, not the run.
import { createRequire } from "node:module";

const { runnerMade, test, write } = createRequire(import.meta.url)("./report.cjs");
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
      const proj = (mod.project && mod.project.name) || "";
      let count = 0;
      for (const t of mod.children.allTests()) {
        count += 1;
        tests.push(test(proj, mod.moduleId, titles(t), STATES[t.result().state] || "error"));
      }
      // A suite that fails on its own (a beforeAll that throws); its tests are reported as skipped.
      for (const suite of mod.children.allSuites()) {
        if (suite.errors().length > 0) tests.push(runnerMade(proj, mod.moduleId, titles(suite), "error"));
      }
      if (count === 0 && mod.state() === "failed") {
        tests.push(runnerMade(proj, mod.moduleId, [], "collect_error"));
      } else if (mod.errors().length > 0) {
        tests.push(runnerMade(proj, mod.moduleId, [], "error"));
      }
    }
    write("vitest", tests);
  }
}

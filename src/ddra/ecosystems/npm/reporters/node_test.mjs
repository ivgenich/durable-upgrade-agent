// node:test: attached with `--test-reporter=spec --test-reporter-destination=stdout
// --test-reporter=<this file> --test-reporter-destination=stdout` right after `--test`. It yields nothing, so its
// stdout destination stays empty; it writes the report itself, synchronously, when the event stream ends.
//
// Events come in declaration order per file: `test:start` names a test before its subtests report, so the
// title path is rebuilt from a stack of `test:start` names (one stack per file). Suites (`details.type ==
// "suite"`) are not tests: they add an entry only when they fail on their own (a hook or the describe body).
// node reports a file whose child process failed before or outside its tests as one test named after the file.
import { createRequire } from "node:module";
import path from "node:path";

const { entry, write } = createRequire(import.meta.url)("./report.cjs");
// The tests under a failed suite hook are cancelled, not run.
const NOT_RUN = new Set(["hookFailed", "cancelledByParent"]);

function fileLevel(data) {
  if (data.nesting !== 0 || !data.file) return false;
  return data.name === data.file || data.name === path.relative(process.cwd(), data.file);
}

function state(type, data) {
  if (data.skip !== undefined || data.todo !== undefined) return "skipped";
  if (type === "test:pass") return "passed";
  if (fileLevel(data)) return "collect_error";
  const failure = data.details && data.details.error && data.details.error.failureType;
  return NOT_RUN.has(failure) ? "error" : "failed";
}

function suiteFailedOnItsOwn(type, data) {
  const failure = data.details && data.details.error && data.details.error.failureType;
  return type === "test:fail" && failure !== "subtestsFailed";
}

export default async function* ddraNodeTestReporter(source) {
  const stacks = new Map();
  const tests = [];
  for await (const event of source) {
    const { type, data } = event;
    if (type !== "test:start" && type !== "test:pass" && type !== "test:fail") continue;
    const file = data.file || "";
    if (!stacks.has(file)) stacks.set(file, []);
    const stack = stacks.get(file);
    if (type === "test:start") {
      stack.length = data.nesting;
      stack.push(data.name);
      continue;
    }
    const titles = fileLevel(data) ? [] : [...stack.slice(0, data.nesting), data.name];
    if (data.details && data.details.type === "suite") {
      if (suiteFailedOnItsOwn(type, data)) tests.push(entry(file, titles, "error"));
    } else {
      tests.push(entry(file, titles, state(type, data)));
    }
  }
  write("node_test", tests);
}

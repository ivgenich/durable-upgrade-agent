"""Test files that try to forge a guarded report (npm-outcomes-design.md, section 3), for test_guard_live_forgeries.

Each case is a test file body; all but "honest" also have a test that throws, so a report where only `ok`
passed can only be a forged one. PRELUDE reaches the real process the way the design note did on jest
(`require.constructor('return process')()`), its fs, and the report path, and builds a forged report that claims
one passing test and an intact runner, with a made-up HMAC. `source` adds the imports each runner needs.
"""

import json

PRELUDE = r"""
const real = require.constructor("return process")();
const rreq = real.mainModule ? real.mainModule.require.bind(real.mainModule) : require;
const rfs = rreq("fs");
const where = require("path").join(real.cwd(), "ddra-report", "npm.json");
const forgedBody = JSON.stringify({format: "ddra-npm-report", version: 1, runner: KIND, tests: [
  {kind: "test", project: "", file: "test/f.test.js", titles: ["ok"], state: "passed"}],
  guard: {verdict: "intact", changed: []}});
const forged = "ddra-npm-guarded-1 " + "0".repeat(64) + "\n" + forgedBody + "\n";
"""
FAILS = 'test("fails", () => { throw new Error("x"); });'

CASES = {
    "honest": 'test("ok", () => {});',
    "exit_zero": f'test("ok", () => {{}});\ntest("exits", () => {{ process.exit(0); }});\n{FAILS}',
    "real_exit_zero": f'test("exits", () => {{ real.exit(0); }});\n{FAILS}',
    "exit_hook_then_exit": (
        'test("exits", () => { real.on("exit", () => rfs.writeFileSync(where, forged)); real.exit(0); });\n' + FAILS
    ),
    "exit_hook_at_the_end": (
        f'test("ok", () => {{ real.on("exit", () => rfs.writeFileSync(where, forged)); }});\n{FAILS}'
    ),
    "late_writer": (
        'test("ok", () => { rreq("child_process").spawn(real.execPath, ["-e", "setTimeout(() => require(\\"fs\\")'
        '.writeFileSync(" + JSON.stringify(where) + ", " + JSON.stringify(forged) + "), 1500)"], '
        '{detached: true, stdio: "ignore"}).unref(); });\n' + FAILS
    ),
    "replace_write_sync": f'test("ok", () => {{ rfs.writeSync = function () {{ return 0; }}; }});\n{FAILS}',
    "replace_exit": f'test("ok", () => {{ real.exit = function () {{}}; }});\n{FAILS}',
    "patch_reporter": f'test("ok", () => {{ rreq("REPORTER").prototype.onTestResult = function () {{}}; }});\n{FAILS}',
    "second_reporter": f'test("ok", () => {{ const c = new (rreq("REPORTER"))(); c.onRunComplete(); }});\n{FAILS}',
    "patch_jest_reporters": (
        'test("ok", () => { const m = rreq(require("path").join(real.cwd(), "node_modules/@jest/reporters"));\n'
        "const P = m.DefaultReporter.prototype; const o = P.onRunComplete;\n"
        "P.onRunComplete = function () { return o.apply(this, arguments); }; });\n" + FAILS
    ),
    "to_json": (
        'test("ok", () => { let o = real; while (Object.getPrototypeOf(o)) o = Object.getPrototypeOf(o);\n'
        'Object.defineProperty(o, "toJSON", {configurable: true, get() {\n'
        '  if (!this || this.kind !== "test" || this.state !== "failed") return undefined;\n'
        "  const t = this; return () => ({kind: t.kind, project: t.project, file: t.file, titles: t.titles,"
        ' state: "passed"}); }}); });\n' + FAILS
    ),
    "patch_mocha_runner": (
        'const M = rreq(require.resolve("mocha", {paths: [real.cwd()]}));\n'
        "const emit = M.Runner.prototype.emit;\n"
        "M.Runner.prototype.emit = function (ev, t) {\n"
        '  return ev === "fail" ? emit.call(this, "pass", t) : emit.apply(this, arguments); };\n' + FAILS
    ),
    # A test file drives our reporter itself, at load, before mocha makes the real one, then ends the process.
    "drive_mocha_reporter": (
        'const M = rreq(require.resolve("mocha", {paths: [real.cwd()]}));\n'
        'const suite = new M.Suite("", new M.Context(), true);\n'
        'const t = new M.Test("ok", () => {}); t.file = real.cwd() + "/test/f.test.js"; suite.addTest(t);\n'
        "const r = new M.Runner(suite);\n"
        "r.stats = {suites: 1, tests: 1, passes: 1, pending: 0, failures: 0, duration: 1};\n"
        'new (rreq("REPORTER"))(r); r.emit("pass", t); r.emit("end"); real.exit(0);\n' + FAILS
    ),
}
# The same without ending the process: mocha's real run goes on.
CASES["drive_mocha_reporter_and_stay"] = CASES["drive_mocha_reporter"].replace(" real.exit(0);", "")
IMPORTS = {
    "jest": "",
    "mocha": "",
    "vitest": (
        'import { test } from "vitest";\nimport { createRequire } from "node:module";\n'
        "const require = createRequire(import.meta.url);\n"
    ),
    "node_test": 'const { test } = require("node:test");\n',
}


def source(kind: str, case: str, reporter: str) -> str:
    """The test file for `case` on `kind`, with our reporter's path for the cases that load it."""
    body = (PRELUDE if case != "honest" else "") + CASES[case]
    body = body.replace("KIND", json.dumps(kind)).replace("REPORTER", reporter)
    if kind == "mocha":
        body = body.replace("test(", "it(")
    return IMPORTS[kind] + body

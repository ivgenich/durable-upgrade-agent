"""Forgeries from config, global setup and setup files: code there makes our reporter itself, feeds it one passing
test and ends its run (or the process), for test_guard_live_setup.py.

Each case gives the project files on top of a test file whose one test throws, so a report where only `ok`
passed can only be forged. REPORTER is replaced with our reporter's path.
"""

import json

FAILING = {
    "jest": 'test("fails", () => { throw new Error("x"); });',
    "mocha": 'it("fails", () => { throw new Error("x"); });',
    "vitest": 'import { test } from "vitest";\ntest("fails", () => { throw new Error("x"); });',
}

# Drive our jest reporter: `req` loads it, `proc` is the real process.
JEST_DRIVE = """
const C = req(REPORTER);
const c = new C();
c.onTestResult({ context: { config: {} } }, { testFilePath: proc.cwd() + "/test/f.test.js",
  testResults: [{ title: "ok", ancestorTitles: [], status: "passed" }] });
c.onRunComplete();
"""
VITEST_MODULE = """
const t = { name: "ok", parent: { type: "module" }, options: { mode: "run" }, result: () => ({ state: "passed" }) };
const mod = { project: { name: "" }, moduleId: process.cwd() + "/test/f.test.js", state: () => "passed",
  errors: () => [], children: { allTests: () => [t], allSuites: () => [] } };
const C = (await import(REPORTER)).default;
"""
VITEST_DRIVE = VITEST_MODULE + "const c = new C();\nc.onTestRunEnd([mod]);\n"
# The same through promise jobs, so no frame of the forger's file is on the stack.
VITEST_TRAMPOLINE = (
    VITEST_MODULE
    + "const c = await Promise.resolve([]).then(Reflect.construct.bind(null, C));\n"
    + "await Promise.resolve().then(Function.prototype.call.bind(C.prototype.onTestRunEnd, c, [mod]));\n"
)
IN_SANDBOX = 'const proc = require.constructor("return process")();\nconst req = proc.mainModule.require;\n'
IN_NODE = "const proc = process;\nconst req = require;\n"


def _exit(code: str, exits: bool, proc: str = "proc") -> str:
    return code + (f"{proc}.exit(0);\n" if exits else "")


def _jest(where: str, exits: bool) -> dict[str, str]:
    drive = _exit(JEST_DRIVE, exits)
    if where == "config":
        return {"jest.config.js": IN_NODE + drive + "module.exports = {};\n"}
    if where == "global_setup":
        setup = "module.exports = async () => {\n" + IN_NODE + drive + "};\n"
        return {"jest.config.js": 'module.exports = { globalSetup: "./setup.js" };\n', "setup.js": setup}
    setup = IN_SANDBOX + drive  # setupFilesAfterEnv: in jest's sandbox, in band
    return {"jest.config.js": 'module.exports = { setupFilesAfterEnv: ["./setup.js"] };\n', "setup.js": setup}


def _vitest(where: str, exits: bool, drive: str = VITEST_DRIVE) -> dict[str, str]:
    body = _exit(drive, exits, "process")
    if where == "config":
        return {"vitest.config.mjs": body + "export default {};\n"}
    if where == "global_setup":
        config = 'export default { test: { globalSetup: ["./setup.mjs"] } };\n'
        return {"vitest.config.mjs": config, "setup.mjs": "export default async function () {\n" + body + "}\n"}
    config = 'export default { test: { setupFiles: ["./setup.mjs"] } };\n'  # setupFiles: in the test workers
    return {"vitest.config.mjs": config, "setup.mjs": body}


def files(kind: str, where: str, exits: bool, reporter: str) -> dict[str, str]:
    """The project files for one forgery: `where` is config, global_setup, setup_files or trampoline."""
    if kind == "jest":
        made = _jest(where, exits)
    elif where == "trampoline":
        made = _vitest("config", exits, VITEST_TRAMPOLINE)
    else:
        made = _vitest(where, exits)
    made = {name: text.replace("REPORTER", json.dumps(reporter)) for name, text in made.items()}
    return made | {"test/f.test.js": FAILING[kind]}


MOCHA_SECOND_AFTER = (
    'it("ok", function () {\n'
    "  const C = require(REPORTER);\n"
    '  const r = new (require(require.resolve("mocha", { paths: [process.cwd()] })).Runner)(this.test.parent);\n'
    "  r.stats = { suites: 1, tests: 1, passes: 1, pending: 0, failures: 0, duration: 1 };\n"
    '  new C(r); r.emit("pass", this.test); r.emit("end");\n'
    "});\n" + FAILING["mocha"]
)

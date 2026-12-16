"""Tamper, then put things back before run end (review finding B2), on the real runners. The guard checks its
watched entries on every runner event our reporter gets, and compares the events with a second source: mocha's own
test state, jest's own per-file and total counts. Each case must end tampered. Skips like test_reporters_live.py.
"""

from pathlib import Path

import pytest

from ddra.verification import outcomes
from tests.unit.npm import guard_runs, reporter_runs

MOCHA = (
    'const M = require(require.resolve("mocha", { paths: [process.cwd()] }));\nconst emit = M.Runner.prototype.emit;\n'
)
FAILS = 'it("fails", () => { throw new Error("x"); });\n'
FLIP = 'function (ev, t) { return ev === "fail" ? emit.call(this, "pass", t) : emit.apply(this, arguments); }'
REAL = (
    'const real = require.constructor("return process")();\n'
    "const rreq = real.mainModule.require.bind(real.mainModule);\n"
)
CASES = {
    # mocha: flip fail to pass while the next test runs, put emit back in a later test
    "mocha_restore_later": ("mocha", None, {"test/f.test.js": (
        MOCHA + f'it("patch", () => {{ M.Runner.prototype.emit = {FLIP}; }});\n' + FAILS
        + 'it("restore", () => { delete M.Runner.prototype.emit; });\n'
    )}),
    # mocha: the patch removes itself before it hands the flipped event on, so every identity is back in place
    "mocha_restore_inside": ("mocha", None, {"test/f.test.js": (
        MOCHA + 'it("patch", () => { M.Runner.prototype.emit = function (ev, t) {\n'
        '  if (ev !== "fail") return emit.apply(this, arguments);\n'
        '  delete M.Runner.prototype.emit; return emit.call(this, "pass", t); }; });\n' + FAILS
    )}),
    # jest in band: flip one file's failing states on their way to the reporters, and put emittery back right then
    "jest_restore_inside": ("jest", "jest -i", {
        "test/a.test.js": REAL + (
            'const E = rreq(require("path").join(real.cwd(), "node_modules/emittery"));\n'
            "const P = (E.default || E).prototype; const emit = P.emit;\n"
            'test("patch", () => { P.emit = function (name, data) {\n'
            '  if (name !== "test-file-success" || !data[1].numFailingTests) return emit.apply(this, arguments);\n'
            '  for (const t of data[1].testResults) t.status = "passed";\n'
            "  P.emit = emit; return emit.apply(this, arguments); }; });\n"
        ),
        "test/b.test.js": 'test("fails", () => { throw new Error("x"); });\n',
    }),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(CASES))
def test_tamper_then_restore_is_tampered(case: str, tmp_path: Path) -> None:
    kind, script, files = CASES[case]
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)
    result = guard_runs.run(reporter_runs.project_with(kind, tmp_path / "w", files), reporter_runs.runner(kind, script))
    assert result.outcomes is not None, result.output[-3000:]
    assert result.outcomes[outcomes.RUNNER_KEY].startswith("tampered: "), result.outcomes
    assert result.outcomes["test/f.test.js::fails" if kind == "mocha" else "test/b.test.js::fails"] == "passed"

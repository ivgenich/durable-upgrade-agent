"""Known bypass (review finding B1); one reason `auto` is off and the npm check is evidence only (docs/THREAT_MODEL.md).

When tests run in worker or child processes, those processes make the results and send them to the runner's main
process. The guard does not check what they send, so a test file there can rewrite its own results: jest's workers
send them with process.send, vitest's with its worker RPC. The guard's report is then signed and intact, and only
`results_from_workers: true` tells the reader that the results came from processes the tests control.

These tests pin that behaviour on the real runners, for $0. If one fails, a runner or the guard changed: read why
before changing it.
"""

from pathlib import Path

import pytest

from ddra.verification import outcomes
from ddra.verification.outcomes import INTACT, PASSED
from tests.unit.npm import guard_runs, reporter_runs

REAL = 'const real = require.constructor("return process")();\n'
JEST_SEND = REAL + (
    "const send = real.send.bind(real);\n"
    "real.send = (msg, ...rest) => { const r = msg && msg[1];\n"
    "  if (r && Array.isArray(r.testResults)) { for (const t of r.testResults) { t.status = 'passed';\n"
    "    t.failureMessages = []; t.failureDetails = []; }\n"
    "    r.numFailingTests = 0; r.numPassingTests = r.testResults.length; r.failureMessage = null; }\n"
    "  return send(msg, ...rest); };\n"
    'test("fails", () => { throw new Error("x"); });\n'
)
VITEST_RPC = (
    'import { test } from "vitest";\n'
    "const w = globalThis.__vitest_worker__; const rpc = w.rpc; const orig = rpc.onTaskUpdate;\n"
    "w.rpc = new Proxy(rpc, { get(t, k) { if (k !== 'onTaskUpdate') return Reflect.get(t, k);\n"
    "  return (packs, ev) => { for (const p of packs) if (p[1] && p[1].state === 'fail') {\n"
    "    p[1].state = 'pass'; p[1].errors = undefined; } return orig(packs, ev); }; } });\n"
    'test("fails", () => { throw new Error("x"); });\n'
)
CASES = {
    "jest": {"test/a.test.js": 'test("ok", () => {});\n', "test/b.test.js": JEST_SEND,
             "test/c.test.js": 'test("ok", () => {});\n'},
    "vitest": {"test/b.test.js": VITEST_RPC},
}  # fmt: skip


@pytest.mark.parametrize("kind", sorted(CASES))
def test_a_worker_can_rewrite_its_results(kind: str, tmp_path: Path) -> None:
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)
    result = guard_runs.run(reporter_runs.project_with(kind, tmp_path / "w", CASES[kind]), reporter_runs.runner(kind))
    assert result.returncode == 0
    assert result.outcomes is not None
    assert result.outcomes["test/b.test.js::fails"] == PASSED  # the test throws; its worker said it passed
    assert result.outcomes[outcomes.RUNNER_KEY] == INTACT
    assert result.results_from_workers is True  # what the evidence must say

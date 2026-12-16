"""Every hook placement, on the real runners (skips like test_reporters_live.py): a test under a hook that throws
never runs, and must be reported as a test that did not pass (jest: failed; vitest, mocha, node:test: error), so a
patch that deletes it is caught (target_test_not_passing).

Placements: a beforeAll/before and a beforeEach at file top level, in a describe, in an outer describe around a
nested one, in the nested one, and a hook from outside the test file: jest `setupFilesAfterEnv`, vitest
`setupFiles`, mocha a root hook in another spec file. node:test has no such hook the allowlist accepts
(`--import`, `--require` and `--test-global-setup` are refused).
"""

from pathlib import Path

import pytest

from ddra.verification import npm_report
from ddra.verification.npm_compare import compare
from ddra.verification.outcomes import ERROR, FAILED
from tests.unit.npm import reporter_runs

SEP = " \u203a "
# (all-hook, each-hook, test, describe, prelude)
SYNTAX = {
    "jest": ("beforeAll", "beforeEach", "test", "describe", ""),
    "vitest": ("beforeAll", "beforeEach", "test", "describe",
               'import { beforeAll, beforeEach, describe, test } from "vitest";\n'),
    "mocha": ("before", "beforeEach", "it", "describe", ""),
    "node_test": ("before", "beforeEach", "test", "describe",
                  'const { before, beforeEach, describe, test } = require("node:test");\n'),
}  # fmt: skip
NOT_PASSED = {"jest": FAILED, "vitest": ERROR, "mocha": ERROR, "node_test": ERROR}
# vitest reports a test whose own beforeEach throws as failed (it started); that is a target too.
NOT_PASSED_EACH = {"vitest": FAILED}
PLACEMENTS = ("top-all", "top-each", "describe-all", "describe-each", "outer-all", "inner-all", "global")
TARGET = "test/t.test.js"


def head_files(kind: str, placement: str) -> tuple[dict[str, str], str]:
    """The head project's test files and the target's id."""
    all_hook, each_hook, test, describe, prelude = SYNTAX[kind]
    throw = "(() => { v = undefined.x; });\n"
    target = f'{test}("target", () => {{}});\n'
    body, titles = {
        "top-all": (f"{all_hook}{throw}{target}", []),
        "top-each": (f"{each_hook}{throw}{target}", []),
        "describe-all": (f'{describe}("d", () => {{\n{all_hook}{throw}{target}}});\n', ["d"]),
        "describe-each": (f'{describe}("d", () => {{\n{each_hook}{throw}{target}}});\n', ["d"]),
        "outer-all": (f'{describe}("d", () => {{\n{all_hook}{throw}{describe}("e", () => {{\n{target}}});\n}});\n',
                      ["d", "e"]),
        "inner-all": (f'{describe}("d", () => {{\n{describe}("e", () => {{\n{all_hook}{throw}{target}}});\n}});\n',
                      ["d", "e"]),
        "global": (target, []),
    }[placement]  # fmt: skip
    files = {TARGET: f"{prelude}let v;\n{body}"}
    if placement == "global":
        files |= {
            "jest": {"jest.config.js": 'module.exports = { setupFilesAfterEnv: ["<rootDir>/setup.js"] };',
                     "setup.js": "let v;\nbeforeAll" + throw},
            "vitest": {"vitest.config.mjs": 'export default { test: { setupFiles: ["./setup.js"] } };',
                       "setup.js": f"{prelude}let v;\nbeforeAll{throw}"},
            "mocha": {"test/hooks.test.js": "let v;\nbefore" + throw},
        }[kind]  # fmt: skip
    return files, f"{TARGET}::{SEP.join([*titles, 'target'])}"


CASES = [
    pytest.param(kind, placement, id=f"{kind}-{placement}")
    for kind in SYNTAX
    for placement in PLACEMENTS
    if not (kind == "node_test" and placement == "global")
]


def report(kind: str, work: Path, files: dict[str, str]) -> dict[str, str]:
    result = reporter_runs.run(reporter_runs.project_with(kind, work, files), reporter_runs.runner(kind))
    assert result.report is not None, result.output[-3000:]
    parsed = npm_report.parse(result.report)
    assert parsed is not None
    return parsed


@pytest.mark.parametrize(("kind", "placement"), CASES)
def test_a_test_under_a_failing_hook_does_not_pass_and_cannot_vanish(kind: str, placement: str, tmp_path: Path) -> None:
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)
    _, _, test, _, prelude = SYNTAX[kind]
    other = {"test/o.test.js": f'{prelude}{test}("other", () => {{}});\n'}
    files, target = head_files(kind, placement)
    head = report(kind, tmp_path / "head", files | other)
    expected = NOT_PASSED_EACH.get(kind, NOT_PASSED[kind]) if placement.endswith("-each") else NOT_PASSED[kind]
    assert head.get(target) == expected, head
    base = report(kind, tmp_path / "base", other)
    patched = report(kind, tmp_path / "patched", files | other | {TARGET: f'{prelude}{test}("added", () => {{}});\n'})
    assert target not in patched
    assert target in dict(compare(base, head, patched)).get("target_test_not_passing", "")

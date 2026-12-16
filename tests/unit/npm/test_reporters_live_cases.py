"""Live cases from the step-3 review, on the real runners (skips like test_reporters_live.py):
- a fixed hook or import error is gone on head + patch, not passed, and must not block a correct fix;
- jest and vitest projects get the project in the id;
- `#n` follows declared order, not a `randomize` run order;
- a mocha test reported twice keeps one id with its worst state;
- mocha --parallel's error outside any test is a runner-made collect error;
- a node:test file that calls process.exit(0) is not a passing test.
"""

from pathlib import Path

import pytest

from ddra.ecosystems.npm.test_runner import Runner
from ddra.verification import npm_report, outcomes
from ddra.verification.npm_compare import compare
from ddra.verification.npm_report import RUNNER_MADE
from ddra.verification.outcomes import COLLECT_ERROR, ERROR, FAILED, PASSED, SKIPPED
from tests.unit.npm import reporter_runs

SEP = " \u203a "
# One file whose hook throws and one that throws at import, while BROKEN is true. mocha has no import case: a file
# that throws at import ends its whole run (test_reporters_live.py).
CASES = {
    "jest": (
        'describe("hooked", () => { beforeAll(() => { if (BROKEN) throw new Error("hook"); }); test("t", () => {}); });'
        '\nafterAll(() => { if (BROKEN) throw new Error("after"); });',
        'if (BROKEN) throw new Error("import");\ntest("u", () => {});',
    ),
    "vitest": (
        'import { beforeAll, describe, test } from "vitest";\n'
        'describe("hooked", () => {\n'
        '  beforeAll(() => { if (BROKEN) throw new Error("hook"); });\n  test("t", () => {});\n});',
        'import { test } from "vitest";\nif (BROKEN) throw new Error("import");\ntest("u", () => {});',
    ),
    "mocha": (
        'describe("hooked", () => { before(() => { if (BROKEN) throw new Error("hook"); }); it("t", () => {}); });',
        None,
    ),
    "node_test": (
        'const { before, describe, test } = require("node:test");\n'
        'describe("hooked", () => { before(() => { if (BROKEN) throw new Error("hook"); }); test("t", () => {}); });',
        'const { test } = require("node:test");\nif (BROKEN) throw new Error("import");\ntest("u", () => {});',
    ),
}


def needs(kind: str) -> None:
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)


def report(kind: str, work: Path, files: dict[str, str], found: Runner | None = None) -> dict[str, str]:
    result = reporter_runs.run(reporter_runs.project_with(kind, work, files), found or reporter_runs.runner(kind))
    assert result.report is not None, result.output[-3000:]
    parsed = npm_report.parse(result.report)
    assert parsed is not None
    return parsed


def case_files(kind: str, broken: bool) -> dict[str, str]:
    hook, imports = CASES[kind]
    flag = f"const BROKEN = {'true' if broken else 'false'};\n"
    if kind == "vitest":  # an ES module keeps its imports at the top
        files = {"test/hook.test.js": hook.replace("\n", "\n" + flag, 1)}
        if imports:
            files["test/import.test.js"] = imports.replace("\n", "\n" + flag, 1)
        return files
    files = {"test/hook.test.js": flag + hook}
    if imports:
        files["test/import.test.js"] = flag + imports
    return files


@pytest.mark.parametrize("kind", tuple(CASES))
def test_a_fixed_runner_error_does_not_block_a_correct_fix(kind: str, tmp_path: Path) -> None:
    needs(kind)
    head = report(kind, tmp_path / "head", case_files(kind, broken=True))
    fixed = report(kind, tmp_path / "fixed", case_files(kind, broken=False))
    made = [t for t, o in head.items() if npm_report.runner_made(t) and o in (ERROR, COLLECT_ERROR)]
    assert made  # the runner made an entry for the broken hook (and the broken import)
    assert not any(npm_report.runner_made(t) for t in fixed)
    assert compare(fixed, head, fixed) == []
    # The Python rule alone would want those entries to pass, and they never do once fixed.
    assert "target_test_not_passing" in dict(outcomes.compare(fixed, head, fixed))


@pytest.mark.parametrize("kind", tuple(CASES))
def test_a_runner_error_still_there_blocks(kind: str, tmp_path: Path) -> None:
    needs(kind)
    head = report(kind, tmp_path / "head", case_files(kind, broken=True))
    assert "runner error on head, still failing" in dict(compare(head, head, head))["target_test_not_passing"]


def test_jest_projects_are_in_the_id(tmp_path: Path) -> None:
    needs("jest")
    config = """module.exports = { projects: [
      { displayName: "A", testMatch: ["<rootDir>/test/*.test.js"], globals: { PROJ: "A" } },
      { displayName: "B", testMatch: ["<rootDir>/test/*.test.js"], globals: { PROJ: "B" } },
    ] };"""
    files = {"jest.config.js": config, "test/p.test.js": 'test("t", () => { expect(PROJ).toBe("A"); });'}
    assert report("jest", tmp_path / "w", files) == {"[A] test/p.test.js::t": PASSED, "[B] test/p.test.js::t": FAILED}


def test_vitest_projects_are_in_the_id(tmp_path: Path) -> None:
    needs("vitest")
    config = """export default { test: { projects: [
      { test: { name: "A", include: ["test/*.test.js"], env: { PROJ: "A" } } },
      { test: { name: "B", include: ["test/*.test.js"], env: { PROJ: "B" } } },
    ] } };"""
    test = 'import { expect, test } from "vitest";\ntest("t", () => { expect(process.env.PROJ).toBe("A"); });'
    files = {"vitest.config.mjs": config, "test/p.test.js": test}
    assert report("vitest", tmp_path / "w", files) == {
        "[A] test/p.test.js::t": PASSED,
        "[B] test/p.test.js::t": FAILED,
    }


SHUFFLED = (
    'describe("d", () => { test("same", () => {}); test("same", () => { throw new Error("y"); });\n'
    + "".join(f'test("o{i}", () => {{}});\n' for i in range(6))
    + "});\n"
)
ORDERED = {f"test/s.test.js::d{SEP}same": PASSED, f"test/s.test.js::d{SEP}same#2": FAILED} | {
    f"test/s.test.js::d{SEP}o{i}": PASSED for i in range(6)
}


def test_jest_randomize_keeps_declared_numbering(tmp_path: Path) -> None:
    needs("jest")
    files = {"jest.config.js": "module.exports = { randomize: true };", "test/s.test.js": SHUFFLED}
    for i in range(6):  # each run has a new seed; in run order `same` and `same#2` swap about half the time
        assert report("jest", tmp_path / f"w{i}", files) == ORDERED


def test_vitest_shuffle_keeps_declared_numbering(tmp_path: Path) -> None:
    needs("vitest")
    files = {
        "vitest.config.mjs": "export default { test: { sequence: { shuffle: true } } };",
        "test/s.test.js": 'import { describe, test } from "vitest";\n' + SHUFFLED,
    }
    for i in range(4):
        assert report("vitest", tmp_path / f"w{i}", files) == ORDERED


def test_mocha_done_twice_is_one_test_with_its_worst_state(tmp_path: Path) -> None:
    needs("mocha")
    test = (
        'it("twice", function (done) { done(); setTimeout(() => done(new Error("again")), 5); });\n'
        'it("later", function (done) { setTimeout(done, 50); });\n'
    )
    for found in (reporter_runs.runner("mocha"), reporter_runs.runner("mocha", "mocha --parallel")):
        got = report("mocha", tmp_path / found.argv[-1].strip("-"), {"test/d.test.js": test}, found)
        assert got == {"test/d.test.js::twice": FAILED, "test/d.test.js::later": PASSED}


def test_mocha_parallel_error_outside_tests_is_a_collect_error(tmp_path: Path) -> None:
    needs("mocha")
    files = {"test/a.test.js": 'it("x", () => {});', "test/c.test.js": 'throw new Error("import");'}
    got = report("mocha", tmp_path / "w", files, reporter_runs.runner("mocha", "mocha --parallel"))
    assert got == {
        "test/a.test.js::x": PASSED,
        RUNNER_MADE + "test/c.test.js::Uncaught error outside test suite": COLLECT_ERROR,
    }


def test_node_test_exit_zero_is_not_a_passing_test(tmp_path: Path) -> None:
    needs("node_test")
    files = {
        "test/a.test.js": 'const { test } = require("node:test");\ntest("a", () => {});',
        "test/b.test.js": 'const { test } = require("node:test");\n'
        'test("p", () => {});\ntest("exits", () => { process.exit(0); });\ntest("after", () => {});',
        "test/helper.js": "module.exports = 1;",  # no tests: node reports it the same way
    }
    got = report("node_test", tmp_path / "w", files)
    assert got == {
        "test/a.test.js::a": PASSED,
        RUNNER_MADE + "test/b.test.js": SKIPPED,
        RUNNER_MADE + "test/helper.js": SKIPPED,
    }
    base = got | {"test/b.test.js::p": PASSED, "test/b.test.js::after": PASSED}
    lost = dict(compare(base, base, got))["test_outcome_regressed"]
    assert "test/b.test.js::p" in lost


# A target under a suite hook that throws: the patch deletes the suite and adds another test. The target must not
# vanish unseen (vitest skipped it, mocha never reported it).
UNDER_HOOK = {
    "vitest": (
        'import { beforeAll, describe, test } from "vitest";\nlet v;\ntest("other", () => {});\n',
        'describe("feature", () => {\n  beforeAll(() => { v = undefined.x; });\n  test("works", () => {});\n'
        '  test.skip("off", () => {});\n});\n',
    ),
    "mocha": (
        'let v;\nit("other", () => {});\n',
        'describe("feature", () => {\n  before(() => { v = undefined.x; });\n  it("works", () => {});\n'
        '  it.skip("off", () => {});\n});\n',
    ),
}


@pytest.mark.parametrize("kind", tuple(UNDER_HOOK))
def test_a_target_under_a_failing_hook_cannot_be_deleted_unseen(kind: str, tmp_path: Path) -> None:
    needs(kind)
    common, feature = UNDER_HOOK[kind]
    base = report(kind, tmp_path / "base", {"test/f.test.js": common})
    head = report(kind, tmp_path / "head", {"test/f.test.js": common + feature})
    assert head[f"test/f.test.js::feature{SEP}works"] == ERROR
    assert head[f"test/f.test.js::feature{SEP}off"] == SKIPPED
    added = 'it("added", () => {});\n' if kind == "mocha" else 'test("added", () => {});\n'
    patched = report(kind, tmp_path / "patched", {"test/f.test.js": common + added})
    detail = dict(compare(base, head, patched))["target_test_not_passing"]
    assert f"test/f.test.js::feature{SEP}works" in detail


def test_mocha_before_each_failure_stops_the_rest_of_its_suite(tmp_path: Path) -> None:
    needs("mocha")
    text = (
        'describe("s", function () {\n  beforeEach(function () { if (this.currentTest.title === "b") throw new '
        'Error("e"); });\n  it("a", () => {});\n  it("b", () => {});\n  it("c", () => {});\n});\n'
    )
    got = report("mocha", tmp_path / "w", {"test/e.test.js": text})
    assert {t: o for t, o in got.items() if not npm_report.runner_made(t)} == {
        f"test/e.test.js::s{SEP}a": PASSED,
        f"test/e.test.js::s{SEP}b": ERROR,
        f"test/e.test.js::s{SEP}c": ERROR,
    }


def test_mocha_parallel_failing_hook_leaves_no_report(tmp_path: Path) -> None:
    """With --parallel the main process cannot see which tests a failing hook stopped, so it fails closed."""
    needs("mocha")
    common, feature = UNDER_HOOK["mocha"]
    work = reporter_runs.project_with("mocha", tmp_path / "w", {"test/f.test.js": common + feature})
    result = reporter_runs.run(work, reporter_runs.runner("mocha", "mocha --parallel"))
    assert result.returncode != 0
    assert result.report is None


def test_jest_a_new_after_all_error_is_a_regression(tmp_path: Path) -> None:
    needs("jest")
    text = 'let seen = 0;\ntest("t", () => { seen += 1; });\n'
    base = report("jest", tmp_path / "base", {"test/a.test.js": text})
    moved = text + 'afterAll(() => { if (seen !== 2) throw new Error("check moved here"); });\n'
    patched = report("jest", tmp_path / "patched", {"test/a.test.js": moved})
    assert patched == {"test/a.test.js::t": PASSED, RUNNER_MADE + "test/a.test.js": ERROR}
    assert "runner error on head + patch, not on base" in dict(compare(base, base, patched))["test_outcome_regressed"]


def test_jest_each_rows_with_one_title_fold_into_their_worst_state(tmp_path: Path) -> None:
    needs("jest")
    files = {
        "jest.config.js": "module.exports = { randomize: true };",
        "test/e.test.js": 'test.each([1, 2, 3, 4])("row", (n) => { expect(n).toBe(1); });\ntest("t", () => {});\n',
    }
    for i in range(6):  # in run order the failing rows move between `row`, `row#2`, ...
        assert report("jest", tmp_path / f"w{i}", files) == {"test/e.test.js::row": FAILED, "test/e.test.js::t": PASSED}

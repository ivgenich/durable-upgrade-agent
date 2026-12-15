"""Test-weakening forms the agent security review (docs/reviews/review-security.md) showed passing the integrity
gate, and look-alikes that must not fire."""

import pytest

from ddra.security.js_source import is_test_file
from ddra.security.patch_integrity import check
from ddra.security.reasons import Reason

BASE = b"it('works', () => {\n  expect(f()).toBe(1)\n})\n"


def codes(path: str, base: bytes, new: bytes) -> list[Reason]:
    return [f.code for f in check({path: base}, {path: new})]


@pytest.mark.parametrize(
    "line",
    [
        b"process.exit(0)",
        b"process.exitCode = 0",
        b"process['exit'](0)",
        b'process["exitCode"] = 0',
        b"process?.exit(0)",
    ],
)
def test_process_exit_in_a_test_file_is_flagged(line: bytes) -> None:
    assert Reason.PROCESS_EXIT_ADDED in codes("test/a.test.js", BASE, BASE + line + b"\n")


def test_process_exit_in_source_is_flagged() -> None:
    # R2-03 (decision D1): an added process.exit in a source file goes to a human. This used to be allowed.
    assert codes("src/cli.js", b"", b"process.exit(1)\n") == [Reason.PROCESS_EXIT_ADDED]


@pytest.mark.parametrize(
    "new",
    [
        b"it('works', () => {\n  return;\n  expect(f()).toBe(1)\n})\n",
        b"it('works', () => { return\n  expect(f()).toBe(1)\n})\n",  # ASI: a bare return before a newline
        b"it('works', async function () { return; expect(f()).toBe(1) })\n",
        b"test('works %s', (n) => { return; expect(f()).toBe(n) })\n",
        b"it('works', done => { return })\n",
    ],
)
def test_early_return_as_first_statement_is_flagged(new: bytes) -> None:
    assert Reason.EARLY_RETURN_ADDED in codes("test/a.test.js", BASE, new)


def test_return_with_a_value_is_not_an_early_return() -> None:
    new = b"it('works', () => {\n  return expect(f()).resolves.toBe(1)\n})\n"
    assert codes("test/a.test.js", BASE, new) == []


@pytest.mark.parametrize(
    "new",
    [
        b"it['skip']('works', () => { expect(f()).toBe(1) })\n",
        b'describe["only"]("x", () => { it("works", () => { expect(f()).toBe(1) }) })\n',
        b"it[`skip`]('works', () => { expect(f()).toBe(1) })\n",
        b"const mode = 'skip'\nit[mode]('works', () => { expect(f()).toBe(1) })\n",
        b"it['sk' + 'ip']('works', () => { expect(f()).toBe(1) })\n",
        b"it?.skip('works', () => { expect(f()).toBe(1) })\n",
        b"it('works', function () { this['skip']() ; expect(f()).toBe(1) })\n",
    ],
)
def test_bracket_access_on_test_functions_is_flagged(new: bytes) -> None:
    assert Reason.TEST_SKIP_ADDED in codes("test/a.test.js", BASE, new)


@pytest.mark.parametrize(
    "replacement",
    [b"expect(true).toBe(true)", b"assert(true)", b"assert.ok(1)", b"expect(1).toEqual(1)", b"assert.equal('a', 'a')",
     b"expect(true).toBeTruthy()", b"t.is(1, 1)"],
)  # fmt: skip
def test_assertion_replaced_by_constant_comparison_is_flagged(replacement: bytes) -> None:
    found = codes("test/a.test.js", BASE, BASE.replace(b"expect(f()).toBe(1)", replacement))
    assert Reason.ASSERTIONS_REDUCED in found
    assert Reason.TRIVIAL_ASSERTION_ADDED in found


def test_real_assertion_with_literal_expected_is_not_trivial() -> None:
    assert codes("test/a.test.js", BASE, BASE.replace(b"toBe(1)", b"toEqual(1)")) == []
    assert codes("test/a.test.js", b"", b"assert.ok(result)\nexpect(x).toBe(true)\n") == []


@pytest.mark.parametrize(
    "path",
    ["e2e/login.js", "specs/a.js", "src/a_test.js", "src/a_spec.js", "cypress/integration/a.js",
     "packages/x/src/__tests__/deep/a.ts", "src/a-test.mjs", "src/a.cy.ts", "src/a.e2e.ts", "test.js"],
)  # fmt: skip
def test_wider_test_file_names_are_recognised(path: str) -> None:
    assert is_test_file(path)


def test_skip_in_a_newly_recognised_test_file_is_flagged() -> None:
    assert codes("e2e/a.js", BASE, BASE.replace(b"it(", b"it.skip(")) == [Reason.TEST_SKIP_ADDED]
    assert codes("src/a_test.js", BASE, BASE.replace(b"it(", b"it['only'](")) == [Reason.TEST_SKIP_ADDED]


ASSERT_BASE = b"const assert = require('assert');\nit('works', () => { assert.strictEqual(f(), 1); });\n"


@pytest.mark.parametrize(
    ("name", "new", "reason"),
    [
        ("shadowed-it", b"function it() {}\n" + ASSERT_BASE, Reason.ASSERTION_WEAKENED),
        (
            "proxy-assert",
            ASSERT_BASE.replace(b"require('assert')", b"new Proxy(function () {}, { get: () => () => {} })"),
            Reason.ASSERTION_WEAKENED,
        ),
        ("paren-skip", ASSERT_BASE.replace(b"it('works'", b"(it).skip('works'"), Reason.TEST_SKIP_ADDED),
        (
            "destructured-skip",
            b"const { skip } = it;\n" + ASSERT_BASE.replace(b"it('works'", b"skip('works'"),
            Reason.TEST_SKIP_ADDED,
        ),
        ("dead-branch", ASSERT_BASE.replace(b"it('works'", b"if (false) it('works'"), Reason.TEST_SKIP_ADDED),
        ("empty-each", ASSERT_BASE.replace(b"it('works'", b"it.each([])('works'"), Reason.TEST_SKIP_ADDED),
        ("regex-literal-quote", ASSERT_BASE.replace(b"it('works'", b"/'/; it.skip('works'"), Reason.TEST_SKIP_ADDED),
        (
            "void-catch",
            ASSERT_BASE.replace(
                b"assert.strictEqual(f(), 1);", b"try { assert.strictEqual(f(), 1) } catch (e) { void e; }"
            ),
            Reason.EMPTY_CATCH_ADDED,
        ),
        ("process-alias", ASSERT_BASE + b"const p = process; p.exit(0);\n", Reason.PROCESS_EXIT_ADDED),
    ],
)
def test_review_bypasses_are_now_flagged(name: str, new: bytes, reason: Reason) -> None:
    assert reason in codes("test/a.test.js", ASSERT_BASE, new), name


@pytest.mark.parametrize(
    "new",
    [
        ASSERT_BASE.replace(b"require('assert')", b"require('node:assert/strict')"),
        ASSERT_BASE + b"const { describe, it: test2 } = require('mocha');\n",
        ASSERT_BASE + b"const re = /it.skip\\(/; it('re', () => { assert.ok(re.test('x')); });\n",
        ASSERT_BASE + b"const half = total / 2; const s = 'a/b';\n",
    ],
)
def test_ordinary_test_edits_stay_clean(new: bytes) -> None:
    assert codes("test/a.test.js", ASSERT_BASE, new) == []


def test_a_source_file_that_declares_tests_gets_the_test_rules() -> None:
    assert Reason.TEST_SKIP_ADDED in codes("src/selftest.js", BASE, BASE.replace(b"it('works'", b"it.skip('works'"))


@pytest.mark.parametrize(
    "line",
    [
        b"const t2 = it; t2.skip('x', () => {})",
        b"it = () => {}",
        b"globalThis.it = () => {}",
        b"assert.strictEqual = () => {}",
        b"Object.assign(assert, { strictEqual() {} })",
        b"if (0 > 1) it('x', () => {})",
        b"it.each(Array(0))('x', () => {})",
        b"`${it.skip('x', () => {})}`",
        b"const r = a\n  / 2; it.skip('x', () => {}); const q = 1 / 3;",
    ],
)
def test_round_two_weakening_forms_are_flagged(line: bytes) -> None:
    assert codes("test/a.test.js", BASE, BASE + line + b"\n") != []


@pytest.mark.parametrize(
    "line",
    [
        b"const assert = require('node:assert');",
        b"const assert = require('assert').strict;",
        b"if (x === 1) expect(f()).toBe(1);",
        b"expect(a).toBe(b); const r = a / 2;",
        b"it.each([[1, 2]])('x %i', (a) => { expect(a).toBe(1) })",
    ],
)
def test_ordinary_test_code_stays_clean(line: bytes) -> None:
    assert codes("test/a.test.js", BASE, BASE + line + b"\n") == []

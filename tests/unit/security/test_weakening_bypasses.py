"""Test-weakening forms the security review showed passing the integrity gate, and look-alikes that must not fire."""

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


def test_process_exit_in_source_is_not_a_test_finding() -> None:
    assert codes("src/cli.js", b"", b"process.exit(1)\n") == []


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

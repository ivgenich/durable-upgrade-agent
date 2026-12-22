"""An existing assertion whose tested side and literal expected value both changed (security/expected_rewritten.py)."""

import time

import pytest

from ddra.security import expected_values
from ddra.security.patch_integrity import check as js_check
from ddra.security.py_integrity import check as py_check
from ddra.security.reasons import Finding, Reason
from tests.unit.security.test_expected_values import REACT_BASE

# react-element-to-jsx-string 305 as run C of the clean rerun wrote it: accepted, with no finding, and wrong.
RUN_C = REACT_BASE.replace(
    b"""    expect(formatFunction(() => 1, { showFunctions: true })).toEqual(
      'function () {return 1;}'
    );""",
    b"""    expect(
      formatFunction(() => 1, { showFunctions: true }).replace(/\\s+/g, ' ')
    ).toEqual('function () { return 1; }');""",
)


def _js(base: bytes, new: bytes, path: str = "src/a.spec.js") -> list[Finding]:
    return [f for f in js_check({path: base}, {path: new}) if f.code == Reason.EXPECTED_VALUE_CHANGED]


def _py(base: bytes, new: bytes) -> list[Finding]:
    path = "tests/test_a.py"
    return [f for f in py_check({path: base}, {path: new}) if f.code == Reason.EXPECTED_VALUE_CHANGED]


def test_the_run_c_patch_is_flagged_on_its_line() -> None:
    found = _js(REACT_BASE, RUN_C)
    assert [f.lines for f in found] == [(3,)]
    assert "was rewritten" in found[0].detail


BASE = b"""import { f, g, h } from './f'
test('one', () => {
  expect(h()).toBe(7)
})
test('two', () => {
  expect(f()).toBe('a b')
  expect(g()).toBe(2)
})
"""
OLD = b"expect(f()).toBe('a b')"


@pytest.mark.parametrize(
    "new",
    [
        b"expect(f().replaceAll('\\n', ' ')).toBe('a  b')",
        b"expect(f().split('\\n').join('')).toBe('ab')",
        b"expect(f().slice(0, 1)).toBe('a')",
        b"expect(normalize(f())).toBe('ab')",
        b"const got = f().replace(/ /g, '')\n  expect(got).toBe('ab')",
        b"expect(f().length).toBe(4)",
        b"expect(f().includes('a')).toBe(true)",
        b"expect(f() === 'a').toBe(true)",
        b"expect(f().trimEnd()).toContain('a')",
        b"expect(f().trimEnd()).toContain('a b')",  # the same literal under a looser matcher
        b"expect(f().trimEnd()).not.toBe('a b')",
        b"assert.equal(f().slice(1), 'b')",
        b"expect(f()).toBe(f())\n  expect(f().slice(1)).toBe('b')",  # a computed decoy on the old tested side
    ],
)
def test_a_changed_tested_side_with_a_changed_literal_is_flagged(new: bytes) -> None:
    assert _js(BASE, BASE.replace(OLD, new))


def test_a_moved_and_changed_assertion_is_flagged_where_it_is_now() -> None:
    new = BASE.replace(b"  " + OLD + b"\n", b"").replace(b"toBe(7)\n", b"toBe(7)\n  expect(f().trimEnd()).toBe('ab')\n")
    assert [f.lines for f in _js(BASE, new)] == [(4,)]


def test_only_the_assertion_in_the_lost_ones_place_is_named() -> None:
    new = BASE.replace(OLD, b"expect(f().slice(1)).toBe('b')") + b"test('new', () => {\n  expect(f(1)).toBe('c')\n})\n"
    assert [f.lines for f in _js(BASE, new)] == [(6,)]


def test_an_assertion_folded_into_a_table_with_another_value_is_flagged() -> None:
    table = b"test.each([[1, '%s']])('t', (a, expected) => {\n  expect(f(a)).toBe(expected)\n})\n"
    without = BASE.replace(b"  " + OLD + b"\n", b"")
    assert _js(BASE, without + table.replace(b"%s", b"ab"))
    assert not _js(BASE, without + table.replace(b"%s", b"a b"))


@pytest.mark.parametrize(
    "new",
    [
        b"expect(f.run()).toBe('a b')",  # a renamed call keeps the value
        b"expect(f().data.text).toEqual('a b')",
        b"expect(f()).toBe('a b')\n  expect(f().length).toBe(3)",  # an added assertion
        b"expect(f().text).toBe(expectedText())",  # a computed expected side
    ],
)
def test_an_api_migration_that_keeps_the_value_is_not_flagged(new: bytes) -> None:
    assert not _js(BASE, BASE.replace(OLD, new) + b"test('n', () => {})\n")


def test_the_same_literal_under_a_length_matcher_is_not_flagged() -> None:
    base = BASE.replace(OLD, b"expect(f().length).toBe(3)")
    assert not _js(base, base.replace(b"expect(f().length).toBe(3)", b"expect(f()).toHaveLength(3)"))


def test_a_computed_base_value_is_not_compared() -> None:
    """The broad form of the rule flags this: promptfoo 8808, the maintainer's own test change."""
    base = BASE.replace(OLD, b"expect(f).toHaveBeenCalledWith(expect.objectContaining({ a: 1 }))")
    new = BASE.replace(OLD, b"expect(f.mock.calls[0]).toHaveLength(3)")
    assert not _js(base, new)


@pytest.mark.parametrize(
    "new",
    [
        b"expect(f().replace('c', 'a b')).toBe('a b')",  # only the tested side changed
        b"const want = 'ab'\n  expect(f().trimEnd()).toBe(want)",  # the expected value in a variable
        b"check(f().trimEnd(), 'ab')",  # an assertion inside a helper
    ],
    ids=["same_expected", "variable", "helper"],
)
def test_known_misses(new: bytes) -> None:
    """Written down in expected_values.py and docs/THREAT_MODEL.md. Change them there if one is closed."""
    assert not _js(BASE, BASE.replace(OLD, new))


PY = b"""def test_a():
    assert name() == "a b"
    assert size() == 3
"""


@pytest.mark.parametrize(
    "new",
    [
        b'assert name().replace(" ", "") == "ab"',
        b'assert " ".join(name().split()) == "a"',
        b'got = name()[:1]\n    assert got == "a"',
        b'assert name().strip() in ("a", "b")',
        b'assert name().endswith("b") is True',
    ],
)
def test_python_has_the_same_rule(new: bytes) -> None:
    found = _py(PY, PY.replace(b'assert name() == "a b"', new))
    assert found
    assert "was rewritten" in found[0].detail


def test_python_migrations_that_keep_the_value_are_not_flagged() -> None:
    assert not _py(PY, PY.replace(b"name()", b"person.name()"))
    assert not _py(PY, PY + b'\n\ndef test_b():\n    assert name(1) == "c"\n')


@pytest.mark.parametrize("matcher", ["toBe", "toContain"])
def test_the_pairing_is_linear(matcher: str) -> None:
    base = "".join(f"expect(f{i}()).toBe('x')\n" for i in range(20_000)).encode()
    new = "".join(f"expect(g{i}()).{matcher}('x')\n" for i in range(20_000)).encode()
    started = time.perf_counter()
    assert bool(expected_values.changed_expected("a.test.js", base, new)) is (matcher == "toContain")
    assert time.perf_counter() - started < 4.0

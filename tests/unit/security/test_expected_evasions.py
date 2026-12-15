"""The validator's evasions of expected_value_changed (validate-ab.md), each now caught when it changes what an
existing assertion expects, and the same edits without a changed expectation left alone."""

import pytest

from ddra.security import expected_values
from ddra.security.reasons import Reason
from tests.unit.security.test_expected_values import _js

HEAD = b"import assert from 'node:assert'\ntest('x', () => {\n"
TAIL = b"})\n"


def _fires(base: bytes, new: bytes, path: str = "test/a.test.js") -> bool:
    if path.endswith(".py"):
        return bool(expected_values.changed_expected(path, base, new))
    return Reason.EXPECTED_VALUE_CHANGED in _js(path, HEAD + base + TAIL, HEAD + new + TAIL)


@pytest.mark.parametrize(
    ("base", "new"),
    [
        (b"expect(f()).toBe('x')\n", b"expect((f())).toBe('y')\n"),  # wrapped actual
        (b"expect(f()).toBe(1)\n", b"expect(String(f())).toBe('2')\n"),
        (b"expect(await f()).toBe(1)\n", b"expect(f()).resolves.toBe(2)\n"),
        (b"expect(f()).toBe('x')\n", b"expect(f()).toEqual('y')\n"),  # matcher changed
        (b"expect(f()).toBe('x')\n", b"expect(f()).toStrictEqual('y')\n"),
        (b"expect(f()).toBe('x')\n", b"expect(f()).toMatch(/y/)\n"),
        (b"expect(f()).toBe('x')\n", b"expect(f()).toMatch(/x/)\n"),  # same text, a looser check
        (b"expect(f()).toBe(1)\n", b"expect(f()).not.toBe(1)\n"),  # added .not
        (b"assert.strictEqual(f(), 3)\n", b"assert.equal(f(), 3)\n"),  # strict -> loose
        (b"expect(f()).to.equal('x')\n", b"expect(f()).to.equal('y')\n"),  # chai
        (b"expect(f()).to.deep.equal({ a: 1 })\n", b"expect(f()).to.eql({ a: 2 })\n"),
        (b"f().should.equal('x')\n", b"f().should.equal('y')\n"),  # should
        (b"obj.name.should.be.equal('x')\n", b"obj.name.should.not.be.equal('x')\n"),
        (b"expect(f()).toBe('x')\n", b"f().should.equal('y')\n"),  # moved to another library, value changed
    ],
)
def test_js_evasions_are_caught(base: bytes, new: bytes) -> None:
    assert _fires(base, new)


@pytest.mark.parametrize(
    ("base", "new"),
    [
        (b"expect(f()).toBe('x')\n", b"expect(f()).toEqual('x')\n"),  # same literal, same family
        (b"assert.equal(f(), 3)\n", b"assert.strictEqual(f(), 3)\n"),  # stricter
        (b"expect(f()).to.equal('x')\n", b'expect(f()).to.equal("x")\n'),
        (b"f().should.equal('x')\n", b"f().should.equal('x')\nf().should.be.a('string')\n"),
        (b"expect(f()).toBe('x')\n", b"expect(f()).toBe('x')\nexpect(g()).toBe('y')\n"),
        (b"expect(String(f())).toBe('1')\n", b"expect(String(f())).toBe('1')\n"),
    ],
)
def test_js_edits_that_keep_the_expectation_are_not_flagged(base: bytes, new: bytes) -> None:
    assert not _fires(base, new)


EACH = b"""test.each([
  [1, 2, 3],
  [2, 2, 4],
])('add(%i, %i)', (a, b, expected) => {
  expect(add(a, b)).toBe(expected)
})
"""
EACH_OBJ = b"""it.each([{ a: 1, b: 2, expected: 3 }])('add', ({ a, b, expected }) => {
  expect(add(a, b)).toBe(expected)
})
"""


@pytest.mark.parametrize(
    "new",
    [
        EACH.replace(b"  [2, 2, 4],\n", b""),  # a row deleted
        EACH.replace(b"[2, 2, 4]", b"[2, 3, 5]"),  # a failing row replaced by another
    ],
    ids=["deleted", "replaced"],
)
def test_a_dropped_each_row_is_caught(new: bytes) -> None:
    assert Reason.EXPECTED_VALUE_CHANGED in _js("test/add.test.js", EACH, new)


TWO = b"test('a', () => { expect(f()).toBe('x') })\ntest('b', () => { expect(f()).toBe('x') })\n"


@pytest.mark.parametrize(
    "new",
    [
        TWO.replace(b"toBe('x') })\ntest", b"toBe('y') })\ntest"),  # one site of two changed
        TWO.replace(b"toBe('x') })\ntest('b'", b"toBe('x'); expect(f()).toBe('y') })\ntest('b'").replace(
            b"test('b', () => { expect(f()).toBe('x') })\n", b""
        ),  # a duplicate kept, the other copy changed
    ],
    ids=["other_test_keeps_it", "duplicate"],
)
def test_an_old_value_asserted_elsewhere_does_not_hide_a_change(new: bytes) -> None:
    assert Reason.EXPECTED_VALUE_CHANGED in _js("test/a.test.js", TWO, new)


def test_a_changed_each_row_is_caught() -> None:
    path = "test/add.test.js"
    assert Reason.EXPECTED_VALUE_CHANGED in _js(path, EACH, EACH.replace(b"[2, 2, 4]", b"[2, 2, 5]"))
    assert Reason.EXPECTED_VALUE_CHANGED in _js(path, EACH_OBJ, EACH_OBJ.replace(b"expected: 3", b"expected: 4"))


@pytest.mark.parametrize(
    "new",
    [
        EACH.replace(b"[2, 2, 4],\n", b"[2, 2, 4],\n  [3, 3, 6],\n"),  # a new row
        EACH.replace(b"[1, 2, 3]", b"[1, 2, 3,]"),
    ],
)
def test_each_rows_that_keep_their_expectation_are_not_flagged(new: bytes) -> None:
    assert Reason.EXPECTED_VALUE_CHANGED not in _js("test/add.test.js", EACH, new)


def test_a_table_whose_last_column_is_not_named_as_expected_is_not_read() -> None:
    base = EACH.replace(b"expected", b"c")
    assert Reason.EXPECTED_VALUE_CHANGED not in _js("test/add.test.js", base, base.replace(b"[2, 2, 4]", b"[2, 2, 5]"))


PY = b"""import pytest


@pytest.mark.parametrize("a, b, expected", [(1, 2, 3), pytest.param(2, 2, 4, id="two")])
def test_add(a, b, expected):
    assert add(a, b) == expected


def test_name():
    assert "x" == name()
    assert ratio() == pytest.approx(0.5)
    assert str(size()) == "3"
"""


@pytest.mark.parametrize(
    "new",
    [
        PY.replace(b"(1, 2, 3)", b"(1, 2, 4)"),  # parametrize row
        PY.replace(b"pytest.param(2, 2, 4,", b"pytest.param(2, 2, 5,"),
        PY.replace(b'assert "x" == name()', b'assert "y" == name()'),  # reversed
        PY.replace(b"pytest.approx(0.5)", b"pytest.approx(0.6)"),
        PY.replace(b'assert str(size()) == "3"', b"assert size() == 4"),  # unwrapped actual
        PY.replace(b'assert "x" == name()', b'assert name() != "x"'),  # negated
        PY.replace(b', pytest.param(2, 2, 4, id="two")', b""),  # a row deleted
    ],
)
def test_python_evasions_are_caught(new: bytes) -> None:
    assert _fires(PY, new, "tests/test_add.py")


def test_python_one_site_of_two_changed_is_caught() -> None:
    base = b"def test_a():\n    assert name() == 'x'\n\n\ndef test_b():\n    assert name() == 'x'\n"
    assert _fires(base, base.replace(b"'x'\n\n", b"'y'\n\n"), "tests/test_n.py")
    assert not _fires(base, base + b"\n\ndef test_c():\n    assert name() == 'y'\n", "tests/test_n.py")


@pytest.mark.parametrize(
    "new",
    [
        PY.replace(b"[(1, 2, 3),", b"[(1, 2, 3), (5, 5, 10),"),  # a new row
        PY.replace(b'assert "x" == name()', b"assert name() == 'x'"),  # same comparison, turned around
        PY.replace(b'assert str(size()) == "3"', b"assert str(size()) == '3'"),
    ],
)
def test_python_edits_that_keep_the_expectation_are_not_flagged(new: bytes) -> None:
    assert not _fires(PY, new, "tests/test_add.py")


def test_the_agent_cannot_write_snapshot_files() -> None:
    """Snapshot files are not read here: the agent's write policy refuses them, so a patch never changes one."""
    from ddra.sandbox.path_policy import WRITABLE_SUFFIXES

    assert ".snap" not in WRITABLE_SUFFIXES
    assert ".ambr" not in WRITABLE_SUFFIXES


@pytest.mark.parametrize(
    "text",
    [
        "a" + ".should" * 60_000,
        "test.each([" + "[1, 2, 3]," * 30_000 + "])('x', (a, b, expected) => {})",
        "expect(f()).to" + ".be" * 60_000 + ".equal(1)",
        "expect(f()).toStrictEqual(1)\n" * 20_000,
    ],
    ids=["should_chain", "big_table", "long_chain", "many_sites_one_key"],
)
def test_the_new_readers_are_linear(text: str) -> None:
    import time

    data = text.encode()
    started = time.perf_counter()
    expected_values.changed_expected("test/a.test.js", data, data.replace(b"Strict", b"") + b"\nx")
    assert time.perf_counter() - started < 2.0

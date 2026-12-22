"""The JS reader of the expected-value gate stays fast on long literals. A test file is untrusted input, and the
gates run on the service's threads, so one slow file stops every run. The limit is wide on purpose: the old code took
15 s or more on half of this input, the new code well under a second."""

import time

import pytest

from ddra.security.expected_js import assertions

LIMIT_S = 10.0
SIZE = 80_000


@pytest.mark.parametrize(
    "src",
    [
        f"expect(f()).toBe({'1' * SIZE})",
        f"expect(f()).toBe({'a' * SIZE})",
        f"expect(f()).toBe({'$' * SIZE})",
        f"expect(f()).toEqual({{{'a:1,' * (SIZE // 4)}}})",
        f"expect(f()).toEqual({{x: {'a:' * (SIZE // 2)}1}})",
        f"describe{' ' * SIZE}x",
        f"describe{' ' * SIZE}.{' ' * SIZE}each",
    ],
    ids=["digits", "letters", "dollars", "object", "colons", "each_blanks", "each_blanks_twice"],
)
def test_a_long_literal_is_read_in_linear_time(src: str) -> None:
    started = time.perf_counter()
    assertions(src)
    assert time.perf_counter() - started < LIMIT_S


@pytest.mark.parametrize(
    ("expected", "literal"),
    [
        ("{ a: 1, true: 2, $b: null, 'c': undefined }", True),
        ("[true, false, NaN, -Infinity]", True),
        ("{ a: b }", False),
        ("nullable", False),
        ("x$true", False),
        ("ok ? { a: 1 } : 'x'", False),
    ],
)
def test_keys_and_constants_are_still_told_from_names(expected: str, literal: bool) -> None:
    found = assertions(f"expect(f()).toEqual({expected})")
    assert found
    assert found[0][3] is literal


def test_a_key_is_quoted_only_inside_an_object() -> None:
    found = assertions("expect(f()).toEqual([{ a: [1, { b: 2 }], c: 3 }, 4,])")
    assert found
    assert found[0][1][2] == '[{"a":[1,{"b":2}],"c":3},4]'

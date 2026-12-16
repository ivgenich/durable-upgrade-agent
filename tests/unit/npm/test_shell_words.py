"""shell_words: the words sh would see, or None for anything outside the small subset we accept."""

import pytest

from ddra.ecosystems.npm import shell_words
from ddra.ecosystems.npm.shell_words import Word


def texts(script: str) -> tuple[str, ...] | None:
    words = shell_words.split(script)
    return None if words is None else tuple(w.text for w in words)


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("jest", ("jest",)),
        ("  jest\t--ci  ", ("jest", "--ci")),
        ('mocha "src/**/*.spec.js"', ("mocha", "src/**/*.spec.js")),
        ("mocha 'a b' \"c d\"", ("mocha", "a b", "c d")),
        ("jest a'b'\"c\"", ("jest", "abc")),
        ('jest ""', ("jest", "")),
        ("FOO='$(x)' jest", ("FOO=$(x)", "jest")),  # literal inside single quotes
        ("node --require=@babel/register --test", ("node", "--require=@babel/register", "--test")),
        ("", ()),
    ],
)
def test_accepted(script: str, expected: tuple[str, ...]) -> None:
    assert texts(script) == expected


def test_raw_keeps_quotes() -> None:
    assert shell_words.split('A="x y" jest') == (Word("A=x y", 'A="x y"'), Word("jest", "jest"))


@pytest.mark.parametrize(
    "script",
    [
        "jest && echo",
        "jest; echo",
        "jest | tee x",
        "jest & echo",
        "jest > out",
        "jest < in",
        "jest 2>&1",
        "(jest)",
        "{ jest; }",
        "jest $(echo --ci)",
        "jest `echo --ci`",
        "jest $CI",
        "jest ${CI}",
        'jest "$CI"',
        'jest "`id`"',
        'jest "a\\"b"',
        "jest \\; echo",
        "jest src/*.test.js",
        "jest src/?.js",
        "jest src/[ab].js",
        "jest src/{a,b}.js",
        "jest ~/x",
        "jest # comment",
        "jest !x",
        'jest "!x"',
        "jest\necho",
        "jest\recho",
        "jest\x00",
        "jest\u2028echo",
        "jest\u202e",
        "jest\u00a0--ci",
        "jest 'unclosed",
        'jest "unclosed',
        "jest %CI%",
        "jest " + "a" * shell_words.MAX_SCRIPT_LEN,
    ],
)
def test_refused(script: str) -> None:
    assert shell_words.split(script) is None

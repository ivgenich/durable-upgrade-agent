"""ecosystems.npm.config_strings: the linear reader finds what the plain regular expressions find, and stays fast.

A string it missed could be a setup file the agent may then write, so the plain expressions are kept here as the
reference and every text is read both ways."""

import random
import re
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from ddra.ecosystems.npm import config_lookup, config_readings, config_refs
from ddra.ecosystems.npm.config_strings import OptionDropper, strings

BENCHMARKS = Path(__file__).parents[3] / "benchmarks"
CONFIG_SUFFIXES = {".js", ".cjs", ".mjs", ".ts", ".cts", ".mts", ".jsx", ".tsx", ".json", ".yml", ".yaml"}
# The readers this module replaced, unchanged. Quadratic: only for short texts.
PLAIN_STRING = re.compile(
    r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`([^`$\\]*)`|^\s*-\s*([^\s#'"][^\s#]*))""", re.M
)
PLAIN_OPTION = re.compile(
    r"""["']?\b(?:""" + "|".join(config_refs.DIR_OPTIONS) + r""")\b["']?\s*:\s*"""
    r"""(?:\[[^\]]*\]|"[^"\n]*"|'[^'\n]*'|`[^`]*`|(?:\n[ \t]*-[^\n]*)+|[^\n,}]*)"""
)
drop = OptionDropper(config_refs.DIR_OPTIONS)


def plain_strings(text: str) -> list[str]:
    return [next(g for g in m.groups() if g is not None) for m in PLAIN_STRING.finditer(text)]


def assert_same(text: str) -> None:
    dropped = PLAIN_OPTION.sub(" ", text)
    assert drop(text) == dropped, repr(text)
    assert strings(text) == plain_strings(text), repr(text)
    assert strings(dropped) == plain_strings(dropped), repr(text)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        (r'"a\"b" "c\\" "d"', [r"a\"b", r"c\\", "d"]),
        (r'"open \" \" ' + "\n'./x.js'", ["./x.js"]),
        ("\"open './x.js'", ["./x.js"]),  # a quote with no end does not hide another kind of quote on its line
        (r'"open \" ' + "'./x.js' \\\" './y.js'", ["./x.js", "./y.js"]),
        (r"'open \' " + '"./x.js"', ["./x.js"]),
        ('"a\\\nb" "c"', [" "]),  # a backslash does not carry a string over a newline
        ("'a\r\n'./x.js'\r\n", ["./x.js"]),
        ("'a\u2028b' 'c\x85d'", ["a\u2028b", "c\x85d"]),  # only \n ends a line
        ("\"it's\" 'say \"x\"'", ["it's", 'say "x"']),
        ("`./a.js` `./${b}.js` `./c\n.js`", ["./a.js", " "]),  # as before: `${` ends the read, not the pairing
        ("``''\"\"", ["", "", ""]),
        ("require:\n\n  -\n\n  test/a.js\n \n\t\n  - ./b.js # c\n", ["test/a.js", "./b.js"]),
        ("- 'a.js'\n-\n- \"b.js\"\n- #c\n--d", ["a.js", "-", "b.js", "-d"]),
        ("a - b\n- a\"b\"c", ['a"b"c']),
        ("\r\n\r\n- a.js\r\n- b.js", ["a.js", "b.js"]),
        ("\u2028\xa0- a.js", ["a.js"]),
        ("", []),
        ("\\", []),
        ('"', []),
        ("\n\n -", []),
    ],
)  # fmt: skip
def test_edge_cases(text: str, found: list[str]) -> None:
    assert strings(text) == found
    assert_same(text)


def test_option_edge_cases() -> None:
    for text in ("roots: ['a'], x: 'b'", "roots: ['a', x: 'b'\n'c'", "roots: ['a']\nroots: [\nroots: [ 'b', 'c'",
                 "'dir': `a\nb` 'c'", "ignore:\n  - a.js\n  - b.js\n", "dir : \"a\", 'b'", "dir:[", "]dir:[", "dir:[]",
                 "roots: [\ndir: ']'", "xdir: 'a'"):  # fmt: skip
        assert_same(text)


def test_the_committed_benchmark_files_read_the_same() -> None:
    files = [p for p in BENCHMARKS.rglob("*") if p.suffix in CONFIG_SUFFIXES and p.is_file()]
    assert files
    for path in files:
        text = path.read_bytes().decode("utf-8", "replace")
        if len(text) < 100_000:  # the plain reader is slow
            assert_same(text)


def test_random_texts_read_the_same() -> None:
    rnd = random.Random(20261222)  # noqa: S311 - test data
    atoms = ['"', "'", "`", "\\", "\n", "\r\n", "- ", "-", " ", "\t", "#", "$", "a", "./x.js", "\u2028", "\x85", "[",
             "]", ":", "{", "}", ",", "dir: ", "roots:", '"include":', "require: ", "\n\n", "\n  - ", '\\"',
             "\\'"]  # fmt: skip
    for _ in range(20_000):
        assert_same("".join(rnd.choices(atoms, k=rnd.randint(1, 30))))


MB = config_lookup.MAX_BYTES


@pytest.mark.parametrize(
    ("read", "text"),
    [
        (strings, '"' + '\\"' * (MB // 2)),
        (strings, "'" + "\\'" * (MB // 2)),
        (strings, "\"\\\"'\\'" * (MB // 6)),
        (strings, "\n" * MB),
        (strings, "-" + "\n" * MB + "'"),
        (strings, "\r\n" * (MB // 2)),
        (strings, "`$" * (MB // 2)),
        (drop, "dir:[\n" * (MB // 6)),
        (drop, "dir:`\n" * (MB // 6)),
        (drop, "dir" + " " * MB),
        (config_readings.segments, "`${" * (MB // 3)),
        (config_readings.segments, "'\"" * (MB // 2)),
        (config_readings.joined, "'a', " * (MB // 5)),
        (config_readings.joined, "(" + " " * MB),
        (config_readings.joined, "join(x,'a')" * (MB // 11)),
        (config_readings.joined, '("' * (MB // 2)),
        (config_readings.without_aliases, "alias:{" * (MB // 7)),
        (config_refs.imports, "from" + " " * MB),
        (config_refs.imports, "require ( \n" * (MB // 11)),
        (config_refs.imports, "from\"x'" * (MB // 7)),
    ],
    ids=["double", "single", "mixed", "blank", "dash", "crlf", "template", "array", "option template", "option blank",
         "segments template", "segments quotes", "arguments", "argument blank", "path calls", "open calls", "aliases",
         "import blank", "require blank", "import quote"],
)  # fmt: skip
def test_a_file_at_the_size_cap_is_read_in_linear_time(read: Callable[[str], object], text: str) -> None:
    """Under 1 s each on a laptop. The limit is generous: a quadratic reader needs far longer than 20 s here."""
    start = time.process_time()
    read(text)
    assert time.process_time() - start < 20

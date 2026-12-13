"""Just enough JavaScript/TypeScript lexing for the integrity regexes.

The integrity rules count patterns in code. Comments and string contents would make those counts lie in both
directions: `// it.skip(...)` is not a skipped test, and commenting out an `assert` must count as removing it.
So the rules run on code with comments removed and string contents blanked. This is a lexer, not a parser.
"""

import re
from pathlib import PurePosixPath

JS_SUFFIXES = frozenset({".js", ".cjs", ".mjs", ".jsx", ".ts", ".cts", ".mts", ".tsx"})
TEST_DIRS = frozenset(
    {"test", "tests", "__tests__", "__test__", "spec", "specs", "e2e", "cypress", "__mocks__", "playwright"}
)
# a.test.js, a.spec.ts, a_test.js, a-spec.js, a.e2e.ts, a.cy.js, and a bare test.js / spec.js
_TEST_NAME = re.compile(r"(?:^|[._-])(?:tests?|specs?|e2e|cy)\.[^/]+$", re.IGNORECASE)
# ECMAScript line terminators: each one ends a `//` comment. `// x\u2028return;` runs `return;` in Node.
LINE_TERMINATORS = "\n\r\u2028\u2029"
_LINE_END = re.compile(f"[{LINE_TERMINATORS}]")


def is_js(path: str) -> bool:
    return PurePosixPath(path).suffix.casefold() in JS_SUFFIXES


def is_test_file(path: str) -> bool:
    """A JS/TS file in a test directory (at any depth), or named like a test (*.test.*, *_spec.*, *.cy.*, ...)."""
    if not is_js(path):
        return False
    parts = [p.casefold() for p in PurePosixPath(path).parts]
    return any(p in TEST_DIRS for p in parts[:-1]) or bool(parts and _TEST_NAME.search(parts[-1]))


def decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def code_only(src: str) -> str:
    """Drop comments and blank string/template contents, keeping the quotes and line breaks."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        two = src[i : i + 2]
        if two == "//":
            m = _LINE_END.search(src, i)
            i = n if m is None else m.start()  # the terminator itself is kept as code
        elif two == "/*":
            end = src.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out.append(" " + "\n" * src.count("\n", i, end))
            i = end
        elif c in "'\"`":
            end = _string_end(src, i, c)
            out.append(c + c + "\n" * src.count("\n", i, end))
            i = end
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _string_end(src: str, start: int, quote: str) -> int:
    """Index just past the closing quote. A line terminator (\\n, \\r, U+2028, U+2029) ends an unterminated '...'
    or "..." (limits the damage a regex literal containing a quote can do). ES2019 allows a raw U+2028/U+2029
    inside a string; ending it there may misread the rest of that line, which is one reason diff_limits sends any
    patch that adds U+2028/U+2029 to a human (`hidden_chars_added`)."""
    i = start + 1
    while i < len(src):
        ch = src[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return i + 1
        if ch in LINE_TERMINATORS and quote != "`":
            return i
        i += 1
    return len(src)

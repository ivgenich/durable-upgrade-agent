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


def is_test_name(path: str) -> bool:
    """Named like a test, whatever its folder."""
    return is_js(path) and _TEST_NAME.search(PurePosixPath(path).name) is not None


# A dotted test name: a.test.js, a.spec.ts, a.e2e.js, a.cy.js. Not a bare test.js, not speed-test.js.
_TEST_SUFFIX = re.compile(r"\.(?:tests?|specs?|e2e|cy)\.[^/]+$", re.IGNORECASE)


def has_test_path(path: str) -> bool:
    """Stricter than is_test_file: in a test directory or named *.test.* / *.spec.* (not test.js, a-test.js).

    The egress exemption needs this, because `lib/test.js` and `src/speed-test.js` are often production code."""
    if not is_js(path):
        return False
    parts = [p.casefold() for p in PurePosixPath(path).parts]
    return any(p in TEST_DIRS for p in parts[:-1]) or bool(parts and _TEST_SUFFIX.search(parts[-1]))


# A call of a test-runner function, not a method of the same name (`re.test(s)` is not a test). After a chain's dot
# at most two blanks are allowed, and a name preceded by a dot and up to two blanks cannot start a match, so every
# chain member is a non-start: `it . it . it ...` is scanned once (linear), not once from each `it`.
_TEST_CALL = re.compile(
    r"(?<![.\w$])(?<!\.[ \t])(?<!\.[ \t]{2})(?:describe|context|suite|it|test|specify)(?:\s*\.[ \t]{0,2}\w+)*\s*\("
)


def has_test_calls(code: str) -> bool:
    """Whether code (comments and strings removed) calls describe/it/test/...: the file declares tests."""
    return _TEST_CALL.search(code) is not None


def decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def code_only(src: str) -> str:
    """Drop comments and blank string contents, keeping the quotes and line breaks. A template keeps its `${...}`
    expressions as code (`${fetch(u)}` is a call); only its literal text is blanked."""
    out: list[str] = []
    _lex(src, 0, out, depth=0)
    return "".join(out)


MAX_TEMPLATE_DEPTH = 16  # `${`${`...`}`}` nested deeper than this is blanked whole, as before (no recursion bomb)
MAX_REGEX_CHARS = 1_000  # a longer `/.../` is read as division: scanning every `/` to the line end is quadratic


def _lex(src: str, i: int, out: list[str], depth: int) -> int:
    """Lex from `i`, appending code to `out`. At depth > 0 (inside `${`), stop after the `}` that closes it."""
    n, braces = len(src), 0
    division_until = 0  # after a failed regex scan, a `/` up to where it stopped is division: no rescans (linear)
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
        elif c == "`" and depth < MAX_TEMPLATE_DEPTH:
            i = _template(src, i, out, depth)
        elif c in "'\"`":
            end = _string_end(src, i, c)
            out.append(c + c + "\n" * src.count("\n", i, end))
            i = end
        elif c == "/" and i >= division_until and _regex_may_start(out):
            regex_end, stopped = _regex_end(src, i)
            if regex_end is None:
                division_until = stopped
                out.append(c)
                i += 1
            else:
                out.append("/r/")  # a regex literal: its quotes and slashes must not start a string or a comment
                i = regex_end
        else:
            if depth and c == "}" and braces == 0:
                return i + 1
            braces += (c == "{") - (c == "}")
            out.append(c)
            i += 1
    return n


def _template(src: str, start: int, out: list[str], depth: int) -> int:
    """A template literal: literal text blanked, each `${...}` lexed as code. The literal text's line breaks follow
    the closing backtick, so a template without expressions reads `` like an empty string. Index past it."""
    out.append("`")
    i, n, breaks = start + 1, len(src), 0
    while i < n:
        ch = src[i]
        if ch == "\\":
            breaks += src.count("\n", i, i + 2)
            i += 2
        elif ch == "`":
            break
        elif ch == "$" and src.startswith("{", i + 1):
            out.append("${")
            i = _lex(src, i + 2, out, depth + 1)
            out.append("}")
        else:
            breaks += ch == "\n"
            i += 1
    out.append("`" + "\n" * breaks)
    return min(i + 1, n)


_REGEX_BEFORE = frozenset("(,=:[!&|?{};+-*%<>~^")
_REGEX_KEYWORDS = ("return", "typeof", "case", "do", "else", "in", "of", "void", "yield", "await", "delete", "throw")
_BLANKS = " \t\n\r\u2028\u2029"
_LOOKBACK = 12


def _regex_may_start(out: list[str]) -> bool:
    """Whether a `/` here starts a regex literal rather than dividing: decided from the previous code token. A line
    break does not decide it (`a\n  / 2` divides; JavaScript inserts no semicolon before `/`)."""
    before = _tail(out)
    if not before:
        return True
    if before[-1] in _REGEX_BEFORE:
        return True
    word = re.search(r"[A-Za-z_$][\w$]*$", before)
    return bool(word and word.group() in _REGEX_KEYWORDS)


def _tail(out: list[str]) -> str:
    """The last few characters of code before the current position, trailing blanks and line breaks dropped."""
    k = len(out) - 1
    while k >= 0 and not out[k].strip(_BLANKS):
        k -= 1  # skip blank pieces; each piece is skipped at most once per `/`, and blanks are not re-read later
    return "".join(out[max(0, k - _LOOKBACK + 1) : k + 1]).rstrip(_BLANKS)[-_LOOKBACK:] if k >= 0 else ""


def _regex_end(src: str, start: int) -> tuple[int | None, int]:
    """(index just past a regex literal starting at `start` and its flags, or None if the line ends first or it runs
    past MAX_REGEX_CHARS; index where the scan stopped)."""
    i, in_class, limit = start + 1, False, min(len(src), start + MAX_REGEX_CHARS)
    while i < limit:
        ch = src[i]
        if ch in LINE_TERMINATORS:
            return None, i
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        elif ch == "/" and not in_class:
            i += 1
            while i < len(src) and (src[i].isalnum() or src[i] in "_$"):
                i += 1
            return i, i
        i += 1
    return None, i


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

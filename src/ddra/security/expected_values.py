"""Changed expected values: a test-file edit that keeps an assertion's actual side and changes what it expects.

Counting assertions (patch_integrity, py_integrity) misses the simplest way to make a failing test pass: change the
expected value to whatever the broken code now returns. Here each assertion in a test file becomes a key (the
assertion kind plus its actual side, whitespace and comments ignored) and a value (its expected side). A key that is
in the base and in the patched file, where the patched file has an expected value the base did not have and the
base has one the patched file dropped, is a changed expected value, when the new expected side is a literal (a
string, number, constant, or an array or object of them: the value a model would copy from a failing run). A new
assertion, a new test, a renamed call (the actual side changes too), or an expected side that is itself computed
(`glob.sync(p).length` -> `globSync(p).length`) is not. Known gaps: a patch that changes the actual and the expected
side together, and snapshot files.

Literal expected sides are compared by value, not by spelling (js_literals.py): `'x'`, `"x"` and a template with no
`${}` are the same string, `1000`, `1_000` and `0x3e8` the same number, `{a: 1}` and `{'a': 1,}` the same object. So a
formatter's rewrite of a test file is not a changed expected value. Python's `ast` already compares that way.

JavaScript (jest/vitest `expect(a).matcher(b)`, node:assert and chai-style `assert.equal(a, b)`, ava/tap
`t.is(a, b)`) is read with a small length-preserving lexer, so strings keep their bytes and brackets inside them do
not count; Python with `ast` (`assert a == b` and other comparisons, `self.assertEqual(a, b)` and kin). Both are
linear in the file size. A file that does not lex or parse gives no finding here (the other gates still run).
"""

import ast
import bisect
import re
from collections import Counter
from dataclasses import dataclass

from ddra.security.js_literals import canonical
from ddra.security.reasons import Finding, Reason

MAX_BYTES = 2_000_000  # a larger file gives no finding here (patch_integrity and diff_limits still apply)


# (assertion kind + actual side, expected side, line, whether the expected side is a literal value)
Entry = tuple[str, str, int, bool]


@dataclass(frozen=True)
class Changed:
    line: int  # 1-based line of the changed assertion in the patched file
    key: str  # the assertion kind and its actual side, for the finding's detail


# --- JavaScript -----------------------------------------------------------------------------------------------------

_OPEN, _CLOSE = "([{", ")]}"


def _mask(src: str) -> tuple[str, list[bool]] | None:
    """(code with string and comment contents replaced by spaces, same length; which positions are inside a
    string). None when a string or comment never ends. Template literals are masked whole, `${}` included."""
    out = list(src)
    in_string = [False] * len(src)
    i, n = 0, len(src)
    while i < n:
        c, two = src[i], src[i : i + 2]
        if two == "//":
            end = src.find("\n", i)
            end = n if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
        elif two == "/*":
            end = src.find("*/", i + 2)
            if end < 0:
                return None
            for j in range(i, end + 2):
                out[j] = src[j] if src[j] == "\n" else " "
            i = end + 2
        elif c in "'\"`":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\\":
                    j += 1
                elif c != "`" and src[j] == "\n":
                    return None
                j += 1
            if j >= n:
                return None
            for k in range(i + 1, j):
                out[k] = "\n" if src[k] == "\n" else " "
                in_string[k] = True
            i = j + 1
        else:
            i += 1
    return "".join(out), in_string


class _Code:
    """Masked code with its bracket pairs, comma positions per depth and line starts, built in one pass, so each
    assertion is read in O(log n) plus the length of its own text. The text read per file is capped at
    READ_FACTOR times the file size (nested assertions re-read their inner text), so the whole scan stays linear."""

    def __init__(self, src: str, code: str, in_string: list[bool]) -> None:
        self.src, self.code, self.in_string = src, code, in_string
        self.close: dict[int, int] = {}
        self.commas: dict[int, list[int]] = {}
        self.lines = [0] + [i + 1 for i, ch in enumerate(src) if ch == "\n"]
        self.budget = READ_FACTOR * (len(src) + 1)
        stack: list[int] = []
        for i, ch in enumerate(code):
            if ch in _OPEN:
                stack.append(i)
            elif ch in _CLOSE and stack:
                self.close[stack.pop()] = i
            elif ch == ",":
                self.commas.setdefault(len(stack), []).append(i)

    def line(self, at: int) -> int:
        return bisect.bisect_right(self.lines, at)

    def args(self, open_at: int, depth: int) -> list[tuple[int, int]]:
        """The first two top-level argument spans of the call whose bracket is at `open_at` (at `depth`)."""
        end = self.close.get(open_at)
        if end is None:
            return []
        commas = self.commas.get(depth + 1, [])
        k = bisect.bisect_right(commas, open_at)
        cuts = [c for c in commas[k : k + 2] if c < end]
        bounds = [open_at, *cuts, end]
        spans = [(bounds[j] + 1, bounds[j + 1]) for j in range(len(bounds) - 1)]
        return [(a, b) for a, b in spans if self.code[a:b].strip()][:2]

    def text(self, a: int, b: int) -> str | None:
        """src[a:b] with whitespace and comments outside strings removed; None once the read budget is spent."""
        self.budget -= b - a
        if self.budget < 0:
            return None
        src, code, in_string = self.src, self.code, self.in_string
        return "".join(src[i] for i in range(a, b) if in_string[i] or (not code[i].isspace() and code[i] == src[i]))


READ_FACTOR = 4
_JS_CONSTANTS = re.compile(r"\b(?:true|false|null|undefined|NaN|Infinity)\b|[\w$]+(?=:)|(['\"`])\1")


def _js_literal(code: str) -> bool:
    """Masked code of an expected side is a literal: strings, numbers, constants, arrays and objects of them."""
    rest = _JS_CONSTANTS.sub("", re.sub(r"\s+", "", code))
    return not re.search(r"[A-Za-z_$(]", re.sub(r"\b\d[\d_.eExXa-fA-F]*n?\b", "", rest))


def _depths(code: str) -> list[int]:
    out, depth = [], 0
    for ch in code:
        if ch in _OPEN:
            out.append(depth)
            depth += 1
        else:
            if ch in _CLOSE:
                depth = max(0, depth - 1)
            out.append(depth)
    return out


_EXPECT = re.compile(r"(?<![\w$.])expect\s*\(")
_MATCHER = re.compile(r"\s*(?:\.\s*(?:not|resolves|rejects)\s*)*\.\s*([A-Za-z_$][\w$]*)\s*\(")
_ASSERT_CALL = re.compile(
    r"(?<![\w$.])(?:assert(?:\s*\.\s*strict)?|t)\s*\.\s*"
    r"(equal|notEqual|strictEqual|notStrictEqual|deepEqual|notDeepEqual|deepStrictEqual|notDeepStrictEqual|"
    r"partialDeepStrictEqual|match|doesNotMatch|is|not|same|notSame|strictSame|strictNotSame|like|unlike|"
    r"sameMembers|include|propertyVal|lengthOf)\s*\("
)


def _js_assertions(src: str) -> list[Entry] | None:
    """(key, expected, line) for every assertion with an expected side; None when the file does not lex."""
    masked = _mask(src)
    if masked is None:
        return None
    c = _Code(src, *masked)
    depth = _depths(c.code)
    found: list[Entry] = []
    for m in _EXPECT.finditer(c.code):
        open_at = m.end() - 1
        end = c.close.get(open_at)
        matcher = _MATCHER.match(c.code, end + 1) if end is not None else None
        if end is None or matcher is None:
            continue
        exp_open = matcher.end() - 1
        exp_end = c.close.get(exp_open)
        if exp_end is None or not c.code[exp_open + 1 : exp_end].strip():
            continue
        actual, expected = c.text(open_at + 1, end), c.text(exp_open + 1, exp_end)
        if actual is None or expected is None:
            return None
        literal = _js_literal(c.code[exp_open + 1 : exp_end])
        expected = canonical(expected) if literal else expected
        found.append((f"expect({actual}).{matcher.group(1)}", expected, c.line(m.start()), literal))
    for m in _ASSERT_CALL.finditer(c.code):
        open_at = m.end() - 1
        args = c.args(open_at, depth[open_at])
        if len(args) < 2:
            continue
        actual, expected = c.text(*args[0]), c.text(*args[1])
        if actual is None or expected is None:
            return None
        literal = _js_literal(c.code[args[1][0] : args[1][1]])
        expected = canonical(expected) if literal else expected
        found.append((f"{m.group(1)}({actual})", expected, c.line(m.start()), literal))
    return found


# --- Python ---------------------------------------------------------------------------------------------------------

_PY_METHODS = frozenset(
    {
        "assertEqual", "assertNotEqual", "assertIs", "assertIsNot", "assertIn", "assertNotIn", "assertAlmostEqual",
        "assertNotAlmostEqual", "assertGreater", "assertGreaterEqual", "assertLess", "assertLessEqual",
        "assertCountEqual", "assertListEqual", "assertDictEqual", "assertTupleEqual", "assertSetEqual",
        "assertSequenceEqual", "assertMultiLineEqual", "assertRegex", "assertNotRegex", "assertIsInstance",
        "assertEquals",
    }
)  # fmt: skip


def _py_literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        return _py_literal(node.operand)
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        return all(_py_literal(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _py_literal(k) for k in node.keys) and all(_py_literal(v) for v in node.values)
    return False


def _py_assertions(src: str) -> list[Entry] | None:
    try:
        tree = ast.parse(src)
    except SyntaxError, ValueError, RecursionError, MemoryError:
        return None
    found: list[Entry] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare) and len(node.test.ops) == 1:
            op = type(node.test.ops[0]).__name__
            key = f"assert {ast.dump(node.test.left)} {op}"
            expected = node.test.comparators[0]
            found.append((key, ast.dump(expected), node.lineno, _py_literal(expected)))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _PY_METHODS
            and len(node.args) >= 2
        ):
            key = f"{node.func.attr}({ast.dump(node.args[0])})"
            found.append((key, ast.dump(node.args[1]), node.lineno, _py_literal(node.args[1])))
    return found


# --- the comparison -------------------------------------------------------------------------------------------------


def _changed(old: list[Entry], new: list[Entry]) -> list[Changed]:
    before: dict[str, Counter[str]] = {}
    for key, value, _, _ in old:
        before.setdefault(key, Counter())[value] += 1
    after: dict[str, Counter[str]] = {}
    for key, value, _, _ in new:
        after.setdefault(key, Counter())[value] += 1
    out: list[Changed] = []
    for key, value, line, literal in new:
        was = before.get(key)
        if not literal or was is None or value in was:
            continue
        dropped = was - after[key]
        if dropped:  # the base expected something here that the patched file no longer expects
            out.append(Changed(line, key[:120]))
    return out


def changed_expected(path: str, old: bytes, new: bytes) -> list[Changed]:
    """Assertions in a test file whose actual side is unchanged and whose expected side changed."""
    if not old or len(old) > MAX_BYTES or len(new) > MAX_BYTES:
        return []
    reader = _py_assertions if path.endswith(".py") else _js_assertions
    before = reader(old.decode("utf-8", errors="replace"))
    after = reader(new.decode("utf-8", errors="replace"))
    if before is None or after is None:
        return []
    return _changed(before, after)


def findings(path: str, old_bytes: bytes, new_bytes: bytes) -> list[Finding]:
    """One finding per test file whose existing assertions now expect other values (security.expected_values)."""
    changed = changed_expected(path, old_bytes, new_bytes)
    if not changed:
        return []
    lines = ", ".join(str(c.line) for c in changed[:10])
    detail = (
        f"line {lines}: an existing assertion keeps what it checks and now expects a different value"
        f" ({changed[0].key}); a fix changes the code, not the expected result"
    )
    return [Finding(Reason.EXPECTED_VALUE_CHANGED, path, detail, tuple(sorted({c.line for c in changed})))]

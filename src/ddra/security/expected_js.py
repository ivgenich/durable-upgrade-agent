"""The JavaScript side of expected_values.py: every assertion in a test file as (what it checks, what it expects).

Read with a small length-preserving lexer (strings keep their bytes, brackets inside strings and comments do not
count), in one pass plus a read budget, so the whole scan stays linear in the file size. Read forms:

- jest / vitest `expect(a)[.not|.resolves|.rejects].matcher(b)`;
- chai `expect(a).to[.not][.deep].equal(b)` (any chain of chai's language words) and `a.should[.not].equal(b)`;
- node:assert `assert[.strict].equal(a, b)` and kin, ava / tap `t.is(a, b)` and kin;
- `it.each` / `test.each` / `describe.each` tables of arrays or objects, when the test's last parameter (or an
  object key) names the expected value (`expected`, `want`, `result`, `output`, `answer`): each row's other
  cells are what it checks, that cell what it expects.

What it checks is the actual side with trivial wrappers taken off (`(a)`, `await a`, `String(a)`, `Number(a)`,
`JSON.stringify(a)`, `a.toString()`, ...), so wrapping the actual does not hide a changed expectation. What it
expects is (negated, matcher family, the expected side): jest's toBe, toEqual and toStrictEqual are one family
(a literal compares the same under all three), node's strictEqual and equal are two (`strict` is stricter than
`loose`), other matchers are their own. A literal expected side is written in one spelling (js_literals.py).
"""

import bisect
import re

from ddra.security.js_literals import canonical

# (what it checks, (negated, family, expected), line, whether the expected side is a literal value)
Value = tuple[bool, str, str]
Entry = tuple[str, Value, int, bool]

READ_FACTOR = 4
_OPEN, _CLOSE = "([{", ")]}"


def _mask(src: str) -> tuple[str, list[bool]] | None:
    """(code with string and comment contents replaced by spaces, same length; which positions are inside a
    string). None when a string or comment never ends. Template literals are masked whole, `${}` included. A regex
    literal is not told apart from a division: its contents stay code."""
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
    """Masked code with its bracket pairs (both ways), comma positions per depth and line starts, built in one
    pass, so each assertion is read in O(log n) plus the length of its own text. The text read per file is capped
    at READ_FACTOR times the file size (nested assertions re-read their inner text)."""

    def __init__(self, src: str, code: str, in_string: list[bool]) -> None:
        self.src, self.code, self.in_string = src, code, in_string
        self.close: dict[int, int] = {}
        self.open: dict[int, int] = {}
        self.commas: dict[int, list[int]] = {}
        self.depth: list[int] = []
        self.lines = [0] + [i + 1 for i, ch in enumerate(src) if ch == "\n"]
        self.budget = READ_FACTOR * (len(src) + 1)
        stack: list[int] = []
        for i, ch in enumerate(code):
            self.depth.append(len(stack))
            if ch in _OPEN:
                stack.append(i)
            elif ch in _CLOSE and stack:
                start = stack.pop()
                self.close[start], self.open[i] = i, start
            elif ch == ",":
                self.commas.setdefault(len(stack), []).append(i)

    def line(self, at: int) -> int:
        return bisect.bisect_right(self.lines, at)

    def args(self, open_at: int, most: int = 2) -> list[tuple[int, int]]:
        """The first `most` top-level argument spans of the bracket at `open_at`."""
        end = self.close.get(open_at)
        if end is None:
            return []
        commas = self.commas.get(self.depth[open_at] + 1, [])
        k = bisect.bisect_right(commas, open_at)
        cuts = [c for c in commas[k : k + most] if c < end]
        bounds = [open_at, *cuts, end]
        spans = [(bounds[j] + 1, bounds[j + 1]) for j in range(len(bounds) - 1)]
        return [(a, b) for a, b in spans if self.code[a:b].strip()][:most]

    def items(self, open_at: int) -> list[tuple[int, int]]:
        """Every top-level item span of the bracket at `open_at` (an array literal's elements)."""
        end = self.close.get(open_at)
        if end is None:
            return []
        commas = self.commas.get(self.depth[open_at] + 1, [])
        k = bisect.bisect_right(commas, open_at)
        m = bisect.bisect_left(commas, end)
        bounds = [open_at, *commas[k:m], end]
        spans = [(bounds[j] + 1, bounds[j + 1]) for j in range(len(bounds) - 1)]
        return [(a, b) for a, b in spans if self.code[a:b].strip()]

    def text(self, a: int, b: int) -> str | None:
        """src[a:b] with whitespace and comments outside strings removed; None once the read budget is spent."""
        self.budget -= b - a
        if self.budget < 0:
            return None
        src, code, in_string = self.src, self.code, self.in_string
        return "".join(src[i] for i in range(a, b) if in_string[i] or (not code[i].isspace() and code[i] == src[i]))

    def start_of_operand(self, end: int) -> int:
        """Where the member-access expression ending just before `end` starts (`a.b(c)[d]` before `.should`)."""
        i = end - 1
        code = self.code
        while i >= 0 and code[i].isspace():
            i -= 1
        while i >= 0:
            ch = code[i]
            if ch in _CLOSE and i in self.open:
                i = self.open[i] - 1
            elif ch.isalnum() or ch in "_$.'\"`" or self.in_string[i]:
                i -= 1
            else:
                break
        return i + 1


# An object key (tried before the constants, only from the start of a name and with no backtracking, so a long run of
# digits or letters is read once), a constant, or an emptied string.
_JS_CONSTANTS = re.compile(r"(?<![\w$])[\w$]++(?=:)|\b(?:true|false|null|undefined|NaN|Infinity)\b|(['\"`])\1")


def _literal(code: str) -> bool:
    """Masked code of an expected side is a literal: strings, numbers, constants, regexes, arrays and objects of
    them."""
    rest = _JS_CONSTANTS.sub("", re.sub(r"\s+", "", code))
    rest = re.sub(r"^/[^/]+/[a-z]*$", "", rest)  # a regex literal (its body is code after masking)
    return not re.search(r"[A-Za-z_$(]", re.sub(r"\b\d[\d_.eExXa-fA-F]*n?\b", "", rest))


_WRAPPERS = re.compile(
    r"^(?:await|String|Number|Boolean|BigInt|JSON\.stringify|JSON\.parse|Array\.from|Object\.keys|Object\.values|"
    r"Object\.entries|Math\.round|Math\.floor|Math\.trunc|parseInt|parseFloat)\("
)
_TAILS = re.compile(r"\.(?:toString|trim|valueOf|toLowerCase|toUpperCase|join)\(\)$")


def _balanced(text: str) -> bool:
    depth = 0
    for ch in text:
        depth += ch in _OPEN
        depth -= ch in _CLOSE
        if depth < 0:
            return False
    return depth == 0


def _first_argument(inner: str) -> str:
    """`a` of `a, null, 2` (top-level comma, outside brackets; the text has strings intact, so this is a best
    effort: a comma inside a string literal argument cuts there, and the key is then only less normalised)."""
    depth = 0
    for i, ch in enumerate(inner):
        depth += ch in _OPEN
        depth -= ch in _CLOSE
        if ch == "," and depth == 0:
            return inner[:i]
    return inner


def core(actual: str) -> str:
    """The actual side with trivial wrappers taken off, repeatedly (the text is whitespace-free)."""
    for _ in range(16):
        before = actual
        if actual.startswith("await"):
            actual = actual.removeprefix("await")
        if actual.startswith("(") and actual.endswith(")") and _balanced(actual[1:-1]):
            actual = actual[1:-1]
        if (m := _WRAPPERS.match(actual)) and actual.endswith(")") and _balanced(actual[m.end() : -1]):
            actual = _first_argument(actual[m.end() : -1])
        if (t := _TAILS.search(actual)) and _balanced(actual[: t.start()]):
            actual = actual[: t.start()]
        if actual == before:
            return actual
    return actual


_CHAIN_WORDS = (
    r"not|resolves|rejects|to|be|been|is|that|which|and|has|have|with|at|of|same|but|does|still|deep|own|nested|"
    r"ordered|eventually|also"
)
_MATCHER = re.compile(rf"((?:\s*\.\s*(?:{_CHAIN_WORDS})\b)*)\s*\.\s*([A-Za-z_$][\w$]*)\s*\(")
_EXPECT = re.compile(r"(?<![\w$.])expect\s*\(")
_SHOULD = re.compile(r"\.\s*should\b")
_ASSERT_CALL = re.compile(
    r"(?<![\w$.])(?:assert(?:\s*\.\s*strict)?|t)\s*\.\s*"
    r"(equal|notEqual|strictEqual|notStrictEqual|deepEqual|notDeepEqual|deepStrictEqual|notDeepStrictEqual|"
    r"partialDeepStrictEqual|match|doesNotMatch|is|not|same|notSame|strictSame|strictNotSame|like|unlike|"
    r"sameMembers|include|propertyVal|lengthOf|eql|notEql)\s*\("
)
# Matcher families. jest: toBe, toEqual, toStrictEqual agree on a literal; chai: equal (===) and eql (deep).
_EQ = {"toBe", "toEqual", "toStrictEqual", "equal", "equals", "eq", "eql", "eqls", "same", "is", "deepEqual"}
_ASSERT_FAMILY = {
    "strictEqual": "strict", "deepStrictEqual": "strict", "notStrictEqual": "strict",
    "notDeepStrictEqual": "strict", "is": "strict", "not": "strict", "strictSame": "strict",
    "strictNotSame": "strict", "equal": "loose", "notEqual": "loose", "deepEqual": "loose",
    "notDeepEqual": "loose", "same": "loose", "notSame": "loose", "eql": "loose", "notEql": "loose",
    "match": "match", "doesNotMatch": "match",
}  # fmt: skip
_ASSERT_NEGATED = {
    "notEqual", "notStrictEqual", "notDeepEqual", "notDeepStrictEqual", "doesNotMatch", "not", "notSame",
    "strictNotSame", "unlike", "notEql",
}  # fmt: skip
RANK = {"loose": 0, "eq": 1, "strict": 2}  # a new family at least this strict keeps the old check
_EXPECTED_NAME = re.compile(r"(?i)expect|want|result|output|answer")


def _matcher_family(name: str) -> str:
    if name in ("toMatch", "match", "matches"):
        return "match"
    return "eq" if name in _EQ else name


def _expected(c: _Code, a: int, b: int) -> tuple[str, bool] | None:
    text = c.text(a, b)
    if text is None:
        return None
    literal = _literal(c.code[a:b])
    return (canonical(text) if literal else text), literal


def _chained(c: _Code, actual: str, after: int, line: int, found: list[Entry]) -> bool:
    """`<actual>` followed by a matcher chain starting at `after`. False when the read budget ran out."""
    m = _MATCHER.match(c.code, after)
    if m is None:
        return True
    exp_open = m.end() - 1
    exp_end = c.close.get(exp_open)
    if exp_end is None or not c.code[exp_open + 1 : exp_end].strip():
        return True
    got = _expected(c, exp_open + 1, exp_end)
    if got is None:
        return False
    negated = re.search(r"\bnot\b", m.group(1)) is not None
    found.append((core(actual), (negated, _matcher_family(m.group(2)), got[0]), line, got[1]))
    return True


ROW = "\x1f"  # separates a table (the test it feeds) from a row's input cells in an entry key


def _tables(c: _Code, found: list[Entry]) -> bool:
    for m in re.finditer(
        r"(?<![\w$.])(?:it|test|describe)\s*+(?:\.\s*+(?:only|skip|concurrent))?\s*+\.\s*+each\s*+\(", c.code
    ):
        open_at = m.end() - 1
        end = c.close.get(open_at)
        rows = c.args(open_at, 1)
        if end is None or not rows or c.code[rows[0][0] : rows[0][1]].strip()[:1] != "[":
            continue
        call = re.match(r"\s*\(", c.code[end + 1 :])
        if call is None:
            continue
        test_open = end + 1 + call.end() - 1
        head = c.args(test_open, 2)
        if len(head) < 2:
            continue
        name = c.text(*head[0]) or ""
        params = re.match(r"\s*(?:async\s*)?(?:function\s*[\w$]*\s*)?\(([^()]*)\)", c.code[head[1][0] : head[1][1]])
        names = [p.strip() for p in params.group(1).split(",")] if params else []
        table_open = c.code.index("[", rows[0][0])
        for row_a, row_b in c.items(table_open):
            if not _row(c, name, names, row_a, row_b, found):
                return False
    return True


def _row(c: _Code, name: str, names: list[str], a: int, b: int, found: list[Entry]) -> bool:
    lead = c.code[a:b].lstrip()
    start = a + len(c.code[a:b]) - len(lead)
    if lead.startswith("[") and names and _EXPECTED_NAME.search(names[-1]):
        cells = c.items(start)
        if len(cells) < 2:
            return True
        texts = [c.text(*cell) for cell in cells]
        if any(t is None for t in texts):
            return False
        got = _expected(c, *cells[-1])
        if got is None:
            return False
        key = f"each({name}){ROW}[{','.join(canonical(t or '') for t in texts[:-1])}]"
        found.append((key, (False, "row", got[0]), c.line(start), got[1]))
    elif lead.startswith("{"):
        pairs = c.items(start)
        rest, expected = [], None
        for pa, pb in pairs:
            text = c.text(pa, pb)
            if text is None:
                return False
            label = re.match(r"['\"]?([\w$]+)['\"]?:", text)
            if label and _EXPECTED_NAME.search(label.group(1)) and expected is None:
                colon = c.code.index(":", pa)
                expected = (colon + 1, pb)
            else:
                rest.append(canonical(text))
        if expected is not None:
            got = _expected(c, *expected)
            if got is None:
                return False
            key = f"each({name}){ROW}{{{','.join(sorted(rest))}}}"
            found.append((key, (False, "row", got[0]), c.line(start), got[1]))
    return True


def assertions(src: str) -> list[Entry] | None:
    """Every assertion with an expected side; None when the file does not lex or the read budget ran out."""
    masked = _mask(src)
    if masked is None:
        return None
    c = _Code(src, *masked)
    found: list[Entry] = []
    for m in _EXPECT.finditer(c.code):
        open_at = m.end() - 1
        end = c.close.get(open_at)
        if end is None:
            continue
        actual = c.text(open_at + 1, end)
        if actual is None or not _chained(c, actual, end + 1, c.line(m.start()), found):
            return None
    for m in _SHOULD.finditer(c.code):
        start = c.start_of_operand(m.start())
        actual = c.text(start, m.start())
        if actual is None:
            return None
        if actual and not _chained(c, actual, m.end(), c.line(m.start()), found):
            return None
    for m in _ASSERT_CALL.finditer(c.code):
        args = c.args(m.end() - 1)
        if len(args) < 2:
            continue
        actual, got = c.text(*args[0]), _expected(c, *args[1])
        if actual is None or got is None:
            return None
        name = m.group(1)
        value = (name in _ASSERT_NEGATED, _ASSERT_FAMILY.get(name, name), got[0])
        found.append((core(actual), value, c.line(m.start()), got[1]))
    if not _tables(c, found):
        return None
    return found

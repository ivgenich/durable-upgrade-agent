"""The Python side of expected_values.py: every assertion in a test file as (what it checks, what it expects), read
with `ast` (linear in the file size).

Read forms: `assert a == b` and other single comparisons (also reversed, `assert "y" == f()`), unittest's
`self.assertEqual(a, b)` and kin, and `@pytest.mark.parametrize` tables whose last argument name names the expected
value (`expected`, `want`, `result`, `output`, `answer`): each row's other cells are what it checks, that cell what
it expects. What it checks is the actual side with trivial wrappers taken off (`str(a)`, `int(a)`, `list(a)`,
`sorted(a)`, ...). What it expects is (negated, family, the expected side as an ast dump: `'x'` and `"x"`, `1000`
and `1_000` are already the same). `pytest.approx(<literal>)` counts as a literal.
"""

import ast

from ddra.security.expected_js import ROW, Entry

_METHODS = {
    "assertEqual": (False, "eq"), "assertEquals": (False, "eq"), "assertListEqual": (False, "eq"),
    "assertDictEqual": (False, "eq"), "assertTupleEqual": (False, "eq"), "assertSetEqual": (False, "eq"),
    "assertSequenceEqual": (False, "eq"), "assertMultiLineEqual": (False, "eq"), "assertCountEqual": (False, "eq"),
    "assertNotEqual": (True, "eq"), "assertIs": (False, "is"), "assertIsNot": (True, "is"),
    "assertIn": (False, "in"), "assertNotIn": (True, "in"), "assertAlmostEqual": (False, "approx"),
    "assertNotAlmostEqual": (True, "approx"), "assertGreater": (False, "gt"), "assertGreaterEqual": (False, "ge"),
    "assertLess": (False, "lt"), "assertLessEqual": (False, "le"), "assertRegex": (False, "match"),
    "assertNotRegex": (True, "match"), "assertIsInstance": (False, "isinstance"),
}  # fmt: skip
_OPS = {
    ast.Eq: (False, "eq"), ast.NotEq: (True, "eq"), ast.Is: (False, "is"), ast.IsNot: (True, "is"),
    ast.In: (False, "in"), ast.NotIn: (True, "in"), ast.Gt: (False, "gt"), ast.GtE: (False, "ge"),
    ast.Lt: (False, "lt"), ast.LtE: (False, "le"),
}  # fmt: skip
_WRAPPERS = frozenset({"str", "int", "float", "bool", "list", "tuple", "set", "sorted", "repr", "dict", "frozenset"})
_EXPECTED_NAMES = ("expect", "want", "result", "output", "answer")


def literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        return literal(node.operand)
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        return all(literal(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and literal(k) for k in node.keys) and all(literal(v) for v in node.values)
    if isinstance(node, ast.Call) and _name(node.func) in ("approx", "pytest.approx") and node.args:
        return literal(node.args[0])
    return False


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name(node.value)}.{node.attr}"
    return ""


def core(node: ast.expr) -> ast.expr:
    """The actual side with trivial wrappers taken off (`str(f())` -> `f()`, `await f()` -> `f()`)."""
    for _ in range(16):
        if isinstance(node, ast.Await):
            node = node.value
        elif isinstance(node, ast.Call) and _name(node.func) in _WRAPPERS and len(node.args) == 1 and not node.keywords:
            node = node.args[0]
        else:
            return node
    return node


def _expected_name(name: str) -> bool:
    return any(word in name.lower() for word in _EXPECTED_NAMES)


def _argnames(node: ast.expr) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [n.strip() for n in node.value.split(",") if n.strip()]
    if isinstance(node, ast.List | ast.Tuple):
        return [e.value.strip() for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return []


def _parametrize(fn: ast.FunctionDef | ast.AsyncFunctionDef, found: list[Entry]) -> None:
    for deco in fn.decorator_list:
        if not (isinstance(deco, ast.Call) and _name(deco.func).endswith("parametrize") and len(deco.args) >= 2):
            continue
        names, rows = _argnames(deco.args[0]), deco.args[1]
        if len(names) < 2 or not _expected_name(names[-1]) or not isinstance(rows, ast.List | ast.Tuple):
            continue
        for row in rows.elts:
            if isinstance(row, ast.Call) and _name(row.func).endswith("param") and row.args:
                row = ast.Tuple(elts=list(row.args), ctx=ast.Load())
            if not isinstance(row, ast.Tuple | ast.List) or len(row.elts) != len(names):
                continue
            key = f"parametrize({fn.name},{','.join(names)}){ROW}[{','.join(ast.dump(e) for e in row.elts[:-1])}]"
            last = row.elts[-1]
            found.append((key, (False, "row", ast.dump(last)), getattr(row, "lineno", fn.lineno), literal(last)))


def assertions(src: str) -> list[Entry] | None:
    try:
        tree = ast.parse(src)
    except SyntaxError, ValueError, RecursionError, MemoryError:
        return None
    found: list[Entry] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare) and len(node.test.ops) == 1:
            left, right = node.test.left, node.test.comparators[0]
            op = type(node.test.ops[0])
            if op in (ast.Eq, ast.NotEq) and literal(left) and not literal(right):
                left, right = right, left  # `assert "y" == f()`
            negated, family = _OPS.get(op, (False, op.__name__))
            found.append(
                (f"assert {ast.dump(core(left))}", (negated, family, ast.dump(right)), node.lineno, literal(right))
            )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _METHODS:
            if len(node.args) < 2:
                continue
            negated, family = _METHODS[node.func.attr]
            first, second = node.args[0], node.args[1]
            if family == "eq" and literal(first) and not literal(second):
                first, second = second, first  # `self.assertEqual("y", f())`
            key = f"assert {ast.dump(core(first))}"
            found.append((key, (negated, family, ast.dump(second)), node.lineno, literal(second)))
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            _parametrize(node, found)
    return found

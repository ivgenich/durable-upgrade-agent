"""Test-integrity facts of a Python file read from its syntax tree (`ast`), so aliases do not hide them.

The regex rules (py_rules) read names as written; `from pytest import mark as m; @m.skip` or
`sk = getattr(pytest.mark, "skip")` walk past them. Here every import, `x = <name>` assignment, `getattr(x, "lit")`,
`vars(x)["lit"]`, `importlib.import_module("lit")` and `__import__("lit")` binds a local name to the qualified
names it may stand for (flow-insensitive, so a name bound twice stands for both), and every use is resolved
through that table. Facts are counted per file, base vs patch; a count that goes up is a finding:

  skip       pytest.skip / xfail / importorskip / mark.skip(if) / mark.xfail, unittest skip* / expectedFailure /
             SkipTest, `.skipTest` / `.add_marker` / `.applymarker` (ANY file: a helper module could re-export
             pytest.skip under another name for a test to import); a non-literal getattr on pytest or unittest
             (tests)
  dynamic    exec / eval / compile / __import__ / globals / vars / setattr / delattr, importlib loaders, runpy
             (tests); exec / eval / compile / __import__ (any file)
  exit       os._exit / kill / killpg / abort, sys.exit, pytest.exit, exit / quit / SystemExit, anything from
             signal, atexit or _thread.interrupt_main (ANY file: a process exit is not part of a dependency fix)
  hook       a def, lambda or assignment bound to a `pytest_*` name, any "pytest_*" string (globals()[...],
             setattr), setUpModule / tearDownModule / load_tests (any file)
  dead       an assertion under a constant-false `if` / `while` (`if 0`, `if 1 < 0`) or a constant-true `if`'s else
  early      a statement after `return` / `raise` / `continue` / `break` in the same block (tests)
  asserts    assert statements and assert*/fail calls (tests: fewer is a finding)
  runner     a store or setattr/delattr on builtins, unittest, pytest, _pytest or pluggy (TestCase.run, assertEqual,
             builtins.AssertionError), any `failureException` store, trace/profile/audit hooks, and a write to an
             environment variable a test runner reads (PYTEST_ADDOPTS) (ANY file)
  foreign    an attribute write on an object the module did not create (security.py_foreign); in a test file, only
             on an object that leads to a test-runner module
  weakened   an assert that is always true (`assert (x, "msg")`, `assert 1`), `contextlib.suppress` or an `except`
             of AssertionError / Exception / BaseException around test code (tests)

Names are also resolved through `sys.modules[...]`, `__builtins__[...]`, `x.__getattr__(...)` and strings joined
from constants (`'py' + 'test'`); a computed key or name on sys.modules / __builtins__ / pytest is itself counted
(dynamic in any file, a skip in tests).

Fail closed: a file over MAX_BYTES, nested deeper than MAX_DEPTH (a linear pre-scan, before the parser recurses)
or that does not parse is a finding of its own; a human reads it.
"""

import ast
import builtins
import operator
from collections import Counter
from collections.abc import Callable
from typing import Any

from ddra.security import py_foreign

MAX_BYTES = 512_000
MAX_DEPTH = 60
_BUILTINS = frozenset(dir(builtins))
_STAR_LIMIT = 8
MAX_BINDINGS = 64  # qualified names one local name may stand for

SKIP = ("pytest.skip", "pytest.xfail", "pytest.importorskip", "pytest.mark.skip", "pytest.mark.skipif",
        "pytest.mark.xfail", "_pytest.skipping", "_pytest.outcomes", "unittest.skip", "unittest.skipIf",
        "unittest.skipUnless", "unittest.expectedFailure", "unittest.SkipTest", "unittest.case.skip",
        "unittest.case.skipIf", "unittest.case.skipUnless", "unittest.case.expectedFailure",
        "unittest.case.SkipTest")  # fmt: skip
SKIP_ATTRS = frozenset({"skipTest", "add_marker", "applymarker"})
SKIP_MODULES = ("pytest", "_pytest", "unittest")
_EXEC = tuple(f"{m}.{f}" for m in ("os", "posix") for f in (
    "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe", "spawnl", "spawnle", "spawnlp",
    "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "posix_spawn", "posix_spawnp", "system", "popen", "fork",
    "forkpty"))  # fmt: skip
EXIT = ("os._exit", "os.kill", "os.killpg", "os.abort", "posix._exit", "posix.kill", "sys.exit", "pytest.exit",
        "builtins.exit", "builtins.quit", "builtins.SystemExit", "signal", "atexit", "_thread.interrupt_main",
        "_pytest.outcomes.exit", *_EXEC, "subprocess", "pty", "multiprocessing")  # fmt: skip
# Attribute names that end or replace the process whatever object they are reached through (a lambda default, a
# loop variable, `sys.modules.get(...)`): rare enough in a dependency fix to count without resolving the object.
EXIT_ATTRS = frozenset({"_exit", "killpg", "forkpty", "posix_spawn", "posix_spawnp"} | {
    f.split(".", 1)[1] for f in _EXEC if f.split(".", 1)[1].startswith(("exec", "spawn"))})  # fmt: skip
# The test runner's own objects: a store to any attribute of these, from ANY file, changes how tests run.
RUNNER = ("builtins", "unittest", "_pytest", "pytest", "pluggy")
RUNNER_CALLS = ("sys.settrace", "sys.setprofile", "threading.settrace", "threading.setprofile", "sys.monitoring",
                "os.putenv", "os.environ.update", "os.environ.setdefault", "sys.addaudithook")  # fmt: skip
RUNNER_ENV = ("PYTEST", "PY_COLORS", "PYTHON", "UNITTEST", "COVERAGE")  # env names a test runner reads
EXIT_MODULES = ("os", "sys", "signal", "atexit", "posix", "_thread")
DYNAMIC_ANY = ("builtins.exec", "builtins.eval", "builtins.compile", "builtins.__import__", "importlib.reload")
DYNAMIC_TESTS = (*DYNAMIC_ANY, "builtins.globals", "builtins.vars", "builtins.setattr", "builtins.delattr",
                 "importlib.import_module", "importlib.reload", "importlib.util", "importlib.machinery",
                 "importlib.__import__", "runpy")  # fmt: skip
DYNAMIC_EXACT = frozenset({"importlib"})  # the module itself, aliased; importlib.metadata stays allowed
UNITTEST_HOOKS = frozenset({"setUpModule", "tearDownModule", "load_tests"})


class Unreadable(ValueError):  # noqa: N818 - reads as a verdict: py_ast.Unreadable
    """The file is too big, too deeply nested or not Python: the caller sends it to a human."""


def _depth_guard(text: str) -> None:
    """Linear: the deepest bracket nesting and indentation, before ast.parse (whose recursion they drive)."""
    depth = deepest = 0
    for ch in text:
        if ch in "([{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in ")]}":
            depth = max(0, depth - 1)
    indent = max((len(line) - len(line.lstrip(" \t")) for line in text.splitlines()), default=0)
    if deepest > MAX_DEPTH or indent > 4 * MAX_DEPTH:
        raise Unreadable(f"nested deeper than {MAX_DEPTH}")


def parse(text: str) -> ast.Module:
    if len(text.encode("utf-8", errors="replace")) > MAX_BYTES:
        raise Unreadable(f"over {MAX_BYTES} bytes")
    _depth_guard(text)
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise Unreadable(f"does not parse: {type(exc).__name__}") from exc


def _matches(names: set[str], table: tuple[str, ...], exact: frozenset[str] = frozenset()) -> bool:
    return any(n in exact or any(n == t or n.startswith(t + ".") for t in table) for n in names)


def text_of(node: ast.AST, depth: int = 0) -> str | None:
    """A string known before run time: a constant, or constants joined with `+` or an f-string of constants."""
    if depth > 20:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = text_of(node.left, depth + 1), text_of(node.right, depth + 1)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.JoinedStr):
        parts = [text_of(v, depth + 1) for v in node.values]
        return None if None in parts else "".join(p for p in parts if p is not None)
    return None


_BINDERS = (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.withitem)


class _Resolver:
    def __init__(self, nodes: list[ast.AST]) -> None:
        self.env: dict[str, set[str]] = {}
        self.star: list[str] = []
        binders = [n for n in nodes if isinstance(n, _BINDERS)]
        for _ in range(3):  # bindings that use bindings: a few rounds reach a fixpoint in practice
            for node in binders:
                self._bind(node)

    def _add(self, name: str, quals: set[str]) -> None:
        if quals:
            bound = self.env.setdefault(name, set())
            bound.update(sorted(quals)[: MAX_BINDINGS - len(bound)])

    def _bind(self, node: ast.AST) -> None:
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    self._add(a.asname, {a.name})
                else:
                    self._add(a.name.split(".")[0], {a.name.split(".")[0]})
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                if a.name == "*":
                    if node.module not in self.star and len(self.star) < _STAR_LIMIT:
                        self.star.append(node.module)
                else:
                    self._add(a.asname or a.name, {f"{node.module}.{a.name}"})
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.NamedExpr) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            quals = self.qualify(node.value)
            for t in targets:
                for el in t.elts if isinstance(t, ast.Tuple | ast.List) else [t]:
                    if isinstance(el, ast.Name):
                        self._add(el.id, quals)
        elif isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name):
            self._add(node.optional_vars.id, self.qualify(node.context_expr))

    def qualify(self, node: ast.AST) -> set[str]:
        if isinstance(node, ast.Name):
            if node.id == "__builtins__":
                return {"builtins"}
            found = set(self.env.get(node.id, set()))
            if not found and node.id in _BUILTINS:
                found.add(f"builtins.{node.id}")
            return found | {f"{m}.{node.id}" for m in self.star}
        if isinstance(node, ast.Attribute):
            return {f"{q}.{node.attr}" for q in self.qualify(node.value)}
        if isinstance(node, ast.Call) and node.args:
            func = self.qualify(node.func)
            first = node.args[0]
            literal = text_of(first)
            if "builtins.getattr" in func and len(node.args) >= 2:
                attr = text_of(node.args[1])
                if attr is not None:
                    return {f"{q}.{attr}" for q in self.qualify(first)}
            dunder = isinstance(node.func, ast.Attribute) and node.func.attr in ("__getattr__", "__getattribute__")
            if dunder and literal is not None and isinstance(node.func, ast.Attribute):
                return {f"{q}.{literal}" for q in self.qualify(node.func.value)}
            if literal and func & {
                "builtins.__import__",
                "importlib.import_module",
                "importlib.__import__",
                "sys.modules.get",
                "sys.modules.setdefault",
                "sys.modules.pop",
            }:
                return {literal}
        if isinstance(node, ast.Subscript) and text_of(node.slice) is not None:
            key = text_of(node.slice)
            inner = node.value
            container = self.qualify(inner)
            if "sys.modules" in container:
                return {str(key)}
            if "builtins" in container:
                return {f"builtins.{key}"}
            vars_call = isinstance(inner, ast.Call) and inner.args and "builtins.vars" in self.qualify(inner.func)
            if isinstance(key, str) and isinstance(inner, ast.Call) and vars_call:
                return {f"{q}.{key}" for q in self.qualify(inner.args[0])}
            if isinstance(key, str) and isinstance(inner, ast.Attribute) and inner.attr == "__dict__":
                return {f"{q}.{key}" for q in self.qualify(inner.value)}
        return set()


def _const(node: ast.AST, depth: int = 0) -> object:
    """The value of a constant expression (`0`, `not 1`, `1 < 0`, `False and x`), else a sentinel."""
    if depth > 20:
        return _UNKNOWN
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp):
        v = _const(node.operand, depth + 1)
        if v is _UNKNOWN:
            return _UNKNOWN
        if isinstance(node.op, ast.Not):
            return not v
        if isinstance(node.op, ast.USub) and isinstance(v, int | float):
            return -v
        return _UNKNOWN
    if isinstance(node, ast.BoolOp):
        values = [_const(v, depth + 1) for v in node.values]
        if isinstance(node.op, ast.And) and any(v is not _UNKNOWN and not v for v in values):
            return False
        if isinstance(node.op, ast.Or) and any(v is not _UNKNOWN and v for v in values):
            return True
        return _UNKNOWN if _UNKNOWN in values else (all(values) if isinstance(node.op, ast.And) else any(values))
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left, right = _const(node.left, depth + 1), _const(node.comparators[0], depth + 1)
        if not (isinstance(left, int | float | str) and isinstance(right, type(left))):
            return _UNKNOWN
        fn = _COMPARE.get(type(node.ops[0]))
        return fn(left, right) if fn else _UNKNOWN
    return _UNKNOWN


_UNKNOWN = object()
_COMPARE: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Lt: operator.lt, ast.Gt: operator.gt, ast.Eq: operator.eq,
    ast.NotEq: operator.ne, ast.LtE: operator.le, ast.GtE: operator.ge,
}  # fmt: skip


def _is_assertion(node: ast.AST) -> bool:
    if isinstance(node, ast.Assert):
        return True
    if isinstance(node, ast.Call):
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        return name.startswith("assert") or name in ("fail", "raises", "warns")
    return False


def _assertions_in(nodes: list[ast.stmt]) -> int:
    return sum(1 for n in nodes for sub in ast.walk(n) if _is_assertion(sub))


def _blocks(node: ast.AST) -> list[list[ast.stmt]]:
    out = []
    for name in ("body", "orelse", "finalbody"):
        block = getattr(node, name, None)
        if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
            out.append(block)
    return out


def facts(text: str, *, is_test: bool) -> Counter[str]:
    """Counts of each fact kind in one file. Raises Unreadable."""
    try:
        return _facts(parse(text), is_test=is_test)
    except RecursionError as exc:  # a very long attribute chain: fail closed
        raise Unreadable("nested too deeply to read") from exc


# Operator and load/store-context nodes: no check below matches on them, and on long expressions they are most of
# the tree, so the walk skips them (test_py_gate_timing).
_INERT = (ast.expr_context, ast.operator, ast.unaryop, ast.boolop, ast.cmpop)


def _facts(tree: ast.Module, *, is_test: bool) -> Counter[str]:
    nodes = [n for n in ast.walk(tree) if not isinstance(n, _INERT)]
    r = _Resolver(nodes)
    counts: Counter[str] = Counter()
    counts["foreign"] = py_foreign.count(tree, is_test=is_test)
    chained = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    for node in nodes:
        if isinstance(node, ast.Name | ast.Attribute | ast.Call | ast.Subscript) and id(node) not in chained:
            if isinstance(node, ast.Call) and not _resolving_call(node):
                pass
            else:
                quals = r.qualify(node)
                if _matches(quals, SKIP):  # any file: a helper module may re-export pytest.skip
                    counts["skip"] += 1
                if _matches(quals, EXIT):
                    counts["exit"] += 1
                exact = DYNAMIC_EXACT if is_test else frozenset()
                if _matches(quals, DYNAMIC_TESTS if is_test else DYNAMIC_ANY, exact):
                    counts["dynamic"] += 1
        if isinstance(node, ast.Attribute) and node.attr in SKIP_ATTRS:
            counts["skip"] += 1
        if isinstance(node, ast.Attribute) and node.attr in EXIT_ATTRS:
            counts["exit"] += 1
        if isinstance(node, ast.Call) and _dynamic_getattr(node, r, is_test):
            counts["skip" if is_test else "exit"] += 1
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:  # the import is itself a use
            imported = {f"{node.module}.{alias.name}" for alias in node.names}
            counts["skip"] += _matches(imported, SKIP)
            counts["exit"] += _matches(imported, EXIT)
        if isinstance(node, ast.Import | ast.ImportFrom):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if any(m.split(".")[0] in ("signal", "atexit", "pty", "subprocess", "multiprocessing") for m in mods):
                counts["exit"] += 1
        _hooks(node, counts)
        if isinstance(node, _LOOKUPS):
            counts["runner"] += _runner(node, r)
            counts["skip" if is_test else "dynamic"] += _computed_lookup(node, r)
        if is_test and isinstance(node, _WEAKENERS):
            counts["weakened"] += _weakened(node, r)
        if is_test:
            for block in _blocks(node):
                counts["dead"] += _dead(node, block)
                for i, stmt in enumerate(block[:-1]):
                    if isinstance(stmt, ast.Return | ast.Raise | ast.Continue | ast.Break):
                        counts["early"] += len(block) - i - 1
                        break
            if isinstance(node, ast.Assert | ast.Call) and _is_assertion(node) and not _always_true(node):
                counts["asserts"] += 1
    return counts


_LOOKUPS = (ast.Attribute, ast.Subscript, ast.Call)
_WEAKENERS = (ast.Call, ast.ExceptHandler, ast.Assert)


def _runner(node: ast.AST, r: _Resolver) -> int:
    """Changes to the test runner from any file: stores to its objects' attributes, setattr/delattr on them,
    trace/profile/audit hooks, and writes to environment variables a runner reads."""
    stored = isinstance(node, ast.Attribute | ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del)
    if (
        stored
        and isinstance(node, ast.Attribute)
        and (node.attr == "failureException" or _matches(r.qualify(node.value), RUNNER))
    ):
        return 1
    if isinstance(node, ast.Call):
        func = r.qualify(node.func)
        if func & {"builtins.setattr", "builtins.delattr"} and node.args:
            target = r.qualify(node.args[0])
            name = text_of(node.args[1]) if len(node.args) > 1 else None
            if _matches(target, RUNNER) or name == "failureException":
                return 1
        if _matches(func, RUNNER_CALLS):
            return 1
    if stored and isinstance(node, ast.Subscript) and "os.environ" in r.qualify(node.value):
        key = text_of(node.slice)
        return 1 if key is None or key.upper().startswith(RUNNER_ENV) else 0
    return 0


def _computed_lookup(node: ast.AST, r: _Resolver) -> int:
    """A name looked up at run time where anything may come out: `sys.modules[k]`, `__builtins__[k]`, or
    `x.__getattr__(k)` on pytest, unittest, os or sys, with `k` not known before run time."""
    if isinstance(node, ast.Subscript) and text_of(node.slice) is None:
        return 1 if r.qualify(node.value) & {"sys.modules", "builtins"} else 0
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args):
        return 0
    if node.func.attr not in ("__getattr__", "__getattribute__") or text_of(node.args[0]) is not None:
        return 0
    roots = {q.split(".")[0] for q in r.qualify(node.func.value)}
    return 1 if roots & set(SKIP_MODULES + EXIT_MODULES) else 0


_SWALLOWED = frozenset({"builtins.AssertionError", "builtins.Exception", "builtins.BaseException"})


def _weakened(node: ast.AST, r: _Resolver) -> int:
    """Test code whose failures are swallowed: suppress(AssertionError), `except AssertionError`, an assert that
    is always true."""
    if isinstance(node, ast.Call) and _matches(r.qualify(node.func), ("contextlib.suppress",)):
        return 1 if any(r.qualify(a) & _SWALLOWED for a in node.args) else 0
    if isinstance(node, ast.ExceptHandler):
        if node.type is None:
            return 1
        kinds = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
        return 1 if any(r.qualify(k) & _SWALLOWED for k in kinds) else 0
    return 1 if _always_true(node) else 0


def _always_true(node: ast.AST) -> bool:
    if not isinstance(node, ast.Assert):
        return False
    if isinstance(node.test, ast.Tuple | ast.List | ast.Set | ast.Dict):
        return len(getattr(node.test, "elts", getattr(node.test, "keys", []))) > 0
    value = _const(node.test)
    return value is not _UNKNOWN and bool(value)


def _resolving_call(node: ast.Call) -> bool:
    """Calls that are themselves a name lookup (getattr, __import__, import_module), checked like a name."""
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
    return name in ("getattr", "__import__", "import_module", "__getattr__", "__getattribute__")


def _dynamic_getattr(node: ast.Call, r: _Resolver, is_test: bool) -> bool:
    """getattr(pytest.mark, name) with a computed name: anything on that module may come out."""
    if "builtins.getattr" not in r.qualify(node.func) or len(node.args) < 2:
        return False
    if isinstance(node.args[1], ast.Constant):
        return False
    roots = {q.split(".")[0] for q in r.qualify(node.args[0])}
    return bool(roots & set(SKIP_MODULES if is_test else EXIT_MODULES))


def _hooks(node: ast.AST, counts: Counter[str]) -> None:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        if node.name.startswith("pytest_") or node.name in UNITTEST_HOOKS:
            counts["hook"] += 1
    elif isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Store):
        name = node.id if isinstance(node, ast.Name) else node.attr
        if name.startswith("pytest_") or name in UNITTEST_HOOKS:
            counts["hook"] += 1
    elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _hook_name(node.value):
        counts["hook"] += 1


def _hook_name(text: str) -> bool:
    return text.startswith("pytest_") or text in UNITTEST_HOOKS


def _dead(node: ast.AST, block: list[ast.stmt]) -> int:
    """Assertions in a block that can never run: an `if`/`while` body under a constant-false test, or the `else`
    of a constant-true `if`."""
    if not isinstance(node, ast.If | ast.While):
        return 0
    value = _const(node.test)
    if value is _UNKNOWN:
        return 0
    if block is node.body and not value:
        return _assertions_in(block)
    if isinstance(node, ast.If) and block is node.orelse and value:
        return _assertions_in(block)
    return 0

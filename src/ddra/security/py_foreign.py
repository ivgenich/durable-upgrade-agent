"""Attribute writes on objects a module did not create itself (non-test source files).

A dependency-upgrade fix changes how the project calls a library; it almost never patches objects it does not own.
The alias-following rules in py_ast name the objects that matter (TestCase, pytest's Function, builtins), but a
loop variable, a parameter, `[TestCase][0]` or `type.__setattr__` reach the same objects without a name the
resolver can follow. So this is structural instead: every write of an attribute on an object that is not the
module's own counts, whatever the object is.

A write is `x.a = v` (also augmented, annotated and `del x.a`), `setattr(x, ...)` / `delattr(x, ...)`, any
`<expr>.__setattr__(x, ...)` / `.__delattr__(x, ...)` (`type.__setattr__`, `object.__setattr__`), and a store
into `vars(x)` or `x.__dict__` (subscript, `.update`, `.setdefault`, `.__setitem__`). It is the module's own when
`x` is:

- `self` / `cls`: the first parameter of a function defined directly in a class body, or `super()`;
- a name whose every binding in its scope is a `def` or `class`, a literal (`{}`, `[]`, a constant, ...) or a call
  of a class defined in this file (`r = Result()`).

Anything else counts: a parameter, a loop or `with` target, an imported name, an attribute chain (`self.a.b = v`),
a subscript, a call result. Scopes follow Python's: a function sees its own bindings, then enclosing functions,
then the module; names declared `global` / `nonlocal` and comprehension variables are never own.

Also always counted: a store into `globals()`, `vars()` (no argument) or `__builtins__` (subscript or dict writer),
and any use of `setattr` / `delattr` / `__setattr__` / `__delattr__` other than calling it directly
(`functools.partial(setattr, x)`, `f = setattr`, `map(setattr, ...)`): such a use hides what it writes.

Test files (count(tree, is_test=True)) patch freely through fixtures and mocks, so there a write counts only when
its object leads to a test-runner module (RUNNER_MODULES, not unittest.mock): written through an imported name of
one (`unittest.TestCase.run = ...`), or through a name bound, anywhere in the file, from an expression that uses
one (`for t in (P.Function,): t.runtest = ...` with `import _pytest.python as P`). The namespace stores and hidden
setter uses above count in test files too. A write through monkeypatch or mock.patch is a call, not a write.

These are heuristics with known bypasses (docs/THREAT_MODEL.md, "Known limits"); the runtime runner check
(verification.runner_guard) and the human approving the diff are the controls behind them.
"""

import ast
from collections.abc import Iterator

SETTERS = frozenset({"setattr", "delattr"})
DUNDER_SETTERS = frozenset({"__setattr__", "__delattr__"})
DICT_WRITERS = frozenset({"update", "setdefault", "__setitem__", "__delitem__", "pop", "clear"})
_LITERALS = (ast.Constant, ast.List, ast.Dict, ast.Set, ast.Tuple, ast.JoinedStr, ast.ListComp, ast.DictComp,
             ast.SetComp)  # fmt: skip
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_SCOPE_NODES = frozenset(_SCOPES)
_WRITE_NODES = frozenset({ast.Attribute, ast.Subscript, ast.Call})
_BINDING_NODES = frozenset({ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Assign, ast.AnnAssign,
                            ast.NamedExpr, ast.AugAssign, ast.For, ast.AsyncFor, ast.comprehension, ast.withitem,
                            ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ExceptHandler, ast.MatchAs,
                            ast.MatchStar})  # fmt: skip
RUNNER_MODULES = frozenset({"_pytest", "pytest", "unittest", "doctest"})
NAMESPACES = frozenset({"globals", "vars"})  # called with no argument


class _Namespace(ast.AST):
    """Stands for globals() / vars() / __builtins__: never the module's own object."""


def count(tree: ast.Module, *, is_test: bool = False) -> int:
    """How many attribute writes in the file target an object the module did not create (in a test file: one
    that leads to a test-runner module), plus hidden uses of a setter."""
    nodes = list(ast.walk(tree))  # one walk, reused
    classes = {n.name for n in nodes if isinstance(n, ast.ClassDef)}
    runner = _runner_names(nodes) if is_test else None
    return _Scope(tree, None, classes, method_self=None, runner=runner).foreign() + _hidden_setters(nodes)


class _Scope:
    def __init__(
        self,
        node: ast.AST,
        parent: _Scope | None,
        classes: set[str],
        method_self: str | None,
        runner: _Runner | None = None,
    ) -> None:
        self.node, self.parent, self.classes, self.runner = node, parent, classes, runner
        own: dict[str, bool] = {}
        if method_self is not None:
            own[method_self] = True
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
                if arg.arg != method_self:
                    own[arg.arg] = False
            for extra in (node.args.vararg, node.args.kwarg):
                if extra is not None:
                    own[extra.arg] = False
        self.nodes = list(_own_nodes(node))  # walked once, used again by foreign()
        for child in self.nodes:
            if type(child) not in _BINDING_NODES:
                continue
            for name, is_own in self._bindings(child):
                own[name] = own.get(name, True) and is_own
        self.own = own

    def _bindings(self, node: ast.AST) -> Iterator[tuple[str, bool]]:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield node.name, True
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.NamedExpr):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            made = node.value is not None and self._made_here(node.value)
            for t in targets:
                for name in _names(t):
                    yield name, made and isinstance(t, ast.Name)
        elif isinstance(node, ast.AugAssign | ast.For | ast.AsyncFor | ast.comprehension):
            for name in _names(node.target):
                yield name, False
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            for name in _names(node.optional_vars):
                yield name, False
        elif isinstance(node, ast.Import | ast.ImportFrom):
            for a in node.names:
                yield (a.asname or a.name).split(".")[0], False
        elif isinstance(node, ast.Global | ast.Nonlocal):
            for name in node.names:
                yield name, False
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            yield node.name, False

    def _made_here(self, value: ast.AST) -> bool:
        if isinstance(value, _LITERALS):
            return True
        return isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in self.classes

    def is_own(self, target: ast.AST) -> bool:
        if isinstance(target, ast.Call) and isinstance(target.func, ast.Name) and target.func.id == "super":
            return not target.args
        if not isinstance(target, ast.Name):
            return False
        scope: _Scope | None = self
        while scope is not None:
            if target.id in scope.own:
                return scope.own[target.id]
            scope = scope.parent
            while scope is not None and isinstance(scope.node, ast.ClassDef):  # class bodies are not enclosing
                scope = scope.parent
        return False

    def foreign(self) -> int:
        found = 0
        for child in self.nodes:
            kind = type(child)
            if kind in _SCOPE_NODES and child is not self.node:
                found += self._child(child).foreign()
            elif kind in _WRITE_NODES:
                found += sum(1 for target in _written(child) if self._counts(target))
        return found

    def _counts(self, target: ast.AST) -> bool:
        if isinstance(target, _Namespace):
            return True
        if self.is_own(target):
            return False
        return self.runner is None or self.runner.reaches(target)

    def _child(self, node: ast.AST) -> _Scope:
        method_self = None
        if isinstance(self.node, ast.ClassDef) and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            params = [*node.args.posonlyargs, *node.args.args]
            static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in node.decorator_list)
            method_self = params[0].arg if params and not static else None
        return _Scope(node, self, self.classes, method_self, self.runner)


def _own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes of one scope: nested function, lambda and class nodes are yielded but not entered (their
    decorators, defaults and bases belong to this scope and are yielded too)."""
    if isinstance(scope, ast.Lambda):
        todo: list[ast.AST] = [scope.body]
    elif isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        todo = list(scope.body)
    else:
        todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        yield node
        if isinstance(node, _SCOPES):
            outer: list[ast.AST] = list(getattr(node, "decorator_list", []))
            if isinstance(node, ast.ClassDef):
                outer += [*node.bases, *node.keywords]
            else:
                outer += [*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)]
            todo.extend(outer)
            continue
        todo.extend(ast.iter_child_nodes(node))


def _names(target: ast.AST) -> Iterator[str]:
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, ast.Tuple | ast.List):
        for el in target.elts:
            yield from _names(el)
    elif isinstance(target, ast.Starred):
        yield from _names(target.value)


def _written(node: ast.AST) -> Iterator[ast.AST]:
    """The objects whose attributes this node writes."""
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del):
        yield node.value
    elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del):
        if (owner := _namespace_of(node.value)) is not None:
            yield owner
    elif isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id in SETTERS and node.args:
            yield node.args[0]
        elif isinstance(func, ast.Attribute) and func.attr in DUNDER_SETTERS:
            # x.__setattr__(name, v) writes x; type.__setattr__(x, name, v) / object.__setattr__(x, ...) write x
            yield node.args[0] if len(node.args) >= 3 else func.value
        elif isinstance(func, ast.Attribute) and func.attr in DICT_WRITERS and _namespace_of(func.value) is not None:
            yield _namespace_of(func.value)  # type: ignore[misc]


def _namespace_of(node: ast.AST) -> ast.AST | None:
    """`x` for `vars(x)` and `x.__dict__`; a _Namespace for `globals()`, `vars()` and `__builtins__`; else None."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in NAMESPACES:
        return node.args[0] if node.args and node.func.id == "vars" else _Namespace()
    if isinstance(node, ast.Name) and node.id == "__builtins__":
        return _Namespace()
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return node.value
    return None


def _hidden_setters(nodes: list[ast.AST]) -> int:
    """Uses of setattr / delattr / __setattr__ / __delattr__ other than a direct call."""
    called = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    found = 0
    for node in nodes:
        named = isinstance(node, ast.Name) and node.id in SETTERS
        dunder = isinstance(node, ast.Attribute) and node.attr in DUNDER_SETTERS
        if (named or dunder) and isinstance(getattr(node, "ctx", None), ast.Load):
            found += id(node) not in called
    return found


class _Runner:
    """Which names in a test file lead to a test-runner module (file-wide, scopes ignored: conservative). A name
    is tainted when one of its bindings uses a runner import or a tainted name; found by one walk over a graph
    of "bound from" edges, so a long chain of bindings stays linear."""

    def __init__(self, imports: dict[str, str], values: list[tuple[str, ast.AST]]) -> None:
        self.imports = imports
        self.tainted = {name for name, qual in imports.items() if _is_runner(qual)}
        feeds: dict[str, list[str]] = {}
        todo = list(self.tainted)
        for name, value in values:
            direct, roots = self._uses(value)
            if direct:
                todo.append(name)
            for root in roots:
                feeds.setdefault(root, []).append(name)
        while todo:
            name = todo.pop()
            if name in self.tainted and name not in imports:
                continue
            self.tainted.add(name)
            todo.extend(n for n in feeds.pop(name, []) if n not in self.tainted)

    def _uses(self, expr: ast.AST) -> tuple[bool, set[str]]:
        """(uses a runner import, the other names it uses)."""
        if type(expr) is ast.Name:  # the common case, fast
            name = expr.id
            if name in self.imports:
                return _is_runner(self.imports[name]), set()
            return False, {name}
        roots: set[str] = set()
        todo = [expr]
        while todo:
            node = todo.pop()
            dotted = _dotted(node)
            if dotted is None:
                todo.extend(ast.iter_child_nodes(node))
                continue
            root, _, rest = dotted.partition(".")
            if root in self.imports:
                if _is_runner(f"{self.imports[root]}.{rest}".rstrip(".")):
                    return True, roots
            else:
                roots.add(root)
        return False, roots

    def reaches(self, expr: ast.AST) -> bool:
        """Whether `expr` uses a runner module or a name bound from one (`unittest.mock...` does not count)."""
        direct, roots = self._uses(expr)
        return direct or bool(roots & self.tainted)


def _runner_names(nodes: list[ast.AST]) -> _Runner:
    imports: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for a in node.names:
                imports[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                imports[a.asname or a.name] = f"{node.module}.{a.name}"
    values: list[tuple[str, ast.AST]] = []
    if any(_is_runner(q) for q in imports.values()):  # no runner import: nothing can lead to one
        for node in nodes:
            if type(node) not in _BINDERS:
                continue
            for target, value in _bound(node):
                values.extend((name, value) for name in _names(target))
    return _Runner(imports, values)


_BINDERS = frozenset({ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.For, ast.AsyncFor, ast.comprehension,
                      ast.withitem})  # fmt: skip


def _bound(node: ast.AST) -> Iterator[tuple[ast.AST, ast.AST]]:
    """(target, value) pairs: what each binding of a name is bound from."""
    if isinstance(node, ast.Assign):
        for t in node.targets:
            yield t, node.value
    elif isinstance(node, ast.AnnAssign | ast.AugAssign | ast.NamedExpr) and node.value is not None:
        yield node.target, node.value
    elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
        yield node.target, node.iter
    elif isinstance(node, ast.withitem) and node.optional_vars is not None:
        yield node.optional_vars, node.context_expr


def _dotted(node: ast.AST) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def _is_runner(qual: str) -> bool:
    return qual.split(".")[0] in RUNNER_MODULES and not (qual == "unittest.mock" or qual.startswith("unittest.mock."))

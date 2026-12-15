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
"""

import ast
from collections.abc import Iterator

SETTERS = frozenset({"setattr", "delattr"})
DUNDER_SETTERS = frozenset({"__setattr__", "__delattr__"})
DICT_WRITERS = frozenset({"update", "setdefault", "__setitem__", "__delitem__", "pop", "clear"})
_LITERALS = (ast.Constant, ast.List, ast.Dict, ast.Set, ast.Tuple, ast.JoinedStr, ast.ListComp, ast.DictComp,
             ast.SetComp)  # fmt: skip
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def count(tree: ast.Module) -> int:
    """How many attribute writes in the file target an object the module did not create."""
    classes = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    return _Scope(tree, None, classes, method_self=None).foreign()


class _Scope:
    def __init__(self, node: ast.AST, parent: _Scope | None, classes: set[str], method_self: str | None) -> None:
        self.node, self.parent, self.classes = node, parent, classes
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
        for child in _own_nodes(node):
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
        for child in _own_nodes(self.node):
            if isinstance(child, _SCOPES) and child is not self.node:
                found += self._child(child).foreign()
                continue
            found += sum(1 for target in _written(child) if not self.is_own(target))
        return found

    def _child(self, node: ast.AST) -> _Scope:
        method_self = None
        if isinstance(self.node, ast.ClassDef) and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            params = [*node.args.posonlyargs, *node.args.args]
            static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in node.decorator_list)
            method_self = params[0].arg if params and not static else None
        return _Scope(node, self, self.classes, method_self)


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
    """`x` for `vars(x)` and `x.__dict__`, else None."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "vars" and node.args:
        return node.args[0]
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return node.value
    return None

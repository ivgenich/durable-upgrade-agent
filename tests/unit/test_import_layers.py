"""R4-15: no import cycle between modules, the gates and sandbox do not import the approval package (the diff and
hidden-character helpers they share live in ddra.core), and the packages that used to import each other in a ring
are layered: core < verification < ecosystems < security < sandbox. A module may import its own package or one
below it, never one above, so the ring between sandbox, security and ecosystems cannot come back. Read from the
source with ast (function-level imports included): nothing is imported.

What each layer holds: ecosystems knows what a repository is (layout, paths, requirements, the image names);
security holds every gate, npm and Python (security.python_checks); sandbox runs things (Docker, the installers, the
Python sandbox in sandbox.python_sandbox) and dispatches on the ecosystem. One import upward is allowed: the
re-export ddra.ecosystems.python.checks, kept for workflows/checkout_steps.py until that line names
security.python_checks."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"


def _graph() -> dict[str, set[str]]:
    mods: dict[str, Path] = {}
    for f in (SRC / "ddra").rglob("*.py"):
        name = ".".join(f.relative_to(SRC).with_suffix("").parts).removesuffix(".__init__")
        mods[name] = f
    graph: dict[str, set[str]] = {m: set() for m in mods}
    for name, f in mods.items():
        for node in ast.walk(ast.parse(f.read_text())):
            targets: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                targets = [f"{node.module}.{a.name}" for a in node.names] + [node.module]
            elif isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            graph[name] |= {t for t in targets if t in mods and t != name and not name.startswith(t + ".")}
    return graph


def _cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Strongly connected components of more than one module (Tarjan, iterative)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []
    for root in graph:
        if root in index:
            continue
        work = [(root, iter(sorted(graph[root])))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = len(index)
                    stack.append(nxt)
                    on.add(nxt)
                    work.append((nxt, iter(sorted(graph[nxt]))))
                elif nxt in on:
                    low[v] = min(low[v], index[nxt])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    out.append(sorted(comp))
    return out


def test_no_module_imports_itself_through_others() -> None:
    assert _cycles(_graph()) == []


def test_gates_and_sandbox_do_not_import_the_approval_package() -> None:
    graph = _graph()
    found = sorted(
        (m, t)
        for m, ts in graph.items()
        if m.startswith(("ddra.security.", "ddra.sandbox."))
        for t in ts
        if t.startswith("ddra.approval")
    )
    assert found == []


LAYERS = ("core", "verification", "ecosystems", "security", "sandbox")  # lowest first
ALLOWED_UPWARD = {("ddra.ecosystems.python.checks", "ddra.security.python_checks")}


def _package(module: str) -> str | None:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 else None


def _upward(graph: dict[str, set[str]]) -> list[tuple[str, str]]:
    rank = {p: i for i, p in enumerate(LAYERS)}
    found = []
    for m, ts in graph.items():
        src = _package(m)
        if src not in rank:
            continue
        for t in ts:
            dst = _package(t)
            if dst in rank and rank[dst] > rank[src] and (m, t) not in ALLOWED_UPWARD:
                found.append((m, t))
    return sorted(found)


def test_the_layered_packages_import_only_downward() -> None:
    assert _upward(_graph()) == []


def test_the_check_finds_an_upward_import() -> None:
    graph = {"ddra.ecosystems.dispatch": {"ddra.sandbox.path_policy"}, "ddra.sandbox.checks": {"ddra.ecosystems"}}
    assert _upward(graph) == [("ddra.ecosystems.dispatch", "ddra.sandbox.path_policy")]


def test_no_ring_between_sandbox_security_and_ecosystems() -> None:
    """The three packages as nodes; the one allowed re-export left out. No strongly connected group remains."""
    ring = {"sandbox", "security", "ecosystems"}
    packages: dict[str, set[str]] = {p: set() for p in ring}
    for m, ts in _graph().items():
        src = _package(m)
        for t in ts:
            dst = _package(t)
            if src in ring and dst in ring and src != dst and (m, t) not in ALLOWED_UPWARD:
                packages[src].add(dst)
    assert _cycles({f"ddra.{p}": {f"ddra.{d}" for d in ds} for p, ds in packages.items()}) == []


def test_the_allowed_upward_import_is_only_a_re_export() -> None:
    """The exception stays a pass-through: the module defines nothing of its own."""
    shim = SRC / "ddra" / "ecosystems" / "python" / "checks.py"
    if not shim.exists():
        return
    body = [n for n in ast.parse(shim.read_text()).body if not isinstance(n, ast.Expr)]
    assert all(isinstance(n, (ast.ImportFrom, ast.Assign)) for n in body)

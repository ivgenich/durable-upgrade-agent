"""Every reason the service has for giving a repo no run maps to one doctor line (admin/doctor/reasons.py).

The reasons are read from the service's source, not listed by hand here: a new refusal in any of these places
without an entry in REASONS fails this test. An f-string's fields read as `{}`.
"""

import ast
import inspect
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from ddra.admin.doctor.reasons import HOST, REASONS
from ddra.admin.doctor.run import CHECK_IDS
from ddra.agent import budget
from ddra.app import drainer
from ddra.core.reasons import Reason
from ddra.ecosystems.python import layout
from ddra.github import event_router
from ddra.security import lockfile_kind
from ddra.storage import admission, inbox_processor, reopen_guard
from ddra.workflows import checkout_steps, pr_workflow, runtime

ACTIONS = {"start_run", "wake_run", "ignore"}


def _tree(module: ModuleType) -> ast.Module:
    return ast.parse(Path(inspect.getfile(module)).read_text())


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node: ast.AST, name: str) -> Iterator[ast.Call]:
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if (isinstance(f, ast.Name) and f.id == name) or (isinstance(f, ast.Attribute) and f.attr == name):
                yield n


def _text(node: ast.AST, module: ModuleType) -> list[str]:
    """The string(s) a node can be: a literal, an f-string (fields as {}), a module constant, either side of an if."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return ["".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)]  # type: ignore[misc]
    if isinstance(node, ast.Name) and isinstance(value := getattr(module, node.id, None), str):
        return [value]
    if isinstance(node, ast.IfExp):
        return _text(node.body, module) + _text(node.orelse, module)
    return []


def _returns(func: ast.FunctionDef, module: ModuleType) -> list[str]:
    return [t for n in ast.walk(func) if isinstance(n, ast.Return) and n.value for t in _text(n.value, module)]


def _arg(call: ast.Call, i: int, module: ModuleType) -> list[str]:
    return _text(call.args[i], module) if len(call.args) > i else []


def router() -> set[str]:
    tree = _tree(event_router)
    m = event_router
    ignores = {t for c in _calls(tree, "Decision") if _arg(c, 0, m) == ["ignore"] for t in _arg(c, 1, m)}
    refusals = _returns(_function(tree, "refusal"), m) + _returns(_function(tree, "refusal_code"), m)
    return ignores | set(refusals)


def inbox() -> set[str]:
    found: set[str] = set()
    for n in ast.walk(_function(_tree(inbox_processor), "_route")):
        if isinstance(n, ast.Return) and n.value is not None:
            tuples = [t for t in ast.walk(n.value) if isinstance(t, ast.Tuple) and t.elts]
            found |= {s for t in tuples for s in _text(t.elts[0], inbox_processor)}
    return found - ACTIONS


def reopen() -> set[str]:
    return set(_returns(_function(_tree(reopen_guard), "refusal"), reopen_guard)) | {reopen_guard.REFUSED_AUDIT}


def admitted() -> set[str]:
    whys = {
        t
        for n in ast.walk(_tree(admission))
        if isinstance(n, ast.Dict)
        for k, v in zip(n.keys, n.values, strict=True)
        if isinstance(k, ast.Constant) and k.value == "why"
        for t in _text(v, admission)
    }
    return set(admission.UNLISTED) | whys


def drained() -> set[str]:
    tree = _tree(drainer)
    found = {t for c in _calls(tree, "end_after_error") for t in _arg(c, 2, drainer)}
    reasons = [k.value for c in _calls(tree, "transition") for k in c.keywords if k.arg == "reason"]
    found |= {t for r in reasons for t in _text(r, drainer)}
    if "workflow_{}" in found:  # f"workflow_{status.lower()}" over the dead statuses
        found = (found - {"workflow_{}"}) | {f"workflow_{s.lower()}" for s in drainer.DEAD_WORKFLOW}
    return found


def budgets() -> set[str]:
    return {t for c in _calls(_tree(budget), "BudgetExceededError") for t in _arg(c, 0, budget)}


def caps() -> set[str]:
    return {f"cap:{t}" for c in _calls(_tree(runtime), "Cap") for t in _arg(c, 0, runtime)}


def before_repair() -> set[str]:
    """The run's own endings before it starts repairing: PR load and preflight (later endings are a run's)."""
    found: set[str] = set()
    for stmt in _function(_tree(pr_workflow), "_pr_run").body:
        if "REPAIRING" in ast.dump(stmt):
            break
        found |= {t for c in _calls(stmt, "_end") for t in _arg(c, 2, pr_workflow)}
        found |= {t for c in _calls(stmt, "_superseded") for t in _arg(c, 3, pr_workflow)}
    return found


def preflight() -> set[str]:
    found: set[str] = set()
    for n in ast.walk(_function(_tree(checkout_steps), "preflight_step")):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values, strict=True):
                if isinstance(k, ast.Constant) and k.value == "findings" and isinstance(v, ast.List):
                    found |= {t for e in v.elts for t in _text(e, checkout_steps)}
    return found


def layouts() -> set[str]:
    found: set[str] = set()
    for c in _calls(_tree(layout), "Refusal"):
        if c.args and isinstance(code := c.args[0], ast.Attribute):
            found.add(Reason[code.attr].value)
    return found


def lock_kinds() -> set[str]:
    found: set[str] = set()
    for c in _calls(_tree(lockfile_kind), "Detected"):
        if c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value is None:
            found |= set(_arg(c, 1, lockfile_kind))
    return found


SOURCES = {
    "event_router": router,
    "inbox_processor": inbox,
    "reopen_guard": reopen,
    "admission": admitted,
    "drainer": drained,
    "budget": budgets,
    "runtime caps": caps,
    "pr_workflow before repair": before_repair,
    "preflight": preflight,
    "python layout": layouts,
    "lockfile kind": lock_kinds,
}


def service_reasons() -> set[str]:
    return set().union(*(read() for read in SOURCES.values()))


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_each_source_still_yields_reasons(source: str) -> None:
    """A refactor that hides a source's reasons from this scan must fail here, not pass quietly."""
    assert SOURCES[source](), f"no reason found in {source}: update the scan in this test"


def test_every_service_reason_has_a_doctor_line() -> None:
    missing = sorted(service_reasons() - REASONS.keys())
    assert not missing, f"refusal reasons with no doctor line: add them to admin/doctor/reasons.py: {missing}"


def test_no_stale_entries() -> None:
    stale = sorted(REASONS.keys() - service_reasons())
    assert not stale, f"admin/doctor/reasons.py lists reasons the service no longer has: {stale}"


def test_every_entry_names_a_doctor_check() -> None:
    bad = {k: e.check for k, e in REASONS.items() if e.check not in CHECK_IDS | {HOST}}
    assert not bad


def test_scan_catches_a_new_reason(tmp_path: Path) -> None:
    """The scan reads a new ignore reason in the router; it has no entry, so the coverage test would fail."""
    src = 'def route():\n    return Decision("ignore", f"draft PR {n}")\n'
    found = {t for c in _calls(ast.parse(src), "Decision") for t in _arg(c, 1, event_router)}
    assert found == {"draft PR {}"}
    assert not found <= REASONS.keys()

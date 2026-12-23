"""Every reason at the scanned sites of the service maps to one doctor line (admin/doctor/reasons.py).

The reasons are read from the service's source, not listed by hand here: a new refusal at any scanned site without
an entry in REASONS fails this test. An f-string's fields, and a log line's %-fields, read as `{}`. An expression
at a scanned site that the scan cannot read fails the test too (Unreadable), unless DYNAMIC names it and says where
its values are scanned instead.
"""

import ast
import enum
import inspect
import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from ddra.admin.doctor.reasons import HOST, REASONS
from ddra.admin.doctor.run import CHECK_IDS
from ddra.agent import budget
from ddra.app import drainer, poller, webhooks
from ddra.ecosystems.python import layout
from ddra.github import event_router
from ddra.security import lockfile_kind
from ddra.storage import admission, inbox_processor, reopen_guard
from ddra.workflows import checkout_steps, pr_workflow, repair_round, runtime

ACTIONS = {"start_run", "wake_run", "ignore"}
# Expressions at scanned sites whose values are scanned elsewhere, keyed by (module, function, source text), with
# how many sites each has. A new use of the same text (another function, or one more site) fails the scan.
DYNAMIC: dict[tuple[str, str, str], int] = {
    ("ddra.workflows.pr_workflow", "_pr_run", "pr['refused']"): 1,  # event_router.refusal_code (router)
    # python layout, lockfile kind, preflight; a PR's patch findings are out of scope
    ("ddra.workflows.pr_workflow", "_pr_run", "pre['findings'][0]"): 1,
    ("ddra.agent.budget", "check_llm_call", "self.stopped"): 1,  # Budget.stop() callers (repair_round)
    ("ddra.agent.budget", "reserve_tool_call", "self.stopped"): 1,
    ("ddra.storage.inbox_processor", "_route", "action"): 1,  # the router's own action (start_run, ...)
}
USED: dict[tuple[str, str, str], int] = {}  # filled by Site.text during a scan
_PERCENT = re.compile(r"%[-#0 +]*[0-9.]*[sdfr]")


class UnreadableError(AssertionError):
    pass


class Site:
    """A module's source, for reading the strings at its call sites."""

    def __init__(self, module: ModuleType, source: str | None = None) -> None:
        self.module = module
        self.tree = ast.parse(source if source is not None else Path(inspect.getfile(module)).read_text())

    def function(self, name: str) -> ast.FunctionDef:
        return next(n for n in ast.walk(self.tree) if isinstance(n, ast.FunctionDef) and n.name == name)

    def _enclosing(self, node: ast.AST) -> ast.FunctionDef | None:
        for f in ast.walk(self.tree):
            if isinstance(f, ast.FunctionDef) and any(n is node for n in ast.walk(f)):
                inner = [g for g in ast.walk(f) if g is not f and isinstance(g, ast.FunctionDef)]
                if not any(any(n is node for n in ast.walk(g)) for g in inner):
                    return f
        return None

    def _attribute(self, node: ast.Attribute) -> object:
        parts: list[str] = []
        cur: ast.expr = node
        while isinstance(cur, ast.Attribute):
            parts.insert(0, cur.attr)
            cur = cur.value
        if not isinstance(cur, ast.Name):
            return None
        value: object = getattr(self.module, cur.id, None)
        for part in parts:
            value = getattr(value, part, None)
        return value

    def _local(self, node: ast.Name, func: ast.FunctionDef | None) -> list[str] | None:
        """The values a local variable is given in its function: a string expression, or the returns of a
        function of this module it is assigned from."""
        if func is None:
            return None
        values: list[ast.expr] = []
        for n in ast.walk(func):
            if (isinstance(n, ast.NamedExpr) and n.target.id == node.id) or (
                isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in n.targets)
            ):
                values.append(n.value)
        if not values:
            return None
        found: list[str] = []
        for v in values:
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name):
                found += self.returns(self.function(v.func.id))
            else:
                found += self.text(v)
        return found

    def text(self, node: ast.expr) -> list[str]:
        """The string(s) a node can be: a literal, an f-string, a constant or enum member of the module, a local
        variable, either side of an if. Anything else raises UnreadableError, unless DYNAMIC names it."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.JoinedStr):
            return ["".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values)]
        if isinstance(node, ast.IfExp):
            return self.text(node.body) + self.text(node.orelse)
        if isinstance(node, ast.Attribute) and isinstance(value := self._attribute(node), str):
            return [value.value if isinstance(value, enum.Enum) else value]
        if isinstance(node, ast.Name):
            if isinstance(value := getattr(self.module, node.id, None), str):
                return [value]
            if (local := self._local(node, self._enclosing(node))) is not None:
                return local
        func = self._enclosing(node)
        key = (self.module.__name__, func.name if func else "", ast.unparse(node))
        if key in DYNAMIC:
            USED[key] = USED.get(key, 0) + 1
            return []
        raise UnreadableError(f"{self.module.__name__}: cannot read {ast.unparse(node)!r} at a scanned site")

    def arg(self, call: ast.Call, i: int, keyword: str = "") -> list[str]:
        if len(call.args) > i:
            return self.text(call.args[i])
        for k in call.keywords:
            if k.arg == keyword:
                return self.text(k.value)
        raise UnreadableError(f"{self.module.__name__}: {ast.unparse(call)!r} has no argument {i} ({keyword})")

    def returns(self, func: ast.FunctionDef) -> list[str]:
        values = [n.value for n in ast.walk(func) if isinstance(n, ast.Return) and n.value is not None]
        return [t for v in values if not (isinstance(v, ast.Constant) and v.value is None) for t in self.text(v)]


def _calls(node: ast.AST, name: str) -> Iterator[ast.Call]:
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if (isinstance(f, ast.Name) and f.id == name) or (isinstance(f, ast.Attribute) and f.attr == name):
                yield n


def _strings(nodes: list[ast.expr], site: Site) -> set[str]:
    return {t for n in nodes for t in site.text(n)}


def router() -> set[str]:
    s = Site(event_router)
    ignores = {t for c in _calls(s.tree, "Decision") if s.arg(c, 0) == ["ignore"] for t in s.arg(c, 1)}
    return ignores | set(s.returns(s.function("refusal"))) | set(s.returns(s.function("refusal_code")))


def inbox() -> set[str]:
    s = Site(inbox_processor)
    found: set[str] = set()
    for n in ast.walk(s.function("_route")):
        if isinstance(n, ast.Return) and n.value is not None:
            tuples = [t for t in ast.walk(n.value) if isinstance(t, ast.Tuple) and t.elts]
            found |= _strings([t.elts[0] for t in tuples], s)
    return found - ACTIONS


def reopen() -> set[str]:
    s = Site(reopen_guard)
    return set(s.returns(s.function("refusal"))) | {reopen_guard.REFUSED_AUDIT}


def admitted() -> set[str]:
    s = Site(admission)
    whys = [
        v
        for n in ast.walk(s.tree)
        if isinstance(n, ast.Dict)
        for k, v in zip(n.keys, n.values, strict=True)
        if isinstance(k, ast.Constant) and k.value == "why"
    ]
    return {*admission.UNLISTED, admission.CAPPED} | _strings(whys, s)


def drained() -> set[str]:
    s = Site(drainer)
    found = {t for c in _calls(s.tree, "end_after_error") for t in s.arg(c, 2)}
    found |= _strings([k.value for c in _calls(s.tree, "transition") for k in c.keywords if k.arg == "reason"], s)
    if "workflow_{}" in found:  # f"workflow_{status.lower()}" over the dead statuses
        found = (found - {"workflow_{}"}) | {f"workflow_{x.lower()}" for x in drainer.DEAD_WORKFLOW}
    return found


def budgets() -> set[str]:
    found: set[str] = set()
    for module in (budget, repair_round):
        s = Site(module)
        found |= {t for c in _calls(s.tree, "BudgetExceededError") for t in s.arg(c, 0)}
        found |= {t for c in _calls(s.tree, "stop") if c.args for t in s.arg(c, 0)}
    return found


def caps() -> set[str]:
    s = Site(runtime)
    return {f"cap:{t}" for c in _calls(s.tree, "Cap") for t in s.arg(c, 0, "kind")}


def before_repair() -> set[str]:
    """The run's own endings before it starts repairing: PR load and preflight (later endings are a run's)."""
    s = Site(pr_workflow)
    found: set[str] = set()
    for stmt in s.function("_pr_run").body:
        if "REPAIRING" in ast.dump(stmt):
            break
        found |= {t for c in _calls(stmt, "_end") for t in s.arg(c, 2, "reason")}
        found |= {t for c in _calls(stmt, "_superseded") for t in s.arg(c, 3, "reason")}
    return found


def preflight() -> set[str]:
    s = Site(checkout_steps)
    found: set[str] = set()
    for n in ast.walk(s.function("preflight_step")):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values, strict=True):
                if isinstance(k, ast.Constant) and k.value == "findings" and isinstance(v, ast.List):
                    found |= _strings(v.elts, s)
    return found


def layouts() -> set[str]:
    s = Site(layout)
    return {t for c in _calls(s.tree, "Refusal") for t in s.arg(c, 0, "code")}


def lock_kinds() -> set[str]:
    s = Site(lockfile_kind)
    found: set[str] = set()
    for c in _calls(s.tree, "Detected"):
        if c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value is None:
            found |= set(s.arg(c, 1, "detail"))
    return found


def polled() -> set[str]:
    """Why a poll pass skips a repo or a PR: its warnings (%-fields read as {})."""
    s = Site(poller)
    found = {t for c in _calls(s.tree, "warning") if isinstance(c.func, ast.Attribute) for t in s.arg(c, 0)}
    return {_PERCENT.sub("{}", t) for t in found}


def webhook() -> set[str]:
    """Why the webhook endpoint refuses a delivery: its HTTP error details."""
    s = Site(webhooks)
    return {t for c in _calls(s.tree, "HTTPException") for t in s.arg(c, 1, "detail")}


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
    "poller": polled,
    "webhooks": webhook,
}


def service_reasons() -> set[str]:
    USED.clear()
    return set().union(*(read() for read in SOURCES.values()))


def test_dynamic_sites_are_exactly_the_known_ones() -> None:
    """Each DYNAMIC entry is met at exactly its known number of sites: no new use hides behind an old one."""
    service_reasons()
    assert USED == DYNAMIC


def test_a_new_use_of_a_dynamic_text_is_caught() -> None:
    """The escape: a reason routed through `pre["findings"][0]` before REPAIRING adds a site, and fails."""
    src = Path(inspect.getfile(pr_workflow)).read_text()
    marker = "    s.transition_step(run_id, State.PREFLIGHT.value)\n"
    assert marker in src
    escape = (
        '    pre = {"findings": ["draft_pr_refused"]}\n    return _end(run_id, State.NEEDS_HUMAN, pre["findings"][0])\n'
    )
    site = Site(pr_workflow, src.replace(marker, escape + marker, 1))
    USED.clear()
    for stmt in site.function("_pr_run").body:
        if "REPAIRING" in ast.dump(stmt):
            break
        for c in _calls(stmt, "_end"):
            site.arg(c, 2, "reason")
    assert USED[("ddra.workflows.pr_workflow", "_pr_run", "pre['findings'][0]")] == 2
    assert {k: v for k, v in DYNAMIC.items() if k[0] == "ddra.workflows.pr_workflow"} != USED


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


def test_scan_catches_a_new_reason() -> None:
    """The scan reads a new ignore reason in the router; it has no entry, so the coverage test would fail."""
    s = Site(event_router, 'def route():\n    return Decision("ignore", f"draft PR {n}")\n')
    found = {t for c in _calls(s.tree, "Decision") for t in s.arg(c, 1)}
    assert found == {"draft PR {}"}
    assert not found <= REASONS.keys()


def test_scan_reads_an_enum_member() -> None:
    """Escape 1: a reason written as Reason.X (not a literal) is read, not skipped."""
    s = Site(layout, "def f():\n    return Refusal(Reason.MODULE_STUBBED, 'x')\n")
    assert {t for c in _calls(s.tree, "Refusal") for t in s.arg(c, 0, "code")} == {"module_stubbed"}


def test_scan_reads_a_local_variable() -> None:
    """Escape 2: a reason held in a local variable is followed to its values."""
    src = 'def g():\n    why = "draft_pr" if x else f"label {y}"\n    return Decision("ignore", why)\n'
    s = Site(event_router, src)
    assert {t for c in _calls(s.tree, "Decision") for t in s.arg(c, 1)} == {"draft_pr", "label {}"}


def test_scan_fails_loudly_on_what_it_cannot_read() -> None:
    """Escape 3: a reason built some other way (a call, a lookup) fails the scan instead of passing quietly."""
    s = Site(event_router, 'def g():\n    return Decision("ignore", reasons[kind])\n')
    with pytest.raises(UnreadableError, match="reasons\\[kind\\]"):
        [s.arg(c, 1) for c in _calls(s.tree, "Decision")]

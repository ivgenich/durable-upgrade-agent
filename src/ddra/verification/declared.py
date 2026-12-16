"""Tests the agent says it removed on purpose (the `declare_removed_test` tool, agent/declare_tool.py).

A declaration never makes a run pass. A declared test that passed on base and is gone from head + patch gives the
finding `test_removed_declared` instead of `test_outcome_regressed` (outcomes.compare). Under approve_first that
finding is a warning in the proposal, with the agent's reason; under auto it blocks (verification/warnings.py). Every
other rule still applies: a declared test that is still there but fails is a regression, a fewer-tests count is
allowed only for the declared tests that were removed, and every other finding blocks as before.

The limits below are checked twice: by the tool, so the model hears about them, and here, so a record that breaks
them (an old one, a hand-edited one) still cannot widen what a declaration covers.

Declared ids must name a test in the base report. An id that does not is ignored and listed as unknown, and so is
an id with position-numbered siblings (`x` and `x#2`: npm numbers repeated titles by position). A pytest
node id (`tests/test_a.py::TestX::test_y`) also matches the report's id for the same test (`tests.test_a.TestX::
test_y`, from pytest's junit report), since the node id is what the model sees in pytest's output.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

MAX_DECLARED = 20  # declarations kept per round; later ones are refused
MAX_ID_CHARS = 500
MAX_REASON_CHARS = 300
RESERVED = "ddra:"  # our own keys (outcomes.RUNNER_KEY, npm_report.RUNNER_MADE): never a declarable test
PASSED = "passed"  # outcomes.PASSED (outcomes imports this module)
CODE = "test_removed_declared"
UNKNOWN = "declared_test_unknown"  # a note in the proposal, never a finding
_NUMBERED = re.compile(r"#\d+$")  # npm_report numbers a repeated id by position: `id#2`, `id#3`, ...


def problem(test_id: object, reason: object) -> str | None:
    """Why one declaration is refused, or None when it is well formed."""
    if not isinstance(test_id, str) or not test_id.strip():
        return "test_id must be a non-empty string"
    if not isinstance(reason, str) or not reason.strip():
        return "reason must be a non-empty string"
    if len(test_id) > MAX_ID_CHARS:
        return f"test_id is longer than {MAX_ID_CHARS} characters"
    if len(reason) > MAX_REASON_CHARS:
        return f"reason is longer than {MAX_REASON_CHARS} characters"
    if test_id.startswith(RESERVED):
        return "that id is not a test"
    return None


def resolve(
    declared: Sequence[Mapping[str, Any]] | None, base: Mapping[str, str] | None
) -> tuple[dict[str, str], list[str]]:
    """(base test id -> reason, unknown ids). Only MAX_DECLARED well-formed declarations count, in call order; the
    earliest one for an id wins, and an id with no test of that name on base is unknown."""
    known: dict[str, str] = {}
    unknown: list[str] = []
    kept = [d for d in declared or [] if problem(d.get("test_id"), d.get("reason")) is None][:MAX_DECLARED]
    tests = {t for t in base or {} if not t.startswith(RESERVED)}
    for d in kept:
        test_id, reason = str(d["test_id"]), str(d["reason"])
        match = next((c for c in _candidates(test_id) if c in tests), None)
        if match is None or _numbered(match, tests):
            if test_id not in unknown:
                unknown.append(test_id)
        elif match not in known:
            known[match] = reason
    return known, unknown


def _numbered(test_id: str, tests: set[str]) -> bool:
    """Whether the id has position-numbered siblings on base (`x` with `x#2`, or `x#2` itself): a patch that adds
    or removes one of them shifts the numbers, so the id may name a different test after it. Refused."""
    stem = _NUMBERED.sub("", test_id)
    return stem != test_id or any(t != stem and _NUMBERED.sub("", t) == stem for t in tests)


def _candidates(test_id: str) -> list[str]:
    """The id as given, then the junit form of a pytest node id (path.py::Class::name -> path.Class::name)."""
    parts = test_id.split("::")
    if len(parts) < 2 or not parts[0].endswith(".py"):
        return [test_id]
    module = parts[0][: -len(".py")].replace("/", ".")
    classname = ".".join([module, *parts[1:-1]])
    return [test_id, f"{classname}::{parts[-1]}"]


def removed(base: Mapping[str, str], patched: Mapping[str, str], declared: Mapping[str, str] | None) -> list[str]:
    """The declared tests that passed on base and are not in the head + patch report at all, sorted."""
    if not declared:
        return []
    return sorted(t for t in declared if base.get(t) == PASSED and t not in patched)


def places(
    known: Mapping[str, str],
    unknown: Sequence[str],
    base: Mapping[str, str] | None,
    patched: Mapping[str, str] | None,
) -> list[dict[str, Any]]:
    """Proposal entries (like gates_step's `where`): one per removed declared test, with the agent's reason
    (untrusted: proposal_warning shows it as escaped inline code), then one note per unknown id."""
    gone = removed(base, patched, known) if base is not None and patched is not None else []
    out: list[dict[str, Any]] = [{"code": CODE, "path": t, "lines": [], "reason": known[t]} for t in gone]
    return out + [{"code": UNKNOWN, "path": t, "lines": []} for t in unknown]

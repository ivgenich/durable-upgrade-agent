"""The workflow routes for a declared test removal and for the text rules that warn only next to a clean per-test
check, with every step stubbed (no DBOS, Docker, GitHub or database). A Python pytest run, so its status is
`per_test`; npm has no per-test check while verification.npm_outcomes is off."""

from typing import Any

import pytest

from ddra.verification import outcomes
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from tests.unit.test_handover_wiring import CHECK, PRE, ROUND, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

K = outcomes.RUNNER_KEY
BASE = {"t.A::keep": "passed", "t.A::old_api": "passed", "t.A::extra": "passed", K: "intact"}
HEAD = {"t.A::keep": "passed", "t.A::old_api": "failed", "t.A::extra": "passed", K: "intact"}
FIXED = {"t.A::keep": "passed", "t.A::old_api": "passed", "t.A::extra": "passed", K: "intact"}
REMOVED = {"t.A::keep": "passed", "t.A::old_api": "passed", K: "intact"}  # extra removed, old_api fixed
BROKEN_REMOVED = {"t.A::keep": "passed", "t.A::extra": "passed", K: "intact"}  # old_api (broken by the bump) removed
SKIP_WHERE = [{"code": "test_skip_added", "path": "tests/t.py", "lines": [4]}]
DECLARED = [{"test_id": "t.py::A::extra", "reason": "v4 dropped extra"}]


def _setup(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[Any, ...]],
    *,
    patched: dict[str, str],
    findings: list[str],
    where: list[dict[str, Any]],
    declared: list[dict[str, str]] | None,
    policy: str = "approve_first",
) -> None:
    rows = {"base": {**CHECK, "outcomes": BASE}, "head": {**CHECK, "exit_code": 1, "outcomes": HEAD}}
    rows["patched"] = {**CHECK, "outcomes": patched}
    monkeypatch.setattr(s, "preflight_step", lambda *a: {**PRE, "test_cmd": "python -m pytest -q"})
    monkeypatch.setattr(s, "verify_check_step", lambda key, *a: rows[key.rsplit(":", 1)[1]])
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": findings, "where": where})
    monkeypatch.setattr(s, "policy_step", lambda *a: policy)
    monkeypatch.setattr(s, "publish_step", lambda *a: pytest.fail("pushed"))
    round_result = {**ROUND, "declared": declared} if declared is not None else dict(ROUND)
    monkeypatch.setattr(wf, "repair_round", lambda spec: round_result)

    def post(*a: Any) -> int:
        calls.append(("proposal", *a))
        return 41

    monkeypatch.setattr(s, "post_proposal_step", post)
    monkeypatch.setattr(wf, "wait_for", lambda *a, **k: None)  # approval_timeout


def _proposal(calls: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    [post] = [c for c in calls if c[0] == "proposal"]
    return list(post[-1])


def test_a_skip_next_to_a_clean_per_test_check_is_a_warning(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    _setup(monkeypatch, calls, patched=FIXED, findings=["test_skip_added"], where=SKIP_WHERE, declared=[])
    assert _run()["reason"] == "approval_timeout"  # proposed, not stopped
    assert _proposal(calls) == SKIP_WHERE


def test_a_round_recorded_before_the_routes_keeps_the_old_block(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    """Replay: a round output without `declared` comes from older code, so the route it already took stays."""
    _setup(monkeypatch, calls, patched=FIXED, findings=["test_skip_added"], where=SKIP_WHERE, declared=None)
    result = _run()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "test_skip_added")


def test_a_skip_next_to_a_per_test_finding_blocks(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    unfixed = {**FIXED, "t.A::old_api": "skipped"}
    _setup(monkeypatch, calls, patched=unfixed, findings=["test_skip_added"], where=SKIP_WHERE, declared=[])
    result = _run()
    assert result["state"] == "NEEDS_HUMAN"
    assert "test_skip_added" in result["reasons"]


def test_auto_blocks_on_the_skip(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    _setup(
        monkeypatch, calls, patched=FIXED, findings=["test_skip_added"], where=SKIP_WHERE, declared=[], policy="auto"
    )
    result = _run()
    assert (result["state"], result["reasons"]) == ("NEEDS_HUMAN", ["test_skip_added"])


def test_a_declared_removal_goes_to_the_approver_with_its_reason(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    _setup(monkeypatch, calls, patched=REMOVED, findings=[], where=[], declared=DECLARED)
    assert _run()["reason"] == "approval_timeout"
    assert _proposal(calls) == [
        {"code": "test_removed_declared", "path": "t.A::extra", "lines": [], "reason": "v4 dropped extra"}
    ]


def test_a_declared_removal_blocks_under_auto(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    _setup(monkeypatch, calls, patched=REMOVED, findings=[], where=[], declared=DECLARED, policy="auto")
    result = _run()
    assert (result["state"], result["reasons"]) == ("NEEDS_HUMAN", ["test_removed_declared"])


def test_a_declaration_does_not_lift_any_other_block(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    """With a deleted test file the text rule still blocks: the comparison is not clean (it has the removal)."""
    _setup(monkeypatch, calls, patched=REMOVED, findings=["test_file_deleted"], where=[], declared=DECLARED)
    result = _run()
    assert (result["state"], result["reasons"]) == ("NEEDS_HUMAN", ["test_file_deleted"])
    assert not [c for c in calls if c[0] == "proposal"]


def test_without_a_declaration_the_removal_blocks(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    unknown = [{"test_id": "t.A::nope", "reason": "r"}]
    _setup(monkeypatch, calls, patched=REMOVED, findings=[], where=[], declared=unknown)
    result = _run()
    assert result["state"] == "NEEDS_HUMAN"
    assert "test_outcome_regressed" in result["reasons"]
    assert result["declared_unknown"] == ["t.A::nope"]


def test_a_test_the_bump_broke_cannot_be_removed_by_declaration(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    broken = [{"test_id": "t.A::old_api", "reason": "gone"}]
    _setup(monkeypatch, calls, patched=BROKEN_REMOVED, findings=[], where=[], declared=broken)
    result = _run()
    assert (result["state"], result["reasons"]) == ("NEEDS_HUMAN", ["target_test_not_passing"])
    assert not [c for c in calls if c[0] == "proposal"]

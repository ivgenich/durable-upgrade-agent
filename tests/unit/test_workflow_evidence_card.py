"""The workflow hands the proposal step an evidence card built from the run's recorded step outputs (every step
stubbed: no DBOS, Docker, GitHub or database)."""

from typing import Any

import pytest

from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from tests.unit.test_handover_wiring import _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

WHERE = [{"code": "expected_value_changed", "path": "tests/test_v.py", "lines": [3, 9]}]


def test_the_card_reads_the_recorded_runs_and_gates(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": ["expected_value_changed"], "where": WHERE})
    recorded = {
        "base": {"exit_code": 0, "duration_s": 3.25},
        "head": {"exit_code": 1, "duration_s": 4.5},
        "patched": {"exit_code": 0, "duration_s": 5.75},
    }
    stub = s.verify_check_step

    def check(key: str, *a: Any) -> dict[str, Any]:
        return {**stub(key, *a), **recorded[key.rsplit(":", 1)[1]]}

    monkeypatch.setattr(s, "verify_check_step", check)
    cards: list[list[dict[str, str]]] = []

    def post(*_a: Any, card: list[dict[str, str]] | None = None) -> int:
        cards.append(card or [])
        return 41

    monkeypatch.setattr(s, "post_proposal_step", post)
    monkeypatch.setattr(wf, "wait_for", lambda *a, **k: None)  # approval_timeout
    assert _run()["reason"] == "approval_timeout"
    [card] = cards
    details = {r["check"]: (r["state"], r["detail"]) for r in card}
    assert details["Tests pass on the base branch"] == ("PASSED", "exit code 0, 3.2 s")
    assert details["Tests fail on the PR head (something to fix)"] == ("PASSED", "exit code 1, 4.5 s")
    assert details["Tests pass on the PR head with the patch"] == ("PASSED", "exit code 0, 5.8 s")
    gates = details["Patch integrity, scope and risk rules"]
    assert gates == ("FAILED", "1 findings: `expected_value_changed` (warning above)")
    assert details["Approval names this patch hash"][0] == "NOT RUN"

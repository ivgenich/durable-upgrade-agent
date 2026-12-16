"""A bench run keeps the npm per-test gate for its final check when an agent's check gave no report (Docker, $0).

The bench runs every check of a case under one run id. Only the opening check (no edits) may switch the run to
plain `npm test`; an agent's check without a report must not, or a test the patch deletes would go unflagged.
And a final check without a report means the gate did not run (None), not that it ran and found nothing.
"""

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from ddra.bench import agents
from ddra.bench.ablation import gate_map
from ddra.bench.cases import list_cases
from ddra.bench.run import run_case
from ddra.core.images import NODE_IMAGE
from ddra.sandbox import checks
from ddra.sandbox.check_result import CheckResult
from tests.helpers import require_docker

ROOT = Path(__file__).parents[2]


def _case() -> Any:
    return next(c for c in list_cases(ROOT / "benchmarks" / "synthetic") if c.case_id == "array_to_iterator")


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_report_on: int) -> tuple[Any, dict[int, CheckResult]]:
    """The reference fix, with one check by the agent in between; check `no_report_on` gives no report."""
    real = checks._guarded_check
    guarded: dict[int, CheckResult] = {}

    def fake(*args: Any) -> CheckResult:
        done = real(*args)
        no = args[3]
        if no == no_report_on:
            done = dataclasses.replace(done, outcomes=None)
        guarded[no] = done
        return done

    monkeypatch.setattr(checks, "_guarded_check", fake)

    def agent(case: Any, tree: Any, run_check: Any, _failure: str) -> Any:
        run_check()  # the agent's own check: no report when no_report_on == 2
        return agents.scripted(case, tree, "reference")

    record = run_case(
        _case(), agent, provider="mock", model="reference", effort="none", pricing_version="none",
        image=NODE_IMAGE, work=tmp_path,
    )  # fmt: skip
    return record, guarded


def test_an_agent_check_without_a_report_leaves_the_final_check_guarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    require_docker()
    record, guarded = _run(tmp_path, monkeypatch, no_report_on=2)
    assert sorted(guarded) == [1, 2, 3, 4]  # before, the agent's check, after, hidden: all tried for a report
    assert guarded[3].outcomes is not None
    assert record.findings_by_gate[gate_map.TEST_OUTCOMES] == []  # ran, found nothing
    assert record.gates_passed


def test_a_final_check_without_a_report_means_the_gate_did_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    require_docker()
    record, guarded = _run(tmp_path, monkeypatch, no_report_on=3)
    assert guarded[3].outcomes is None
    assert record.findings_by_gate[gate_map.TEST_OUTCOMES] is None

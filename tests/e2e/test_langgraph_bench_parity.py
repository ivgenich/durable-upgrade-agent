"""Milestone 14 on the synthetic suite (Docker, $0): a scripted model that applies each case's reference fix through
the real tools (edit_file, run_tests), run once through the native loop and once through the LangGraph loop. Both
must produce the same run record: outcome, gates, hidden grade, patch, refused edits, call counts and usage."""

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langgraph")

from ddra.agent.budget import Budget
from ddra.agent.langgraph_loop import run_round_langgraph
from ddra.agent.loop import run_round
from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.provider import Turn, Usage
from ddra.bench.agents import AgentReport
from ddra.bench.cases import Case, list_cases
from ddra.bench.run import run_case
from ddra.core.images import NODE_IMAGE
from ddra.sandbox.canonical_tree import CanonicalTree
from tests.helpers import require_docker

ROOT = Path(__file__).parents[2]
LOOPS = {"native": run_round, "langgraph": run_round_langgraph}
# Fields that differ between any two runs of the same case.
VOLATILE = {"run_id", "started_at", "model"}


def _reference_script(case: Case, tree: CanonicalTree) -> list[Turn]:
    edits = [
        ("edit_file", {"path": p, "old_string": tree.read(p).content.decode(), "new_string": text})
        for p, text in (case.reference or {}).items()
    ]
    return [tool_turn(*edits), tool_turn(("run_tests", {})), final_turn("applied the reference fix")]


def _agent(loop_name: str) -> Any:
    def agent(case: Case, tree: CanonicalTree, run_check: Any, failure: str) -> AgentReport:
        mock = MockProvider(_reference_script(case, tree))
        usage = Usage()

        def call_model(_n: int, messages: list[dict[str, Any]]) -> Turn:
            nonlocal usage
            turn = mock.complete(system="", tools=[], messages=messages)
            usage = Usage(usage.input_tokens + turn.usage.input_tokens, usage.output_tokens + turn.usage.output_tokens)
            return turn

        budget = Budget(max_usd=1.0, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=0.4)
        result = LOOPS[loop_name](
            first_message=f"fix {case.package} {failure[-200:]}",
            tree=tree,
            call_model=call_model,
            run_check=run_check,
            budget=budget,
            cost_of=lambda _t: 0.001,
        )
        return AgentReport(
            outcome=result.outcome,
            llm_calls=budget.llm_calls,
            tool_calls=budget.tool_calls,
            usd=budget.spent_usd,
            usage=usage,
            reasons=[f"agent_{result.outcome}"] if result.outcome != "done" else [],
            refused_edits=list(result.refused_edits),
        )

    return agent


def test_synthetic_suite_same_records_on_both_loops(tmp_path: Path) -> None:
    require_docker()
    runs: dict[str, dict[str, dict[str, Any]]] = {}
    for name in LOOPS:
        runs[name] = {}
        for case in list_cases(ROOT / "benchmarks" / "synthetic"):
            record = run_case(
                case,
                _agent(name),
                provider="mock",
                model=name,
                effort="none",
                pricing_version="none",
                image=NODE_IMAGE,
                work=tmp_path / name,
            )
            runs[name][case.case_id] = record.model_dump(mode="json", exclude=VOLATILE)
    assert runs["langgraph"] == runs["native"]
    gated = {c for c, r in runs["native"].items() if r["gates_passed"]}
    # The five repair cases pass every gate; needs_package_json is stopped by its refused package.json edit.
    assert len(gated) == 5
    assert runs["native"]["needs_package_json"]["refused_edits"] == ["package.json"]
    assert all(r["hidden_tests_pass"] for c, r in runs["native"].items() if c in gated)

from pathlib import Path
from typing import Any

import pytest

from ddra.agent.budget import Budget, BudgetExceededError
from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.pricing import PriceTable
from ddra.agent.provider import Usage

PRICES = PriceTable.load(Path(__file__).parents[2] / "pricing" / "anthropic-2026-12-13.json")


def test_cost_matches_the_spike_call() -> None:
    # Spike C, v8r call 1: 4 in, 75 out, 1732 cache write on claude-sonnet-5-5 -> $0.00509
    usd = PRICES.cost_usd("claude-sonnet-5-5", Usage(4, 75, 0, 1732))
    assert usd == pytest.approx(0.00509, abs=1e-5)


def test_unknown_model_has_no_price() -> None:
    with pytest.raises(KeyError):
        PRICES.cost_usd("claude-unknown", Usage())


def test_budget_refuses_a_call_that_could_pass_the_cap() -> None:
    b = Budget(max_usd=1.0, max_llm_calls=10, max_tool_calls=10, worst_case_call_usd=0.4)
    b.reserve_llm_call()
    b.charge(0.7)
    with pytest.raises(BudgetExceededError):
        b.reserve_llm_call()


def test_budget_counts_calls() -> None:
    b = Budget(max_usd=10, max_llm_calls=2, max_tool_calls=1, worst_case_call_usd=0.1)
    b.reserve_llm_call()
    b.reserve_llm_call()
    with pytest.raises(BudgetExceededError):
        b.reserve_llm_call()
    b.reserve_tool_call()
    with pytest.raises(BudgetExceededError):
        b.reserve_tool_call()


def test_mock_provider_replays_and_refuses_extra_calls() -> None:
    mock = MockProvider([tool_turn(("run_tests", {})), final_turn("done")])
    one: list[dict[str, Any]] = [{"role": "user", "content": "go"}]
    two: list[dict[str, Any]] = [*one, {"role": "assistant", "content": []}, {"role": "user", "content": []}]
    three: list[dict[str, Any]] = [*two, {"role": "assistant", "content": []}]
    assert mock.complete(system="", tools=[], messages=one).tool_calls[0].name == "run_tests"
    assert mock.complete(system="", tools=[], messages=two).text == "done"
    with pytest.raises(AssertionError):
        mock.complete(system="", tools=[], messages=three)

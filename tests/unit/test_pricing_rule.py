"""Item: an unpriced model must never cost $0. The same rule prices the workflow and the benchmark."""

from pathlib import Path

import pytest

from ddra.agent.budget import Budget, BudgetExceededError
from ddra.agent.pricing import PriceTable, UnpricedModelError
from ddra.agent.provider import Turn, Usage

PRICES = PriceTable.load(Path(__file__).parents[2] / "pricing" / "anthropic-2026-12-13.json")
USAGE = Usage(1000, 1000)


def _turn(model: str) -> Turn:
    return Turn("end_turn", [], usage=USAGE, model=model)


def test_reply_model_is_priced_when_known() -> None:
    expected = PRICES.cost_usd("claude-haiku-5-5", USAGE)
    assert PRICES.turn_cost(_turn("claude-haiku-5-5"), requested="claude-opus-5-5") == expected


def test_unknown_reply_model_is_priced_by_the_requested_model() -> None:
    expected = PRICES.cost_usd("claude-sonnet-5-5", USAGE)
    assert expected > 0
    assert PRICES.turn_cost(_turn("claude-sonnet-5-5-20261201"), requested="claude-sonnet-5-5") == expected


def test_neither_model_known_raises_instead_of_costing_zero() -> None:
    with pytest.raises(UnpricedModelError):
        PRICES.turn_cost(_turn("claude-new"), requested="claude-newer")
    with pytest.raises(UnpricedModelError):
        PRICES.turn_cost(_turn("claude-new"), requested=None)


def test_only_the_scripted_model_with_no_real_request_is_free() -> None:
    assert PRICES.turn_cost(_turn("mock"), requested=None) == 0.0
    # a real model was requested: a reply calling itself "mock" is still billed as the requested model
    assert PRICES.turn_cost(_turn("mock"), requested="claude-sonnet-5-5") > 0


def test_a_stopped_budget_refuses_every_further_call() -> None:
    b = Budget(max_usd=10, max_llm_calls=10, max_tool_calls=10, worst_case_call_usd=0.1)
    b.stop("no price for model 'x'")
    with pytest.raises(BudgetExceededError, match="no price"):
        b.reserve_llm_call()
    with pytest.raises(BudgetExceededError, match="no price"):
        b.reserve_tool_call()

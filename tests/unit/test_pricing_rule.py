"""Item: an unpriced model must never cost $0. The same rule prices the workflow and the benchmark."""

import pytest

from ddra.agent.budget import Budget, BudgetExceededError
from ddra.agent.pricing import PriceTable, UnpricedModelError
from ddra.agent.provider import Turn, Usage
from tests.helpers import PRICE_FILE

PRICES = PriceTable.load(PRICE_FILE)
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


def test_the_worst_case_with_opus_covers_max_output_plus_the_counted_input() -> None:
    """F9: derived from the price file, the model, max_tokens and the input count, never a constant."""
    from ddra.pricing import load_prices
    from ddra.workflows.reserve_steps import input_bound, worst_case_usd

    prices = load_prices()
    opus = prices.models["claude-opus-5-5"]
    reserved = worst_case_usd(prices, "claude-opus-5-5", counted_input=100_000, max_tokens=16_000)
    max_output = 16_000 * opus["output"] / 1e6  # $0.32
    input_as_cache_write = 100_000 * opus["input"] * 1.25 / 1e6  # $0.50
    assert reserved >= max_output + input_as_cache_write
    assert reserved == pytest.approx((input_bound(100_000) * opus["input"] * 1.25 + 16_000 * opus["output"]) / 1e6)
    # any real reply within those token counts costs no more than the reservation
    usage = Usage(input_tokens=1_000, output_tokens=16_000, cache_read_tokens=50_000, cache_write_tokens=49_000)
    assert prices.cost_usd("claude-opus-5-5", usage) <= reserved
    assert reserved > 0.4  # the old constant did not cover one opus call


def test_a_long_haiku_prompt_is_priced_on_its_long_card() -> None:
    short = PRICES.cost_usd("claude-haiku-5-5", Usage(100_000, 1_000_000))
    assert short == pytest.approx((100_000 * 0.1 + 1_000_000 * 0.5) / 1e6)
    long = PRICES.cost_usd("claude-haiku-5-5", Usage(60_000, 1_000_000, cache_read_tokens=40_001))
    assert long == pytest.approx((60_000 * 0.5 + 1_000_000 * 2.5 + 40_001 * 0.05) / 1e6)
    worst = PRICES.worst_case_usd("claude-haiku-5-5", input_tokens=200_000, max_output_tokens=1_000)
    assert worst == pytest.approx((200_000 * 0.5 * 1.25 + 1_000 * 2.5) / 1e6)


def test_models_without_a_long_card_keep_one_price() -> None:
    small = PRICES.cost_usd("claude-sonnet-5-5", Usage(1_000_000, 0)) / 1_000_000
    big = PRICES.cost_usd("claude-sonnet-5-5", Usage(2_000_000, 0)) / 2_000_000
    assert small == pytest.approx(big)


def test_the_price_file_of_older_records_stays_and_sonnet_keeps_its_price() -> None:
    """Records name the price file they were counted with, so an old file is never edited or removed."""
    from ddra.pricing import load_prices

    old, now = load_prices("anthropic-2026-12-13.json"), load_prices()
    assert {m: now.models[m] for m in old.models} == old.models
    assert now.models["claude-sonnet-5-6"] == now.models["claude-sonnet-5-5"]

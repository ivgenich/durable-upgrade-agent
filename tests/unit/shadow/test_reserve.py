"""Shadow calls reserve their derived worst case, not the benchmarks' fixed $0.40, so a call starts only if what it
can cost fits under the case cap."""

from typing import Any

import pytest

from ddra.agent.anthropic_provider import AnthropicProvider, local_estimate
from ddra.agent.budget import FIXED_CALL_USD, Budget, BudgetExceededError
from ddra.agent.provider import Usage
from ddra.pricing import load_prices
from ddra.shadow import reserve
from ddra.workflows.reserve_steps import input_bound

MODEL = "claude-sonnet-5-5"


class Counting(AnthropicProvider):
    """The real provider's arithmetic (attempts, max_tokens, timeout charge) with the API's count faked."""

    def __init__(self, request_tokens: int | None) -> None:
        super().__init__(client=None, model=MODEL)  # type: ignore[arg-type]
        self.request_tokens = request_tokens

    def count_input_tokens(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> int:
        if self.request_tokens is None:
            raise ConnectionError("count endpoint down")
        return self.per_call_input(self.request_tokens)


MESSAGES = [{"role": "user", "content": "x" * 3000}]


def test_the_reservation_is_the_derived_worst_case() -> None:
    prices = load_prices()
    provider = Counting(20_000)
    got = reserve.derived(provider, prices)("sys", [], MESSAGES)
    counted = provider.per_call_input(20_000)  # both attempts of the refusal fallback
    want = prices.worst_case_usd(MODEL, input_tokens=input_bound(counted), max_output_tokens=provider.max_tokens)
    assert got == pytest.approx(want)
    assert got > FIXED_CALL_USD  # one real call can cost more than the benchmarks' fixed reservation


def test_a_failed_count_reserves_from_the_local_estimate_per_attempt() -> None:
    provider = Counting(None)
    assert reserve.counted_input(provider, "sys", [], MESSAGES) == provider.per_call_input(
        local_estimate("sys", [], MESSAGES)
    )


def test_a_call_whose_worst_case_does_not_fit_does_not_start() -> None:
    worst = reserve.derived(Counting(20_000), load_prices())("sys", [], MESSAGES)
    budget = Budget(max_usd=0.5, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=FIXED_CALL_USD)
    budget.charge(0.5 - worst + 0.01)
    with pytest.raises(BudgetExceededError):
        budget.reserve_llm_call(worst)


def test_a_timed_out_call_is_charged_its_reservation_with_no_sdk_retries() -> None:
    class Client:
        max_retries = 0

    prices = load_prices()
    provider = Counting(20_000)
    provider.client = Client()  # type: ignore[assignment]
    reserved = reserve.derived(provider, prices)("sys", [], MESSAGES)
    charged: Usage = provider.timeout_worst_case(system="sys", tools=[], messages=MESSAGES)
    assert prices.cost_usd(MODEL, charged) == pytest.approx(reserved)

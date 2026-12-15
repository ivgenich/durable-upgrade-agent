"""R3-08: a call the client gave up on may still be billed. It is charged at its reserved worst case, never $0,
and it is not retried, so a slow API costs at most the one call the round reserved. A fake client; no API call."""

from typing import Any, cast

import anthropic
import httpx
import pytest

from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.agent.budget import Budget
from ddra.agent.loop import run_round
from ddra.agent.pricing import PriceTable
from ddra.agent.provider import TIMEOUT_TEXT
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.workflows import model_retry, reserve_steps
from tests.helpers import PRICE_FILE

PRICES = PriceTable.load(PRICE_FILE)
MESSAGES = [{"role": "user", "content": "x" * 3_000}]


class _Slow:
    """messages.create always times out; messages.count_tokens answers (or fails)."""

    def __init__(self, counted: int | None) -> None:
        self.creates = 0
        self.counts = 0
        self.counted = counted
        self.messages = self
        self.beta = self

    def create(self, **_: Any) -> Any:
        self.creates += 1
        raise anthropic.APITimeoutError(
            request=cast(Any, httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
        )

    def count_tokens(self, **_: Any) -> Any:
        self.counts += 1
        if self.counted is None:
            raise anthropic.APIConnectionError(
                request=cast(Any, httpx.Request("POST", "https://api.anthropic.com/v1/x"))
            )
        return type("R", (), {"input_tokens": self.counted})()


class _Client:
    def __init__(self, slow: _Slow, max_retries: int = 0) -> None:
        self.beta = slow
        self.messages = slow
        self.max_retries = max_retries


def _provider(counted: int | None, max_retries: int = 0) -> tuple[AnthropicProvider, _Slow]:
    slow = _Slow(counted)
    return AnthropicProvider(_Client(slow, max_retries), model="claude-sonnet-5-5"), slow  # type: ignore[arg-type]


def test_a_timeout_is_charged_exactly_what_the_reservation_held() -> None:
    provider, slow = _provider(counted=40_000)
    provider.count_input_tokens(system="s", tools=[], messages=MESSAGES)  # what reserve_call_step does first
    turn = provider.complete(system="s", tools=[], messages=MESSAGES)
    assert (turn.stop_reason, turn.text, turn.model) == ("other", TIMEOUT_TEXT, "claude-sonnet-5-5")
    reserved = reserve_steps.worst_case_usd(PRICES, "claude-sonnet-5-5", counted_input=40_000, max_tokens=16_000)
    assert PRICES.turn_cost(turn, requested="claude-sonnet-5-5") == pytest.approx(reserved)
    assert reserved > 0
    assert slow.counts == 1  # the reservation's count was reused, not asked again


def test_the_step_retry_does_not_repeat_a_timed_out_call() -> None:
    provider, slow = _provider(counted=1_000)
    sleeps: list[float] = []
    turn = model_retry.call_with_retry(
        lambda: provider.complete(system="s", tools=[], messages=MESSAGES), sleep=sleeps.append
    )
    assert slow.creates == 1
    assert sleeps == []
    assert turn.stop_reason == "other"


def test_without_a_count_the_reservations_local_estimate_bounds_it_never_zero() -> None:
    provider, slow = _provider(counted=None)  # the count endpoint is down too
    turn = provider.complete(system="s", tools=[], messages=MESSAGES)
    assert slow.counts == 1
    assert turn.usage.cache_write_tokens >= 1_000 + 1_000  # 3,000 characters at 3 per token, plus the slack
    assert turn.usage.output_tokens == 16_000
    assert PRICES.turn_cost(turn, requested="claude-sonnet-5-5") > 0


def test_each_sdk_retry_is_charged_too() -> None:
    once, _ = _provider(counted=5_000)
    thrice, _ = _provider(counted=5_000, max_retries=2)  # the benchmarks' client: the SDK tried 3 times
    one = PRICES.turn_cost(once.complete(system="s", tools=[], messages=MESSAGES), requested="claude-sonnet-5-5")
    three = PRICES.turn_cost(thrice.complete(system="s", tools=[], messages=MESSAGES), requested="claude-sonnet-5-5")
    assert three == pytest.approx(3 * one)


def _no_check() -> Any:
    raise AssertionError("the round runs no check")


def test_the_round_ends_charged_within_the_run_cap() -> None:
    provider, slow = _provider(counted=20_000)
    reserved = reserve_steps.worst_case_usd(PRICES, "claude-sonnet-5-5", counted_input=20_000, max_tokens=16_000)
    budget = Budget(max_usd=reserved * 1.5, max_llm_calls=25, max_tool_calls=50, worst_case_call_usd=reserved)

    def call(_turn_no: int, messages: list[dict[str, Any]]) -> Any:
        provider.count_input_tokens(system="s", tools=[], messages=messages)
        return provider.complete(system="s", tools=[], messages=messages)

    result = run_round(
        first_message="fix it",
        tree=CanonicalTree({}, {}),
        call_model=call,
        run_check=_no_check,
        budget=budget,
        cost_of=lambda t: PRICES.turn_cost(t, requested="claude-sonnet-5-5"),
        reserve_usd=lambda _m: reserved,
    )
    assert result.outcome == "error"
    assert TIMEOUT_TEXT in result.final_text
    assert slow.creates == 1
    assert budget.spent_usd == pytest.approx(reserved)
    assert budget.spent_usd <= budget.max_usd

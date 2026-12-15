"""R3-07 / R3-08: what one call can bill is reserved before it is made, the refusal fallback's second attempt
included, and a call the client gave up on is charged at that reservation, never $0. The round then reserves again
and tries once more; a second timeout ends it. A fake client; no API call."""

from typing import Any, cast

import anthropic
import httpx
import pytest

from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.agent.budget import Budget
from ddra.agent.loop import run_round
from ddra.agent.mock_provider import final_turn
from ddra.agent.pricing import PriceTable
from ddra.agent.provider import TIMEOUT_RETRY_TEXT, TIMEOUT_TEXT, Turn, Usage
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.workflows import model_retry, reserve_steps
from tests.helpers import PRICE_FILE

PRICES = PriceTable.load(PRICE_FILE)
MODEL = "claude-sonnet-5-5"
MESSAGES = [{"role": "user", "content": "x" * 3_000}]


class _Slow:
    """messages.create times out the first `timeouts` times, then answers; count_tokens answers (or fails)."""

    def __init__(self, counted: int | None, timeouts: int = 10**6) -> None:
        self.creates: list[dict[str, Any]] = []
        self.counts = 0
        self.counted = counted
        self.timeouts = timeouts
        self.messages = self
        self.beta = self

    def create(self, **kwargs: Any) -> Any:
        self.creates.append(kwargs)
        if len(self.creates) <= self.timeouts:
            raise anthropic.APITimeoutError(request=cast(Any, httpx.Request("POST", "https://api.anthropic.com/v1/m")))
        raise AssertionError("not reached: the round uses a scripted reply after the timeouts")

    def count_tokens(self, **_: Any) -> Any:
        self.counts += 1
        if self.counted is None:
            raise anthropic.APIConnectionError(request=cast(Any, httpx.Request("POST", "https://api.anthropic.com/x")))
        return type("R", (), {"input_tokens": self.counted})()


class _Client:
    def __init__(self, slow: _Slow, max_retries: int = 0) -> None:
        self.beta = slow
        self.messages = slow
        self.max_retries = max_retries


def _provider(counted: int | None, *, max_retries: int = 0, fallback: bool = True) -> tuple[AnthropicProvider, _Slow]:
    slow = _Slow(counted)
    provider = AnthropicProvider(cast(Any, _Client(slow, max_retries)), model=MODEL, fallback=fallback)
    return provider, slow


def _reservation(provider: AnthropicProvider, messages: list[dict[str, Any]] = MESSAGES) -> float:
    """What reserve_call_step reserves for this provider and request."""
    counted = provider.count_input_tokens(system="s", tools=[], messages=messages)
    return reserve_steps.worst_case_usd(PRICES, MODEL, counted_input=counted, max_tokens=provider.max_tokens)


def test_the_reservation_covers_a_declined_attempt_and_the_fallback() -> None:
    """R3-07: a reply declined part-way is billed, then the fallback's full reply. The reservation holds both."""
    with_fallback, _ = _provider(counted=40_000)
    without, _ = _provider(counted=40_000, fallback=False)
    one_attempt = Usage(cache_write_tokens=reserve_steps.input_bound(40_000), output_tokens=16_000)
    two_attempts = Usage(cache_write_tokens=2 * one_attempt.cache_write_tokens, output_tokens=2 * 16_000)
    assert _reservation(with_fallback) >= PRICES.cost_usd(MODEL, two_attempts)
    assert _reservation(without) == pytest.approx(PRICES.cost_usd(MODEL, one_attempt))
    assert (with_fallback.max_tokens, without.max_tokens) == (32_000, 16_000)


def test_the_reply_limit_sent_is_one_attempts_and_the_beta_only_with_fallback() -> None:
    for fallback in (True, False):
        provider, slow = _provider(counted=10, fallback=fallback)
        provider.complete(system="s", tools=[], messages=MESSAGES)
        assert slow.creates[0]["max_tokens"] == 16_000
        assert ("betas" in slow.creates[0]) is fallback


def test_a_timeout_is_charged_exactly_what_the_reservation_held() -> None:
    provider, slow = _provider(counted=40_000)
    reserved = _reservation(provider)  # what reserve_call_step does first
    turn = provider.complete(system="s", tools=[], messages=MESSAGES)
    assert (turn.stop_reason, turn.text, turn.model) == ("other", TIMEOUT_TEXT, MODEL)
    assert PRICES.turn_cost(turn, requested=MODEL) == pytest.approx(reserved)
    assert reserved > 0
    assert slow.counts == 1  # the reservation's count was reused, not asked again


def test_the_step_retry_does_not_repeat_a_timed_out_call() -> None:
    provider, slow = _provider(counted=1_000)
    sleeps: list[float] = []
    turn = model_retry.call_with_retry(
        lambda: provider.complete(system="s", tools=[], messages=MESSAGES), sleep=sleeps.append
    )
    assert len(slow.creates) == 1
    assert sleeps == []
    assert turn.stop_reason == "other"


def test_without_a_count_the_local_estimate_bounds_it_never_zero() -> None:
    provider, slow = _provider(counted=None)  # the count endpoint is down too
    turn = provider.complete(system="s", tools=[], messages=MESSAGES)
    assert slow.counts == 1
    assert turn.usage.cache_write_tokens >= 2 * 1_000 + 1_000  # 3,000 characters at 3 per token, both attempts
    assert turn.usage.output_tokens == 32_000
    assert PRICES.turn_cost(turn, requested=MODEL) > 0


def test_each_sdk_retry_is_charged_too() -> None:
    once, _ = _provider(counted=5_000)
    thrice, _ = _provider(counted=5_000, max_retries=2)  # the benchmarks' client: the SDK tried 3 times
    one = PRICES.turn_cost(once.complete(system="s", tools=[], messages=MESSAGES), requested=MODEL)
    three = PRICES.turn_cost(thrice.complete(system="s", tools=[], messages=MESSAGES), requested=MODEL)
    assert three == pytest.approx(3 * one)


def _no_check() -> Any:
    raise AssertionError("the round runs no check")


def _round(provider: AnthropicProvider, budget: Budget, after: list[Turn]) -> tuple[Any, list[float]]:
    """A round whose model times out (the fake client) until `after` holds scripted replies to give instead."""
    reserved: list[float] = []
    calls = {"n": 0}

    def reserve(messages: list[dict[str, Any]]) -> float:
        reserved.append(_reservation(provider, messages))
        return reserved[-1]

    def call(_turn_no: int, messages: list[dict[str, Any]]) -> Turn:
        calls["n"] += 1
        if calls["n"] > 1 and after:
            return after.pop(0)
        return provider.complete(system="s", tools=[], messages=messages)

    result = run_round(
        first_message="fix it",
        tree=CanonicalTree({}, {}),
        call_model=call,
        run_check=_no_check,
        budget=budget,
        cost_of=lambda t: PRICES.turn_cost(t, requested=MODEL) if t.model else 0.0,
        reserve_usd=reserve,
    )
    return result, reserved


def test_one_timeout_is_charged_then_the_round_reserves_again_and_goes_on() -> None:
    provider, slow = _provider(counted=20_000)
    budget = Budget(max_usd=2.0, max_llm_calls=25, max_tool_calls=50, worst_case_call_usd=0.0)
    result, reserved = _round(provider, budget, [final_turn("done")])
    assert result.outcome == "done"
    assert len(slow.creates) == 1
    assert len(reserved) == 2  # the retry was reserved like any call
    assert reserved[0] <= budget.spent_usd < reserved[0] + 0.01  # the timeout at its reservation, the reply is tiny


def test_a_second_timeout_ends_the_round_within_the_cap() -> None:
    provider, slow = _provider(counted=20_000)
    budget = Budget(max_usd=2.0, max_llm_calls=25, max_tool_calls=50, worst_case_call_usd=0.0)
    result, reserved = _round(provider, budget, [])
    assert result.outcome == "error"
    assert "timed out again" in result.final_text
    assert len(slow.creates) == 2
    assert budget.spent_usd == pytest.approx(sum(reserved))
    assert budget.spent_usd <= budget.max_usd


def test_no_retry_when_the_cap_has_no_room_for_it() -> None:
    provider, slow = _provider(counted=20_000)
    one = _reservation(provider)
    budget = Budget(max_usd=one * 1.5, max_llm_calls=25, max_tool_calls=50, worst_case_call_usd=0.0)
    result, _ = _round(provider, budget, [])
    assert result.outcome == "budget"
    assert len(slow.creates) == 1
    assert budget.spent_usd == pytest.approx(one)
    assert budget.spent_usd <= budget.max_usd


def test_the_model_is_told_why_it_is_asked_again() -> None:
    provider, _ = _provider(counted=20_000)
    budget = Budget(max_usd=2.0, max_llm_calls=25, max_tool_calls=50, worst_case_call_usd=0.0)
    seen: list[list[dict[str, Any]]] = []
    original = provider.complete

    def spy(**kwargs: Any) -> Turn:
        seen.append(list(kwargs["messages"]))
        return original(**kwargs)

    provider.complete = spy  # type: ignore[method-assign]
    _round(provider, budget, [])
    assert seen[1][-2:] == [
        {"role": "assistant", "content": [{"type": "text", "text": TIMEOUT_TEXT}]},
        {"role": "user", "content": TIMEOUT_RETRY_TEXT},
    ]

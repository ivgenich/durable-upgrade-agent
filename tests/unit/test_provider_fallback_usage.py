"""R3-07: a turn the server-side fallback answered is charged for every attempt `usage.iterations` lists, the
declined one included, so the usage row and the run's cap both count it. A fake client; no API call."""

from typing import Any

from anthropic.types.beta import BetaUsage

from ddra.agent.anthropic_provider import AnthropicProvider, billed_usage
from ddra.agent.pricing import PriceTable
from ddra.agent.provider import Usage
from tests.helpers import PRICE_FILE


def _usage(**extra: Any) -> BetaUsage:
    return BetaUsage.model_validate(
        {"input_tokens": 1_000, "output_tokens": 200, "cache_read_input_tokens": 50, "cache_creation_input_tokens": 0}
        | extra
    )


DECLINED = {
    "type": "message",
    "model": "claude-sonnet-5-5",
    "input_tokens": 1_000,
    "output_tokens": 900,
    "cache_read_input_tokens": 50,
    "cache_creation_input_tokens": 0,
}
SERVED = {
    "type": "fallback_message",
    "model": "claude-sonnet-5",
    "input_tokens": 1_000,
    "output_tokens": 200,
    "cache_read_input_tokens": 50,
    "cache_creation_input_tokens": 0,
}


def test_without_iterations_the_top_level_usage_is_the_call() -> None:
    assert billed_usage(_usage()) == Usage(1_000, 200, 50, 0)


def test_a_declined_attempt_is_added_to_the_one_that_answered() -> None:
    assert billed_usage(_usage(iterations=[DECLINED, SERVED])) == Usage(2_000, 1_100, 100, 0)


def test_a_compaction_entry_is_not_a_billed_attempt_here() -> None:
    compaction = {
        "type": "compaction",
        "input_tokens": 99_999,
        "output_tokens": 99_999,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    }
    assert billed_usage(_usage(iterations=[compaction])) == Usage(1_000, 200, 50, 0)


def test_the_sum_is_never_below_the_top_level_figure() -> None:
    small = DECLINED | {"type": "message", "input_tokens": 10, "output_tokens": 1}
    assert billed_usage(_usage(iterations=[small])) == Usage(1_000, 200, 50, 0)


class _Message:
    def __init__(self, usage: BetaUsage) -> None:
        self.content: list[Any] = []
        self.stop_reason = "end_turn"
        self.model = "claude-sonnet-5"
        self.usage = usage
        self._request_id = "req_1"


class _Beta:
    def __init__(self, usage: BetaUsage) -> None:
        self.messages = self
        self.usage = usage

    def create(self, **_: Any) -> _Message:
        return _Message(self.usage)


class _Client:
    def __init__(self, usage: BetaUsage) -> None:
        self.beta = _Beta(usage)


def test_the_turn_and_its_price_include_the_declined_attempt() -> None:
    provider = AnthropicProvider(_Client(_usage(iterations=[DECLINED, SERVED])))  # type: ignore[arg-type]
    turn = provider.complete(system="s", tools=[], messages=[{"role": "user", "content": "x"}])
    assert turn.usage == Usage(2_000, 1_100, 100, 0)
    prices = PriceTable.load(PRICE_FILE)
    only_served = prices.cost_usd("claude-sonnet-5-5", Usage(1_000, 200, 50, 0))
    # claude-sonnet-5 has no price row: the requested model's row prices both attempts.
    assert prices.turn_cost(turn, requested="claude-sonnet-5-5") > only_served

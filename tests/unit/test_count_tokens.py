"""count_tokens: the plain endpoint with no betas, and a failed count never fails the run (F9)."""

from pathlib import Path
from typing import Any

import pytest

from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.agent.mock_provider import MockProvider
from ddra.pricing import load_prices
from ddra.workflows import reserve_steps, runtime


class _Counts:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    def count_tokens(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return type("R", (), {"input_tokens": 42})()


class _Client:
    def __init__(self) -> None:
        self.messages = _Counts()


def test_the_count_sends_no_beta() -> None:
    client = _Client()
    provider = AnthropicProvider(client, model="claude-sonnet-5-5", fallback=False)  # type: ignore[arg-type]
    assert provider.count_input_tokens(system="s", tools=[], messages=[{"role": "user", "content": "x"}]) == 42
    both = AnthropicProvider(client, model="claude-sonnet-5-5")  # type: ignore[arg-type]
    # With the refusal fallback a call can bill two attempts: twice the input, plus one more slack.
    assert both.count_input_tokens(system="s", tools=[], messages=[{"role": "user", "content": "x"}]) == 2 * 42 + 1_000
    assert "betas" not in client.messages.kwargs
    assert client.messages.kwargs["model"] == "claude-sonnet-5-5"


class _Broken:
    model = "claude-sonnet-5-5"
    max_tokens = 16_000

    def count_input_tokens(self, **_: Any) -> int:
        raise RuntimeError("400: unsupported beta")

    def complete(self, **_: Any) -> Any:
        raise AssertionError


def test_a_failed_count_reserves_from_the_local_estimate(tmp_path: Path) -> None:
    runtime.configure(runtime.Runtime(_Broken(), load_prices(), "postgresql://unused", work_dir=tmp_path))
    messages = [{"role": "user", "content": "x" * 30_000}]
    step = reserve_steps.reserve_call_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    out = step(messages, "run", "run:1:1", 100.0)
    tokens = reserve_steps.local_estimate(messages)
    assert tokens >= 10_000  # 30k characters at 3 per token, plus the system prompt and tools
    expected = reserve_steps.worst_case_usd(load_prices(), "claude-sonnet-5-5", counted_input=tokens, max_tokens=16_000)
    assert out["usd"] == pytest.approx(expected)
    assert out["allowed"] is True


def test_a_failed_count_reserves_the_input_of_every_attempt(tmp_path: Path) -> None:
    provider = AnthropicProvider(object(), model="claude-sonnet-5-5")  # type: ignore[arg-type]  # no count possible
    runtime.configure(runtime.Runtime(provider, load_prices(), "postgresql://unused", work_dir=tmp_path))
    messages = [{"role": "user", "content": "x" * 300_000}]
    step = reserve_steps.reserve_call_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    out = step(messages, "run", "run:1:1", 100.0)
    counted = provider.per_call_input(reserve_steps.local_estimate(messages))
    assert counted > 2 * reserve_steps.local_estimate(messages)
    expected = reserve_steps.worst_case_usd(
        load_prices(), "claude-sonnet-5-5", counted_input=counted, max_tokens=provider.max_tokens
    )
    assert out["usd"] == pytest.approx(expected)
    assert out["attempts"] == 2


def test_the_scripted_model_reserves_nothing(tmp_path: Path) -> None:
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", work_dir=tmp_path))
    step = reserve_steps.reserve_call_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    assert step([{"role": "user", "content": "x"}], "run", "run:1:1", 1.0)["usd"] == 0.0

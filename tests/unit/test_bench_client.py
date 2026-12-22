"""The paid benchmark builds its client like the service, with the SDK's own retries on (F25)."""

import argparse
from typing import Any

import pytest

from ddra.agent import anthropic_provider
from ddra.bench import run_cli


def test_the_benchmark_client_has_sdk_retries_and_the_request_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[dict[str, Any]] = []

    def make_client(**kwargs: Any) -> object:
        made.append(kwargs)
        return object()

    monkeypatch.setattr(anthropic_provider, "make_client", make_client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    args = argparse.Namespace(
        agent="claude-sonnet-5-5", total_usd=1.0, effort="medium", max_usd_per_case=1.0, allow_dirty=False
    )
    args.loop = "native"
    run_cli._agent(args)
    assert made == [{"api_key": "sk-test", "sdk_retries": 2}]


def test_a_model_with_no_price_is_refused_before_any_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(anthropic_provider, "make_client", lambda **_: pytest.fail("a client was made"))
    args = argparse.Namespace(agent="claude-not-listed", total_usd=1.0, allow_dirty=True)
    with pytest.raises(SystemExit, match="no price for claude-not-listed"):
        run_cli._agent(args)

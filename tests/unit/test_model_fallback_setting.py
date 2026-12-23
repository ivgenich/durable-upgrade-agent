"""DDRA_MODEL_FALLBACK reaches the service, ddra-live and the retry floor; off, neither the beta nor `fallbacks` is sent
and one attempt is reserved. A reservation recorded with the other value still bounds its call."""

from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import SecretStr

from ddra.admin.retry_call_usd import first_call_usd
from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.agent.fallback_history import without_fallback
from ddra.agent.mock_provider import MockProvider
from ddra.agent.provider import within_attempts
from ddra.app import runtime_factory
from ddra.core.config import Settings
from ddra.live import run_pr

MODEL = "claude-sonnet-5-5"
FALLBACK = {"type": "fallback", "from": {"model": "a"}, "to": {"model": "b"}}
THINKING = {"type": "thinking", "thinking": "", "signature": "s"}
TOOL = {"type": "tool_use", "id": "t1", "name": "read_file", "input": {"path": "a"}}
RESULT = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]}
HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": "fix it"},
    {"role": "assistant", "content": [THINKING, TOOL]},
    RESULT,
    {"role": "assistant", "content": [FALLBACK, THINKING, TOOL]},
    RESULT,
]


class _Client:
    def __init__(self) -> None:
        self.creates: list[dict[str, Any]] = []
        self.counts: list[dict[str, Any]] = []
        self.messages = self
        self.beta = SimpleNamespace(messages=self)
        self.max_retries = 0

    def create(self, **kw: Any) -> Any:
        self.creates.append(kw)
        usage = SimpleNamespace(
            input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0
        )
        return SimpleNamespace(content=[], stop_reason="end_turn", usage=usage, model=MODEL, _request_id="r")

    def count_tokens(self, **kw: Any) -> Any:
        self.counts.append(kw)
        return SimpleNamespace(input_tokens=100)


def _provider(*, fallback: bool) -> tuple[AnthropicProvider, _Client]:
    client = _Client()
    return AnthropicProvider(cast(Any, client), model=MODEL, fallback=fallback), client


def _settings(tmp_path: Any, **extra: Any) -> Settings:
    pem = tmp_path / "app.pem"
    pem.write_text("not a key")
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        github_app_id=1,
        github_app_slug="ddra-app",
        github_private_key_path=pem,
        anthropic_api_key=SecretStr("sk-test"),
        webhook_secret=SecretStr("whsec"),
        repos="acme/widget",
        budget_usd_per_day=5.0,
        work_dir=tmp_path,
        **extra,
    )


@pytest.mark.parametrize(("value", "on"), [(None, True), ("", True), ("true", True), ("false", False), ("0", False)])
def test_the_environment_sets_it_and_the_default_is_on(
    value: str | None, on: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DDRA_MODEL_FALLBACK", raising=False)
    if value is not None:
        monkeypatch.setenv("DDRA_MODEL_FALLBACK", value)
    assert Settings(_env_file=None).model_fallback is on  # type: ignore[call-arg]


@pytest.mark.parametrize("on", [True, False])
def test_the_service_and_ddra_live_build_the_provider_with_it(
    on: bool, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime_factory, "app_access", lambda *a: (lambda _r: None, lambda _r: 7))
    monkeypatch.setattr("ddra.live.github_app.app_access", lambda *a: (lambda _r: None, lambda _r: 7))
    cfg = _settings(tmp_path, model_fallback=on)
    live = run_pr.live_runtime(cfg, model=MODEL, database_url="d", poll_s=1.0)
    for rt in (runtime_factory.build_runtime(cfg), live):
        assert isinstance(rt.provider, AnthropicProvider)
        assert rt.provider.fallback is on
        assert rt.provider.attempts == (2 if on else 1)


def test_the_retry_floor_covers_one_attempt_when_it_is_off() -> None:
    assert first_call_usd(MODEL, fallback=False) < first_call_usd(MODEL, fallback=True)


@pytest.mark.parametrize("on", [True, False])
def test_the_beta_and_the_field_are_sent_only_when_it_is_on(on: bool) -> None:
    provider, client = _provider(fallback=on)
    provider.complete(system="s", tools=[], messages=HISTORY[:1])
    assert ("betas" in client.creates[0], "fallbacks" in client.creates[0]) == (on, on)


def test_a_call_makes_no_more_attempts_than_its_reservation_covers() -> None:
    on, client = _provider(fallback=True)
    held = within_attempts(on, 1)  # reserved with the setting off, made after a restart with it on
    held.complete(system="s", tools=[], messages=HISTORY[:1])
    assert "fallbacks" not in client.creates[0]
    assert within_attempts(on, 2) is on
    assert within_attempts(on, None) is on  # a record of v0.7.0: reserved for both attempts
    off, _ = _provider(fallback=False)
    assert within_attempts(off, 2) is off  # over-reserved: the call bills at most one attempt
    mock = MockProvider([])
    assert within_attempts(mock, 1) is mock


def test_a_held_timeout_is_charged_one_attempt() -> None:
    on, _ = _provider(fallback=True)
    on.count_input_tokens(system="s", tools=[], messages=HISTORY[:1])  # both attempts, kept for a timeout
    worst = on.within(1).timeout_worst_case(system="s", tools=[], messages=HISTORY[:1])
    off, _ = _provider(fallback=False)
    assert worst == off.timeout_worst_case(system="s", tools=[], messages=HISTORY[:1])


def test_off_leaves_out_the_blocks_the_api_takes_only_with_the_beta() -> None:
    off, client = _provider(fallback=False)
    off.count_input_tokens(system="s", tools=[], messages=HISTORY)
    off.complete(system="s", tools=[], messages=HISTORY)
    sent = client.creates[0]["messages"]
    assert client.counts[0]["messages"] == sent
    assert [m["content"] for m in sent if m["role"] == "assistant"] == [[TOOL], [TOOL]]
    assert HISTORY[3]["content"][0] == FALLBACK  # the recorded turns are not changed
    on, client = _provider(fallback=True)
    on.complete(system="s", tools=[], messages=HISTORY)
    assert client.creates[0]["messages"] is HISTORY


def test_a_conversation_without_a_fallback_block_is_sent_as_it_is() -> None:
    assert without_fallback(HISTORY[:3]) is not None
    assert without_fallback(HISTORY[:3])[1]["content"] == [THINKING, TOOL]


def test_a_turn_is_never_left_empty() -> None:
    sent = without_fallback([{"role": "assistant", "content": [FALLBACK, THINKING]}])
    assert sent[0]["content"] == [{"type": "text", "text": "(no text)"}]

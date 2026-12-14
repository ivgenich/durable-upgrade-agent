"""Outages are waited out with recorded sleeps, then end with their own reason code (F3)."""

from pathlib import Path
from typing import Any

import pytest
from dbos import DBOS

from ddra.agent.mock_provider import MockProvider
from ddra.github.errors import UnclearResponseError
from ddra.pricing import load_prices
from ddra.workflows import durable_retry, runtime
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from ddra.workflows.durable_retry import GitHubUnavailableError, ModelUnavailableError


def test_a_transient_failure_is_retried_after_each_scheduled_sleep() -> None:
    answers: list[Any] = [UnclearResponseError("502"), UnclearResponseError("502"), "ok"]
    slept: list[float] = []

    def call() -> str:
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return str(a)

    assert durable_retry.github(call, sleep=slept.append) == "ok"
    assert slept == list(durable_retry.OUTAGE_DELAYS_S[:2])


def test_the_schedule_covers_a_long_outage() -> None:
    assert 25 * 60 <= sum(durable_retry.OUTAGE_DELAYS_S) <= 35 * 60


def test_an_outage_past_the_schedule_raises_its_own_error() -> None:
    def down() -> None:
        raise ModelUnavailableError("OverloadedError")

    slept: list[float] = []
    with pytest.raises(ModelUnavailableError):
        durable_retry.model(down, sleep=slept.append)
    assert len(slept) == len(durable_retry.OUTAGE_DELAYS_S)


def test_a_real_error_is_not_retried() -> None:
    def broken() -> None:
        raise KeyError("run")

    slept: list[float] = []
    with pytest.raises(KeyError):
        durable_retry.github(broken, sleep=slept.append)
    assert slept == []


def test_a_github_outage_ends_the_run_as_github_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def down(_run_id: str) -> dict[str, Any]:
        raise UnclearResponseError("GET /pulls/1: HTTP 502")

    failed: list[tuple[str, str]] = []
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (0.0,))
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    monkeypatch.setattr(wf, "bind_run", lambda _r: None)
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", work_dir=tmp_path))
    monkeypatch.setattr(wf, "_work_dir", lambda run_id: tmp_path / run_id)
    monkeypatch.setattr(s, "load_pr_step", down)

    def fail_step(run_id: str, reason: str, _detail: str) -> None:
        failed.append((run_id, reason))

    monkeypatch.setattr(s, "fail_step", fail_step)
    monkeypatch.setattr(s, "cleanup_step", lambda *_a: None)
    monkeypatch.setattr(wf, "ended_state", lambda _r: None)
    monkeypatch.setattr(wf, "_report_outcome", lambda *_a: None, raising=False)
    result = wf.pr_run.__wrapped__("run-1")  # type: ignore[attr-defined]
    assert failed == [("run-1", "github_unavailable")]
    assert result["reason"] == "github_unavailable"
    assert GitHubUnavailableError.reason == "github_unavailable"

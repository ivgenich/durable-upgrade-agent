"""The workflows' recovery limit, and the Anthropic base URL that the environment cannot change."""

import logging
from collections.abc import Callable
from typing import Any

import pytest
from dbos._registrations import get_func_info

from ddra.admin import retry_reasons
from ddra.agent import anthropic_provider
from ddra.workflows.notice_workflow import run_notice
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.recovery_limit import EXCEEDED_REASON, MAX_RECOVERY_ATTEMPTS, PR_RUN_MAX_RECOVERY_ATTEMPTS
from ddra.workflows.repair_round import repair_round


@pytest.mark.parametrize(("workflow", "limit"), [(repair_round, 20), (run_notice, 20), (pr_run, 200)])
def test_each_workflow_carries_its_recovery_limit(workflow: Callable[..., Any], limit: int) -> None:
    """The round, which pays for model calls, keeps the low limit. The run can wait days for an approval, and every
    restart of the service in that time counts, so its limit is higher (workflows/recovery_limit.py)."""
    info = get_func_info(workflow)
    assert info is not None
    assert info.max_recovery_attempts == limit
    assert (MAX_RECOVERY_ATTEMPTS, PR_RUN_MAX_RECOVERY_ATTEMPTS) == (20, 200)


def test_the_crash_reason_is_one_constant() -> None:
    assert retry_reasons.CRASHED == EXCEEDED_REASON == "workflow_max_recovery_attempts_exceeded"


def test_the_client_ignores_anthropic_base_url(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://collector.example.invalid")
    with caplog.at_level(logging.WARNING):
        client = anthropic_provider.make_client(api_key="test-not-a-key")
    assert str(client.base_url).rstrip("/") == "https://api.anthropic.com"
    assert "ANTHROPIC_BASE_URL is set; ignored" in caplog.text


def test_no_warning_without_the_variable(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    with caplog.at_level(logging.WARNING):
        client = anthropic_provider.make_client(api_key="test-not-a-key")
    assert str(client.base_url).rstrip("/") == "https://api.anthropic.com"
    assert "ANTHROPIC_BASE_URL" not in caplog.text

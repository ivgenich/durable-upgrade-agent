"""The workflows' recovery limit, and the Anthropic base URL that the environment cannot change."""

import logging
from collections.abc import Callable
from typing import Any

import pytest
from dbos._registrations import get_func_info

from ddra.agent import anthropic_provider
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.recovery_limit import MAX_RECOVERY_ATTEMPTS
from ddra.workflows.repair_round import repair_round


@pytest.mark.parametrize("workflow", [pr_run, repair_round])
def test_both_workflows_carry_the_lower_recovery_limit(workflow: Callable[..., Any]) -> None:
    info = get_func_info(workflow)
    assert info is not None
    assert info.max_recovery_attempts == MAX_RECOVERY_ATTEMPTS == 20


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

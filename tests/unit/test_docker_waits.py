"""The verification checks wait for Docker durably instead of failing the run (steps stubbed; no DBOS, no Docker)."""

from typing import Any

import pytest
from dbos import DBOS

from ddra.sandbox.docker_host import DockerUnavailableError
from ddra.workflows import durable_retry, pr_steps, pr_workflow


def test_verification_sleeps_while_docker_starts_and_then_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    slept: list[float] = []
    down = {"left": 2}

    def verify(key: str, *_: Any) -> dict[str, Any]:
        calls.append(key)
        if down["left"]:
            down["left"] -= 1
            raise DockerUnavailableError("Docker Desktop did not answer")
        return {"exit_code": 0, "key": key}

    monkeypatch.setattr(pr_steps, "verify_check_step", verify)
    monkeypatch.setattr(DBOS, "sleep", slept.append)
    base, head, patched = pr_workflow._verify_checks("r", "/b", "/h", {"a.js": "eA=="}, "npm test", [])
    assert (base["key"], head["key"], patched["key"]) == ("r:base", "r:head", "r:patched")
    assert calls == ["r:base", "r:base", "r:base", "r:head", "r:patched"]
    assert slept == list(durable_retry.OUTAGE_DELAYS_S[:2])


def test_docker_down_for_the_whole_schedule_ends_with_its_own_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    def verify(*_: Any) -> dict[str, Any]:
        raise DockerUnavailableError("down")

    monkeypatch.setattr(pr_steps, "verify_check_step", verify)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    with pytest.raises(durable_retry.OutageError) as info:
        pr_workflow._verify_checks("r", "/b", "/h", {}, "npm test", [])
    assert info.value.reason == "docker_unavailable"

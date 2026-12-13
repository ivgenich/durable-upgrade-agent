"""Item: a burst of wake messages costs one check, not one per message."""

from collections.abc import Iterator

import pytest
from dbos import DBOS

from ddra.workflows import waits


def test_a_burst_of_wakes_causes_one_check(monkeypatch: pytest.MonkeyPatch) -> None:
    queued = ["wake"] * 5  # five webhooks arrived while the run slept
    timeouts: list[float] = []

    def recv(topic: str, timeout_seconds: float) -> str | None:
        assert topic == waits.WAKE_TOPIC
        timeouts.append(timeout_seconds)
        return queued.pop(0) if queued else None

    clock: Iterator[float] = iter(float(i) for i in range(100))
    monkeypatch.setattr(waits, "now_step", lambda: next(clock))
    monkeypatch.setattr(DBOS, "recv", recv)
    checks: list[int] = []

    def check() -> str | None:
        checks.append(1)
        return "decided" if len(checks) == 2 else None

    assert waits.wait_for(check, poll_s=60, deadline_s=1000) == "decided"
    assert len(checks) == 2  # the initial check, then one check for the whole burst
    assert timeouts[0] > 0  # one real wait,
    assert timeouts[1:] == [0, 0, 0, 0, 0]  # then a drain that never waits
    assert queued == []


def test_a_poll_timeout_does_not_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    timeouts: list[float] = []

    def recv(topic: str, timeout_seconds: float) -> None:
        timeouts.append(timeout_seconds)

    clock: Iterator[float] = iter(float(i) for i in range(100))
    monkeypatch.setattr(waits, "now_step", lambda: next(clock))
    monkeypatch.setattr(DBOS, "recv", recv)
    checks: list[int] = []

    def check() -> str | None:
        checks.append(1)
        return "x" if len(checks) == 3 else None

    assert waits.wait_for(check, poll_s=5, deadline_s=1000) == "x"
    assert timeouts == [5, 5]

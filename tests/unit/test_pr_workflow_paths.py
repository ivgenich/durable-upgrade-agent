"""Workflow decisions with the steps stubbed out (no DBOS, no database, no GitHub)."""

from pathlib import Path
from typing import Any

import pytest
from dbos import DBOS

from ddra.github.errors import UnclearResponseError
from ddra.workflows import checkout_steps
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf

PRE, OURS = "h1-pre-push", "c2-ours"


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[tuple[Any, ...]]:
    """Record the bookkeeping steps instead of running them."""
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(wf, "_work_dir", lambda run_id: tmp_path / run_id)
    monkeypatch.setattr(s, "transition_step", lambda *a: calls.append(("transition", *a)))
    monkeypatch.setattr(s, "cleanup_step", lambda *a: calls.append(("cleanup", *a)))
    monkeypatch.setattr(s, "successor_step", lambda *a: calls.append(("successor", *a)))
    monkeypatch.setattr(s, "ci_step", lambda repo, sha: {"state": "success"})
    monkeypatch.setattr(s, "review_step", lambda repo, pr, sha: "approved")
    return calls


def _head(monkeypatch: pytest.MonkeyPatch, head: str, state: str = "open") -> None:
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: {"head": head, "state": state})


def test_ci_wait_treats_the_pre_push_head_as_not_updated_yet(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    _head(monkeypatch, PRE)
    assert wf._ci_done("o/r", 1, OURS, PRE) is None
    _head(monkeypatch, OURS)
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "success"}
    _head(monkeypatch, "someone-else")
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "moved"}


def test_review_wait_treats_the_pre_push_head_as_not_updated_yet(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    _head(monkeypatch, PRE)
    assert wf._reviewed("o/r", 1, OURS, PRE) is None
    _head(monkeypatch, OURS)
    assert wf._reviewed("o/r", 1, OURS, PRE) == "approved"
    _head(monkeypatch, "someone-else")
    assert wf._reviewed("o/r", 1, OURS, PRE) == "moved"


def test_stale_because_the_pr_closed_is_cancelled(steps: list[tuple[Any, ...]]) -> None:
    result = wf._stale("run", "o/r", 1, "PR is closed")
    assert (result["state"], result["reason"]) == ("CANCELLED", "pr_closed")
    assert not [c for c in steps if c[0] == "successor"]


def test_stale_because_the_proposal_is_gone_needs_a_human(steps: list[tuple[Any, ...]]) -> None:
    result = wf._stale("run", "o/r", 1, "proposal comment missing or no longer names this patch")
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "proposal_missing")
    assert not [c for c in steps if c[0] == "successor"]


def test_stale_because_the_head_moved_is_superseded(steps: list[tuple[Any, ...]]) -> None:
    result = wf._stale("run", "o/r", 1, "PR head moved to abc")
    assert (result["state"], result["reason"]) == ("SUPERSEDED", "stale_before_push")
    assert ("successor", "o/r", 1, "run") in steps


def test_unknown_publish_sleeps_and_reconciles_until_certain(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes = [{"status": "UNKNOWN", "reason": "timeout"}] * 3 + [{"status": "CONFIRMED", "sha": OURS}]
    slept: list[float] = []
    clock = iter(range(0, 10_000, 60))
    monkeypatch.setattr(s, "publish_step", lambda *a: outcomes.pop(0))
    monkeypatch.setattr(s, "now_step", lambda: float(next(clock)))
    monkeypatch.setattr(DBOS, "sleep", slept.append)
    pub = wf._publish("run", "o/r", "b", PRE, {}, "Fix")
    assert pub == {"status": "CONFIRMED", "sha": OURS}
    assert slept == list(wf.PUBLISH_BACKOFF_S[:3])


def test_unknown_publish_hands_over_after_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    clock = iter(float(t) for t in range(0, 10**7, 3600))

    def unknown(*_a: object) -> dict[str, str]:
        calls.append(1)
        return {"status": "UNKNOWN", "reason": "x"}

    monkeypatch.setattr(s, "publish_step", unknown)
    monkeypatch.setattr(s, "now_step", lambda: next(clock))
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    assert wf._publish("run", "o/r", "b", PRE, {}, "Fix")["status"] == "UNKNOWN"
    assert len(calls) == 25  # one call per hour for 24 hours, then the cap


def test_ensure_checkout_retries_a_transient_error(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes: list[Exception | str] = [UnclearResponseError("502"), "/work/head"]

    def flaky(repo: str, sha: str, dest: str) -> str:
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(checkout_steps, "_checkout", flaky)
    monkeypatch.setattr("ddra.github.retry.time.sleep", lambda _s: None)
    assert checkout_steps.ensure_checkout("o/r", "sha", "/work/head") == "/work/head"


def test_publish_backs_off_durably_and_honours_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [
        {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"},
        {"status": "UNKNOWN", "sha": None, "reason": "rate_limited", "retry_after_s": 600.0},
        {"status": "CONFIRMED", "sha": "c1", "reason": "created"},
    ]
    slept: list[float] = []
    monkeypatch.setattr(s, "publish_step", lambda *a: answers.pop(0))
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda secs: slept.append(secs))
    assert wf._publish("run", "o/r", "b", "h", {}, "Fix")["status"] == "CONFIRMED"
    assert slept == [wf.PUBLISH_BACKOFF_S[0], 600.0]  # a backoff between writes; Retry-After when it is longer

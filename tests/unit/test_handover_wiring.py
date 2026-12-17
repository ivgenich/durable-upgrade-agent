"""When the whole-PR run posts a hand-over comment, with what, and in which order (steps stubbed: no DBOS, Docker,
GitHub or database)."""

from pathlib import Path
from typing import Any

import pytest
from dbos import DBOS

from ddra.agent.mock_provider import MockProvider
from ddra.github.errors import UnclearResponseError
from ddra.pricing import load_prices
from ddra.verification import outcomes
from ddra.workflows import durable_retry, runtime
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf

RUN = "ddra:v1:acme/app:3:" + "a" * 40
PR = {"repo": "acme/app", "pr": 3, "initial_head": "h1", "head": "h1", "branch": "dependabot/pip/packaging-26.4",
      "base_sha": "b0", "base_ref": "main", "title": "", "state": "open"}  # fmt: skip
CHECK = {"exit_code": 0, "output_tail": "", "duration_s": 1.0, "timed_out": False}
FAILED_CHECK = {**CHECK, "exit_code": 1}
PATCH = {"ext/versions.py": "eA=="}
ROUND = {"outcome": "done", "patch": PATCH, "patch_sha256": "f" * 64, "final_text": "", "refused_edits": []}
PRE = {"findings": [], "advisory": [], "bumps": [["packaging", "21.3", "26.4"]], "ecosystem": "pip",
       "test_cmd": "python scripts/ci.py"}  # fmt: skip


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[tuple[Any, ...]]:
    log: list[tuple[Any, ...]] = []
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", work_dir=tmp_path))
    monkeypatch.setattr(wf, "_work_dir", lambda run_id: tmp_path / "w")
    monkeypatch.setattr(wf, "bind_run", lambda _r: None)
    monkeypatch.setattr(wf, "ended_state", lambda _r: None)
    monkeypatch.setattr(DBOS, "sleep", lambda secs: log.append(("sleep", secs)))
    monkeypatch.setattr(s, "load_pr_step", lambda run_id: PR)
    monkeypatch.setattr(s, "checkout_step", lambda repo, sha, dest: dest)
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "approve_first")
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: {"head": "h1", "state": "open", "conflict": False})
    monkeypatch.setattr(s, "needs_work_folders", lambda run_id: False)
    monkeypatch.setattr(s, "preflight_step", lambda *a: PRE)
    monkeypatch.setattr(wf, "repair_round", lambda spec: ROUND)
    monkeypatch.setattr(s, "transition_step", lambda run_id, state, *a: log.append(("transition", state, *a)))
    monkeypatch.setattr(s, "verify_check_step", lambda key, *a: FAILED_CHECK if key.endswith(":head") else CHECK)
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": ["empty_catch_added"], "where": []})
    monkeypatch.setattr(s, "edge_inputs_step", lambda *a: _record_edge(log, *a))
    monkeypatch.setattr(s, "cleanup_step", lambda *a: log.append(("cleanup",)))
    monkeypatch.setattr(s, "handover_comment_step", lambda *a: _record(log, "handover", *a))
    monkeypatch.setattr(s, "outcome_comment_step", lambda *a: _record(log, "outcome", *a))
    return log


EDGE_NOT_RUN = {"state": "NOT RUN", "reason": "the package ships no release notes", "notes_findings": {}, "cases": []}


def _record_edge(log: list[tuple[Any, ...]], *args: Any) -> dict[str, Any]:
    log.append(("edge", *args))
    return EDGE_NOT_RUN


def _record(log: list[tuple[Any, ...]], name: str, *args: Any) -> str:
    log.append((name, *args))
    return "CONFIRMED"


def _run() -> dict[str, Any]:
    return dict(wf.pr_run.__wrapped__(RUN))  # type: ignore[attr-defined]


def _handovers(calls: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    return [c for c in calls if c[0] == "handover"]


def test_a_gate_finding_before_any_proposal_hands_over_once_with_the_patch_and_notice(
    calls: list[tuple[Any, ...]],
) -> None:
    """The first live Python run: a correct fix stopped by a gate, and the PR heard nothing."""
    result = _run()
    assert result["state"] == "NEEDS_HUMAN"
    assert result["reason"] == "empty_catch_added"
    [post] = _handovers(calls)
    head_dir = str(Path(runtime.current().work_dir) / "w" / "head")
    assert post[1:] == (RUN, "acme/app", 3, "NEEDS_HUMAN", "empty_catch_added", head_dir, PATCH,
                        outcomes.SCRIPT_RUNNER_NOTICE)  # fmt: skip
    names = [c[0] for c in calls if c[0] != "sleep"]
    assert names[-2:] == ["handover", "cleanup"]  # the diff is read before the work folder goes
    assert names.count("cleanup") == 1
    assert "outcome" not in names  # no proposal to edit


def test_a_pytest_run_gets_no_notice(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    monkeypatch.setattr(s, "preflight_step", lambda *a: {**PRE, "test_cmd": "python -m pytest -q"})
    _run()
    [post] = _handovers(calls)
    assert post[-1] == ""


def test_an_ending_without_a_patch_hands_over_without_one(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(s, "preflight_step", lambda *a: {**PRE, "findings": ["requirements_unpinned"]})
    result = _run()
    assert result["reason"] == "requirements_unpinned"
    [post] = _handovers(calls)
    assert post[5] == "requirements_unpinned"
    assert post[7] is None
    assert post[8] == ""


def test_a_bug_after_checkout_hands_over_failed(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    monkeypatch.setattr(s, "fail_step", lambda run_id, reason, detail: {"state": "FAILED", "reason": reason})

    def broken(*_a: Any) -> list[str]:
        raise KeyError("x")

    monkeypatch.setattr(s, "gates_step", broken)
    result = _run()
    assert result == {"state": "FAILED", "reason": "internal_error:KeyError"}
    [post] = _handovers(calls)
    assert post[4:6] == ("FAILED", "internal_error:KeyError")
    assert [c[0] for c in calls].count("cleanup") == 1


def test_a_failure_before_checkout_posts_nothing(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    monkeypatch.setattr(s, "fail_step", lambda run_id, reason, detail: {"state": "FAILED", "reason": reason})

    def broken(*_a: Any) -> str:
        raise KeyError("x")

    monkeypatch.setattr(s, "checkout_step", broken)
    assert _run()["state"] == "FAILED"
    assert _handovers(calls) == []
    assert [c[0] for c in calls].count("cleanup") == 1  # still cleaned up


def test_an_outage_after_checkout_posts_nothing(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    monkeypatch.setattr(s, "fail_step", lambda run_id, reason, detail: {"state": "FAILED", "reason": reason})
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (0.0,))

    def down(*_a: Any) -> dict[str, Any]:
        raise UnclearResponseError("HTTP 502")

    monkeypatch.setattr(s, "preflight_step", down)
    assert _run() == {"state": "FAILED", "reason": "github_unavailable"}
    assert _handovers(calls) == []


def test_a_posted_proposal_is_edited_not_handed_over(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": [], "where": []})
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "approve_first")
    monkeypatch.setattr(s, "post_proposal_step", lambda *a, **k: 41)
    monkeypatch.setattr(wf, "wait_for", lambda *a, **k: None)  # approval_timeout
    result = _run()
    assert result["reason"] == "approval_timeout"
    assert _handovers(calls) == []
    assert [c[0] for c in calls if c[0] in ("outcome", "cleanup")] == ["cleanup", "outcome"]


def test_an_ending_after_the_push_started_posts_nothing(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    """Policy `auto` posts no proposal; once the push started, a "not pushed" comment could be false."""
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": [], "where": []})
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "auto")
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: {"head": "h1", "state": "open", "conflict": False})
    monkeypatch.setattr(s, "publish_step", lambda *a: {"status": "UNKNOWN", "sha": None, "reason": "x"})
    monkeypatch.setattr(s, "now_step", lambda: 0.0 if not calls or calls[-1][0] != "sleep" else 1e9)
    result = _run()
    assert result["reason"] == "publish_unknown"
    assert _handovers(calls) == []


@pytest.mark.parametrize(
    ("posted", "seen", "result", "outage", "due"),
    [
        ({}, {"head_dir": "h"}, {"state": "NEEDS_HUMAN", "reason": "r"}, False, True),
        ({}, {"head_dir": "h"}, {"state": "FAILED", "reason": "r"}, False, True),
        ({"comment_id": 1}, {"head_dir": "h"}, {"state": "NEEDS_HUMAN", "reason": "r"}, False, False),
        ({}, {}, {"state": "NEEDS_HUMAN", "reason": "r"}, False, False),
        ({}, {"head_dir": "h", "publishing": True}, {"state": "NEEDS_HUMAN", "reason": "r"}, False, False),
        ({}, {"head_dir": "h"}, {"state": "CANCELLED", "reason": "r"}, False, False),
        ({}, {"head_dir": "h"}, {"state": "SUPERSEDED", "reason": "r"}, False, False),
        ({}, {"head_dir": "h"}, {"state": "UNKNOWN", "reason": "r"}, False, False),
        ({}, {"head_dir": "h"}, {"state": "NEEDS_HUMAN", "reason": ""}, False, False),
        ({}, {"head_dir": "h"}, {"state": "FAILED", "reason": "github_unavailable"}, True, False),
    ],
)
def test_when_a_hand_over_is_due(
    posted: dict[str, Any], seen: dict[str, Any], result: dict[str, Any], outage: bool, due: bool
) -> None:
    assert wf._hand_over_due(posted, seen, result, outage) is due


def test_an_unclear_post_is_tried_again_after_durable_sleeps(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    answers = ["UNKNOWN", "UNKNOWN", "CONFIRMED"]
    monkeypatch.setattr(s, "handover_comment_step", lambda *a: answers.pop(0))
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (5.0, 6.0, 7.0))
    seen = {"repo": "o/r", "number": 1, "head_dir": "h"}
    wf._hand_over("run", seen, {"state": "NEEDS_HUMAN", "reason": "still_failing"})
    assert answers == []
    assert [c for c in calls if c[0] == "sleep"] == [("sleep", 5.0), ("sleep", 6.0)]


def test_an_unclear_post_gives_up_after_the_schedule_and_an_error_never_raises(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    tries: list[int] = []

    def unclear(*_a: Any) -> str:
        tries.append(1)
        return "UNKNOWN"

    monkeypatch.setattr(s, "handover_comment_step", unclear)
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (5.0,))
    seen = {"repo": "o/r", "number": 1, "head_dir": "h"}
    wf._hand_over("run", seen, {"state": "NEEDS_HUMAN", "reason": "still_failing"})
    assert len(tries) == 2

    def broken(*_a: Any) -> str:
        raise ValueError("no bot login")

    monkeypatch.setattr(s, "handover_comment_step", broken)
    wf._hand_over("run", seen, {"state": "NEEDS_HUMAN", "reason": "still_failing"})  # logged, not raised

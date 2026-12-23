"""The ddra-9 workflow paths, with every step stubbed (no DBOS, Docker, GitHub or database): the expected-value
warning under approve_first and the block under auto, a PR closed or moved during the repair, a fork or human PR
refused at load, and a lost database connection that ends the run without blaming a bug."""

from pathlib import Path
from typing import Any

import psycopg
import pytest

from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from tests.unit.test_handover_wiring import PR, RUN, _handovers, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

WHERE = [{"code": "expected_value_changed", "path": "tests/test_v.py", "lines": [3, 9]}]


@pytest.fixture
def proposed(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """Gates find only a changed expected value; a proposal is recorded, and nobody approves."""
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": ["expected_value_changed"], "where": WHERE})

    def post(*a: Any, **_k: Any) -> int:
        calls.append(("proposal", *a))
        return 41

    monkeypatch.setattr(s, "post_proposal_step", post)
    monkeypatch.setattr(wf, "wait_for", lambda *a, **k: None)  # approval_timeout
    return calls


def test_approve_first_proposes_with_the_warning(proposed: list[tuple[Any, ...]]) -> None:
    result = _run()
    assert result["reason"] == "approval_timeout"  # it was proposed, not stopped
    [post] = [c for c in proposed if c[0] == "proposal"]
    assert post[-1] == WHERE  # the warning names the file and lines
    [awaiting] = [c for c in proposed if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"warnings": WHERE}  # and the audit trail records it


def test_auto_still_blocks_on_it(monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]]) -> None:
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "auto")
    monkeypatch.setattr(s, "publish_step", lambda *a: pytest.fail("pushed"))
    result = _run()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "expected_value_changed")
    assert not [c for c in proposed if c[0] == "proposal"]


def test_another_finding_still_blocks_under_approve_first(
    monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]]
) -> None:
    found = {"findings": ["expected_value_changed", "empty_catch_added"], "where": WHERE}
    monkeypatch.setattr(s, "gates_step", lambda *a: found)
    result = _run()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "empty_catch_added")
    assert result["reasons"] == ["empty_catch_added"]  # the warned one is not a reason to stop
    assert not [c for c in proposed if c[0] == "proposal"]


@pytest.mark.parametrize("merged", [False, True])
def test_a_pr_closed_during_the_repair_gets_no_proposal(
    monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]], merged: bool
) -> None:
    """R3-04: the PR is read again after verification; closed (or merged) means no proposal and a clear ending."""
    pull = {"head": "h1", "state": "closed", "merged": merged, "conflict": False}
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: pull)
    result = _run()
    assert result == {"state": "CANCELLED", "reason": "pr_closed_during_repair", "merged": merged}
    assert not [c for c in proposed if c[0] in ("proposal", "handover")]
    assert not [c for c in proposed if c[:2] == ("transition", "AWAITING_APPROVAL")]


def test_a_pr_pushed_to_during_the_repair_hands_its_head_to_a_new_run(
    monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: {"head": "h2", "state": "open", "conflict": False})
    monkeypatch.setattr(s, "successor_step", lambda *a: None)
    result = _run()
    assert (result["state"], result["reason"]) == ("SUPERSEDED", "head_moved_during_repair")
    assert not [c for c in proposed if c[0] in ("proposal", "handover")]


@pytest.mark.parametrize("code", ["fork_pr", "not_a_bump_pr"])
def test_a_refused_pr_ends_at_load(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]], code: str) -> None:
    """R1-02(b): the router's rule, checked again when the run loads its PR; nothing is downloaded or posted."""
    monkeypatch.setattr(s, "load_pr_step", lambda run_id: {**PR, "refused": code})
    monkeypatch.setattr(s, "checkout_step", lambda *a: pytest.fail("checked out"))
    result = _run()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", code)
    assert _handovers(calls) == []


LOST = psycopg.OperationalError("consuming input failed: server closed the connection unexpectedly")


def test_a_lost_database_ends_the_run_without_blaming_a_bug(
    monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]]
) -> None:
    """The proposal post holds its lock connection across the GitHub write, so it is not retried (db_retry): a lost
    connection there escapes the step. The run ends database_unavailable and no hand-over says internal error."""
    ended: list[str] = []

    def fail(run_id: str, reason: str, detail: str) -> None:
        ended.append(reason)

    monkeypatch.setattr(s, "fail_step", fail)
    monkeypatch.setattr(wf, "ended_state", lambda run_id: {"state": "FAILED", "reason": ended[-1]})

    def lost(*_a: Any, **_k: Any) -> int:
        raise LOST

    monkeypatch.setattr(s, "post_proposal_step", lost)
    result = _run()
    assert result == {"state": "FAILED", "reason": "database_unavailable"}
    assert ended == ["database_unavailable"]
    assert _handovers(proposed) == []


def test_another_database_error_is_still_a_bug(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    monkeypatch.setattr(s, "fail_step", lambda run_id, reason, detail: {"state": "FAILED", "reason": reason})

    def refused(*_a: Any) -> dict[str, Any]:
        raise psycopg.OperationalError('password authentication failed for user "ddra"')

    monkeypatch.setattr(s, "gates_step", refused)
    result = _run()
    assert result == {"state": "FAILED", "reason": "internal_error:OperationalError"}
    assert len(_handovers(calls)) == 1


def test_the_run_id_fixture_is_the_shared_one(tmp_path: Path) -> None:
    assert RUN.startswith("ddra:v1:acme/app:3:")


@pytest.fixture
def approved(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """A clean patch, proposed and approved; the re-check before the push answers what the test sets."""
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": [], "where": []})
    monkeypatch.setattr(s, "post_proposal_step", lambda *a, **k: 41)
    monkeypatch.setattr(wf, "wait_for", lambda *a, **k: {"kind": "approved", "by": "mona", "reason": ""})

    def publish(*a: Any) -> dict[str, Any]:
        calls.append(("publish",))
        return {"status": "REJECTED"}

    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(s, "successor_step", lambda *a: None)
    return calls


@pytest.mark.parametrize(
    ("recheck", "ending"),
    [
        ({"kind": "rejected", "by": "mona", "reason": ""}, ("NEEDS_HUMAN", "rejected_by_human")),
        ({"kind": "pending", "by": None, "reason": "no valid approval yet"}, ("NEEDS_HUMAN", "approval_withdrawn")),
        ({"kind": "stale", "by": None, "reason": "PR head moved to h2"}, ("SUPERSEDED", "stale_before_push")),
    ],
)
def test_the_approval_is_read_again_right_before_the_push(
    monkeypatch: pytest.MonkeyPatch, approved: list[tuple[Any, ...]], recheck: dict[str, Any], ending: tuple[str, str]
) -> None:
    """R1-03: a reject, a deleted approval or a writer who lost access after the approval was read stops the push."""
    asked: list[tuple[Any, ...]] = []

    def decision(*a: Any) -> dict[str, Any]:
        asked.append(a)
        return recheck

    monkeypatch.setattr(s, "decision_step", decision)
    result = _run()
    assert (result["state"], result["reason"]) == ending
    assert asked == [("acme/app", 3, 41, "f" * 64, "h1", True, wf.APPROVAL_DEADLINE_S)]  # same hash, head, deadline
    assert ("publish",) not in approved


def test_a_standing_approval_goes_on_to_the_push(
    monkeypatch: pytest.MonkeyPatch, approved: list[tuple[Any, ...]]
) -> None:
    again = {"kind": "approved", "by": "mona", "by_id": 7, "reason": "comment 9"}
    monkeypatch.setattr(s, "decision_step", lambda *a: again)
    _run()
    assert ("publish",) in approved
    [publishing] = [c for c in approved if c[:2] == ("transition", "PUBLISHING")]
    assert publishing[3] == {  # who approved which patch, as read right before the push
        "approved_by": "mona",
        "approved_by_id": 7,
        "approval": "comment 9",
        "rereads_kept": True,
        "patch_sha256": "f" * 64,
    }


def test_an_automatic_push_names_no_approver(monkeypatch: pytest.MonkeyPatch, approved: list[tuple[Any, ...]]) -> None:
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "auto")
    monkeypatch.setattr(s, "decision_step", lambda *a: pytest.fail("read an approval"))
    _run()
    [publishing] = [c for c in approved if c[:2] == ("transition", "PUBLISHING")]
    assert publishing[3] == {"approved_by": None, "policy": "auto", "patch_sha256": "f" * 64}


def test_a_retried_push_reads_the_approval_again_and_the_last_command_wins(
    monkeypatch: pytest.MonkeyPatch, approved: list[tuple[Any, ...]]
) -> None:
    """The wiring in pr_run: after an unclear write the approval is read again, with `last_wins`, before any other
    write. A reject posted meanwhile stops the push."""
    asked: list[tuple[Any, ...]] = []
    answers = [
        {"kind": "approved", "by": "mona", "reason": ""},
        {"kind": "rejected", "by": "mona", "reason": "comment 9"},
    ]

    def decision(*a: Any) -> dict[str, Any]:
        asked.append(a)
        return answers[len(asked) - 1]

    def unclear(*_a: Any) -> dict[str, Any]:
        approved.append(("publish",))
        return {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"}

    monkeypatch.setattr(s, "decision_step", decision)
    monkeypatch.setattr(s, "publish_step", unclear)
    # The cap is reached on the next clock read, so a run that never reads the approval again still ends.
    monkeypatch.setattr(s, "now_step", iter([0.0, wf.PUBLISH_UNKNOWN_DEADLINE_S]).__next__)
    result = _run()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "approval_withdrawn_during_publish")
    before_the_push = ("acme/app", 3, 41, "f" * 64, "h1", True, wf.APPROVAL_DEADLINE_S)  # last_wins both times
    assert [a[:7] for a in asked] == [before_the_push] * 2
    assert [len(a[7:]) for a in asked] == [0, 1]  # the read before a retry names the run, to keep what it finds
    assert approved.count(("publish",)) == 1


def test_an_untouched_importer_is_a_warning_under_approve_first(
    monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]]
) -> None:
    """The heuristic importer/scope findings follow the same route as expected_value_changed."""
    where = [{"code": "untouched_importer", "path": "src/other.js", "lines": []}]
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": ["untouched_importer"], "where": where})
    assert _run()["reason"] == "approval_timeout"
    [post] = [c for c in proposed if c[0] == "proposal"]
    assert post[-1] == where
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "auto")
    monkeypatch.setattr(s, "publish_step", lambda *a: pytest.fail("pushed"))
    assert _run()["reason"] == "untouched_importer"


def test_a_scan_that_could_not_run_still_blocks(
    monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]]
) -> None:
    found = {"findings": ["importer_scan_incomplete"], "where": []}
    monkeypatch.setattr(s, "gates_step", lambda *a: found)
    assert _run()["reason"] == "importer_scan_incomplete"


def test_a_patch_that_edits_only_tests_is_proposed_with_a_note(
    monkeypatch: pytest.MonkeyPatch, proposed: list[tuple[Any, ...]]
) -> None:
    where = [{"code": "patch_edits_only_tests", "path": "src/test/a.ts", "lines": []}]
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": [], "where": where})
    assert _run()["reason"] == "approval_timeout"  # proposed, not stopped
    [post] = [c for c in proposed if c[0] == "proposal"]
    assert post[-1] == where

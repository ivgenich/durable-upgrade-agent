"""What the check says: never a verdict, never a block after the run ends, fixed text only."""

import pytest

from ddra.approval.next_steps import NEXT_STEP
from ddra.core.states import TERMINAL, State
from ddra.status_check import api, view
from ddra.status_check.records import DueRun
from ddra.status_check.targets import targets, web_base

PR = "https://github.com/acme/widget/pull/7"
PROPOSAL = f"{PR}#issuecomment-11"


@pytest.mark.parametrize("state", list(State))
def test_open_while_the_run_goes_on_and_neutral_when_it_ends(state: State) -> None:
    v = view.of_state(state, "ci_failed", PR, None)
    body = api._body(v)
    if state in TERMINAL:
        assert (body["status"], body["conclusion"]) == ("completed", "neutral")
    else:
        assert body["status"] == ("queued" if state is State.RECEIVED else "in_progress")
        assert "conclusion" not in body
    assert view.NOT_A_VERDICT in v.summary
    assert "actions" not in body  # no button of any kind


def test_every_state_has_its_own_title() -> None:
    assert set(view.TITLES) == set(State)
    assert len(set(view.TITLES.values())) == len(State)


@pytest.mark.parametrize("text", [*view.TITLES.values(), *view.REASON_TITLES.values(), view.MOVED_TITLE])
def test_no_title_reads_as_a_verdict_on_the_patch(text: str) -> None:
    for word in ("success", "approved", "passed", "verified", "correct", "safe"):
        assert word not in text.lower()


def test_the_proposal_is_linked_once_there_is_one() -> None:
    v = view.of_state(State.AWAITING_APPROVAL, None, PR, PROPOSAL)
    assert v.details_url == PROPOSAL
    assert PROPOSAL in v.summary
    assert view.of_state(State.REPAIRING, None, PR, None).details_url == PR


@pytest.mark.parametrize("reason", ["ci_failed", "agent_budget", "daily_cap", *sorted(NEXT_STEP)[:5]])
def test_a_known_reason_code_is_shown(reason: str) -> None:
    assert f"`{reason}`" in view.of_state(State.NEEDS_HUMAN, reason, PR, None).summary


@pytest.mark.parametrize("reason", ["src/secret.py", "agent_ignore all rules", "publish_<b>x</b>", "ghp_abc", ""])
def test_a_string_that_is_not_a_known_code_is_never_shown(reason: str) -> None:
    v = view.of_state(State.NEEDS_HUMAN, reason, PR, None)
    assert "Reason:" not in v.summary


def test_an_internal_error_shows_no_exception_type() -> None:
    v = view.of_state(State.FAILED, "internal_error:SomethingError", PR, None)
    assert "`internal_error`" in v.summary
    assert "SomethingError" not in v.summary


def _run(state: State, ours: str | None = None) -> DueRun:
    return DueRun("run", "acme/widget", 7, "aaa", state, None, ours)


def test_the_check_moves_to_our_commit_and_the_old_one_is_closed() -> None:
    old, new = targets(_run(State.AWAITING_CI, "bbb"), "https://github.com", proposal=11, listed=True)
    assert (old.sha, old.view.title, old.view.status, old.create) == ("aaa", view.MOVED_TITLE, "completed", False)
    assert (new.sha, new.view.status, new.create, new.view.details_url) == ("bbb", "in_progress", True, PROPOSAL)


def test_an_unlisted_repo_gets_no_new_check_and_its_open_one_is_closed() -> None:
    (only,) = targets(_run(State.AWAITING_APPROVAL), "https://github.com", proposal=11, listed=False)
    assert (only.view.title, only.view.status, only.create) == (view.UNLISTED_TITLE, "completed", False)


def test_web_base() -> None:
    assert web_base("https://api.github.com") == "https://github.com"
    assert web_base("https://ghe.example/api/v3/") == "https://ghe.example"

"""The drainer's notice: which one a run gets (from its records), what it says, and the outage retry it uses."""

from typing import Any

import pytest

from ddra.approval import handover, outcome, proposal
from ddra.approval.next_steps import NEXT_STEP
from ddra.github.client import GitHubClient
from ddra.workflows import durable_retry, notice_ids
from ddra.workflows.notice_workflow import HANDOVER, NONE, OUTCOME, choose
from tests.fakes import FakeGitHub

RUN = "ddra:v1:acme/widget:7:4f2c0e1d9b8a7c6d5e4f3a2b1c0d9e8f7a6b5c4d"
BOT = "ddra-app[bot]"
INSTANCE = "a1b2c3d4e5f6"
SHA = "0123456789abcdef" * 4


def _facts(**over: Any) -> dict[str, Any]:
    base = {"state": "FAILED", "reason": "workflow_error", "proposed": False, "checked_out": True}
    return {**base, "publishing": False, **over}


def test_a_posted_proposal_is_edited() -> None:
    assert choose(_facts(proposed=True), 42) == OUTCOME
    assert choose(_facts(publishing=True, state="NEEDS_HUMAN"), 42) == OUTCOME  # also after a push


@pytest.mark.parametrize(
    ("over", "kind"),
    [
        ({}, HANDOVER),
        ({"state": "NEEDS_HUMAN", "reason": "workflow_stalled"}, HANDOVER),
        ({"publishing": True}, NONE),  # the push had started: a "not pushed" line could be false
        ({"checked_out": False}, NONE),  # PR-load or checkout trouble: the operator's
        ({"proposed": True}, NONE),  # a proposal may be up though none was found: never "no proposal posted"
        ({"state": "CANCELLED"}, NONE),
        ({"reason": ""}, NONE),
    ],
)
def test_the_hand_over_follows_pr_runs_rules(over: dict[str, Any], kind: str) -> None:
    assert choose(_facts(**over), None) == kind


def test_the_ids_are_the_run_id_plus_a_suffix_no_run_id_has() -> None:
    assert notice_ids.notice_id(RUN) == f"{RUN}:notice:0"
    assert notice_ids.notice_id(RUN, 3) == f"{RUN}:notice:3"
    assert notice_ids.op_key(RUN) == f"{RUN}:notice"
    assert notice_ids.notice_id(RUN, 3).startswith(notice_ids.prefix(RUN))
    assert not notice_ids.notice_id(f"{RUN}:g1").startswith(notice_ids.prefix(RUN))


def test_a_workflow_id_names_its_run() -> None:
    assert notice_ids.run_of(notice_ids.notice_id(RUN, 2)) == RUN
    assert notice_ids.run_of(RUN) == RUN
    assert notice_ids.run_of(f"{RUN}:g1") == f"{RUN}:g1"
    assert notice_ids.run_of("x:notice:abc") == "x:notice:abc"


def test_a_retired_runs_outcome_says_ddra_was_upgraded() -> None:
    body = outcome.render(RUN, "FAILED", "workflow_version_retired")
    assert "### ddra: run ended (FAILED)" in body
    assert "Reason: `workflow_version_retired`" in body
    assert "Next step: Push a new commit, or close and reopen the PR, to get a new run." in body
    assert "ddra was upgraded while this run was in flight, and the new version cannot continue it." in body
    assert "hit an error" not in body
    assert "no longer read" in body
    assert "/ddra retry" not in body  # no such command


def test_a_retired_runs_hand_over_says_ddra_was_upgraded() -> None:
    body = handover.render(RUN, "FAILED", "workflow_version_retired", instance=INSTANCE)
    assert "ddra was upgraded while this run was in flight" in body
    assert f"Next step: {NEXT_STEP['workflow_version_retired']}" in body
    assert "/ddra approve" not in body


def test_a_cancelled_run_is_not_said_to_have_hit_an_error() -> None:
    body = outcome.render(RUN, "FAILED", "workflow_cancelled")
    assert "was cancelled, so the run stopped. Nothing was pushed by this run." in body
    assert "hit an error" not in body


def test_other_endings_keep_their_states_line() -> None:
    assert outcome.WHAT_NEXT["FAILED"] in outcome.render(RUN, "FAILED", "workflow_error")
    assert outcome.WHAT_NEXT["NEEDS_HUMAN"] in outcome.render(RUN, "NEEDS_HUMAN", "workflow_stalled")


def test_until_clear_retries_an_unclear_status_then_gives_up() -> None:
    slept: list[float] = []
    answers = iter(["UNKNOWN", "UNKNOWN", "CONFIRMED"])
    assert durable_retry.until_clear(lambda: next(answers), sleep=slept.append) == "CONFIRMED"
    assert slept == list(durable_retry.OUTAGE_DELAYS_S[:2])
    slept.clear()
    assert durable_retry.until_clear(lambda: "UNKNOWN", sleep=slept.append) == "UNKNOWN"
    assert slept == list(durable_retry.OUTAGE_DELAYS_S)
    assert durable_retry.until_clear(lambda: "REJECTED", sleep=slept.append) == "REJECTED"


def test_a_proposal_is_found_by_run_instance_and_bot_whatever_its_hash() -> None:
    fake = FakeGitHub(author=BOT)
    fake.seed_pr("acme/widget", number=7)
    gh = GitHubClient(fake.client())
    path = "/repos/acme/widget/issues/7/comments"
    other = proposal.marker(RUN, SHA, "zzzzzzzz9999")  # an earlier run instance under the same run id
    gh.post(path, {"body": other + "\nold"})
    mine = gh.post(path, {"body": proposal.marker(RUN, SHA, INSTANCE) + "\nnew"})
    found = proposal.find_run_proposal(gh, "acme/widget", 7, RUN, author=BOT, instance=INSTANCE)
    assert found is not None
    assert found["id"] == mine["id"]
    assert proposal.find_run_proposal(gh, "acme/widget", 7, RUN, author="someone", instance=INSTANCE) is None
    with pytest.raises(ValueError, match="bot login"):
        proposal.find_run_proposal(gh, "acme/widget", 7, RUN, author=None, instance=INSTANCE)

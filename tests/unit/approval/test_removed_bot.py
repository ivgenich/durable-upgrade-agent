"""A bot taken off the operator's list: a proposal on its PR can no longer be approved, at the wait or at the check
right before the push; a reject still counts. The same as a repo taken off the list."""

import inspect
from typing import Any

import pytest

from ddra.approval.decision import Decision, find_decision
from ddra.core.repo_settings import RepoEntry, RepoPolicy
from ddra.core.update_bots import DEFAULT_UPDATE_BOTS
from ddra.workflows import github_steps, runtime
from tests.unit.approval.conftest import PATCH_SHA, REPO, World

BOT = "acme-updates[bot]"
LISTED = DEFAULT_UPDATE_BOTS | {BOT}
APPROVE = f"/ddra approve {PATCH_SHA[:12]}"


@pytest.fixture
def proposal(world: World) -> int:
    world.fake.repo(REPO).pulls[1].author = BOT
    return world.propose()


def _decide(world: World, proposal: int, bots: frozenset[str], last_wins: bool) -> Decision:
    return find_decision(
        world.gh,
        REPO,
        1,
        proposal_comment_id=proposal,
        patch_sha256=PATCH_SHA,
        expected_head=world.head,
        last_wins=last_wins,
        bots=bots,
    )


@pytest.mark.parametrize("last_wins", [False, True])
def test_nobody_may_approve_for_a_bot_off_the_list(world: World, proposal: int, last_wins: bool) -> None:
    world.fake.add_comment(1, APPROVE, user="alice")
    assert _decide(world, proposal, LISTED, last_wins).kind == "approved"
    decision = _decide(world, proposal, DEFAULT_UPDATE_BOTS, last_wins)
    assert decision.kind == "pending"
    assert "not an update bot of this repo: nobody may approve" in decision.ignored[0]


def test_a_reject_still_counts(world: World, proposal: int) -> None:
    world.fake.add_comment(1, "/ddra reject", user="alice")
    assert _decide(world, proposal, DEFAULT_UPDATE_BOTS, False).kind == "rejected"


@pytest.mark.parametrize(("extra", "kind"), [([BOT], "approved"), (None, "pending")])
def test_the_runs_approval_step_passes_the_repos_bots(
    world: World, proposal: int, monkeypatch: pytest.MonkeyPatch, extra: list[str] | None, kind: str
) -> None:
    world.fake.add_comment(1, APPROVE, user="alice")
    unused: Any = None
    policy = RepoPolicy(repos={REPO: RepoEntry(extra_update_bots=extra)}, names=(REPO,))
    rt = runtime.Runtime(unused, unused, "", github=lambda _repo: world.gh, repo_policy=policy)
    monkeypatch.setattr(runtime, "_current", rt)
    step = inspect.unwrap(github_steps.decision_step)
    assert step(REPO, 1, proposal, PATCH_SHA, world.head)["kind"] == kind

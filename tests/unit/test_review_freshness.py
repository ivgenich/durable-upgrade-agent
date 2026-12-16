"""review_step counts only reviews GitHub dated after this run's proposal (live 2026-12-16, ddra-scratch#2: a review
from 13 Dec named the commit id a new run pushed on 16 Dec and ended that run approved). With no proposal (a run that
recorded `auto`) no review counts."""

from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.workflows import github_steps, runtime
from tests.fakes import FakeGitHub
from tests.fakes.github_state import Review

REPO, BOT = "acme/widget", "ddra-app[bot]"
BRANCH = "dependabot/npm_and_yarn/js-yaml-4.1.0"


@pytest.fixture
def fake() -> FakeGitHub:
    fake = FakeGitHub(author=BOT)
    fake.seed_pr(REPO, branch=BRANCH)
    fake.set_role("mona", "write")
    gh = GitHubClient(fake.client())
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", github=lambda _r: gh))
    return fake


def _review_step(*args: Any) -> str:
    return str(github_steps.review_step.__wrapped__(*args))  # type: ignore[attr-defined]


def _old_review(fake: FakeGitHub, commit: str, at: str) -> None:
    """An approving review GitHub dated `at` that names `commit` (the fake cannot give two commits one id)."""
    fake.repo(REPO).reviews.setdefault(1, []).append(Review(fake.state.tick(), "APPROVED", "", "mona", commit, at))


def test_a_review_dated_before_the_proposal_and_our_commit_does_not_count(fake: FakeGitHub) -> None:
    old_at = fake.state.now()
    proposal = fake.add_comment(1, "<!-- ddra:proposal run=r sha=s instance=abcdef012345 -->\n", user=BOT)
    ours = fake.push_external(BRANCH).oid  # dated by the fake's clock, after the proposal
    _old_review(fake, ours, old_at)
    assert _review_step(REPO, 1, ours, proposal.id) == "none"
    fake.add_review(1, "APPROVED", user="mona")
    assert _review_step(REPO, 1, ours, proposal.id) == "approved"


def test_with_no_proposal_no_review_counts(fake: FakeGitHub) -> None:
    """A run that recorded `auto` posted no proposal: there is no time of ours to bound a review, so even a fresh
    review does not end the run approved (it ends review_timeout for a human)."""
    old_at = fake.state.now()
    ours = fake.push_external(BRANCH).oid
    _old_review(fake, ours, old_at)
    assert _review_step(REPO, 1, ours) == "none"
    fake.add_review(1, "APPROVED", user="mona")
    assert _review_step(REPO, 1, ours) == "none"


def test_a_review_dated_after_the_commit_but_before_the_proposal_does_not_count(fake: FakeGitHub) -> None:
    """GitHub can give a recreated identical commit the old id and date: the commit's date bounds nothing, the
    proposal's date does."""
    ours = fake.push_external(BRANCH).oid
    _old_review(fake, ours, fake.state.now())
    proposal = fake.add_comment(1, "<!-- ddra:proposal run=r sha=s instance=abcdef012345 -->\n", user=BOT)
    assert _review_step(REPO, 1, ours, proposal.id) == "none"


def test_a_deleted_proposal_counts_no_review(fake: FakeGitHub) -> None:
    proposal = fake.add_comment(1, "<!-- ddra:proposal run=r sha=s instance=abcdef012345 -->\n", user=BOT)
    ours = fake.push_external(BRANCH).oid
    fake.add_review(1, "APPROVED", user="mona")
    assert _review_step(REPO, 1, ours, proposal.id) == "approved"
    fake.repo(REPO).comments[1].clear()
    assert _review_step(REPO, 1, ours, proposal.id) == "none"

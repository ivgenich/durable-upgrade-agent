import pytest

from ddra.github import observe
from ddra.github.client import GitHubClient
from ddra.github.observe import ListCutError, ci_status, list_all, review_state, workflow_risk
from tests.fakes import FakeGitHub

REPO = "acme/widget"
BRANCH = "dependabot/npm_and_yarn/js-yaml-4.1.0"
PRT = "on:\n  pull_request_target:\n    types: [opened]\njobs: {}\n"
SAFE = "on: [push, pull_request]  # not pull_request_target\njobs: {}\n"
WF_RUN = "on:\n  workflow_run:\n    workflows: [CI]\n"


@pytest.fixture
def fake() -> FakeGitHub:
    fake = FakeGitHub()
    base = {
        "package.json": "{}\n",
        ".github/workflows/ci.yml": SAFE,
        ".github/workflows/label.yaml": PRT,
        ".github/workflows/deploy.yml": WF_RUN,
        ".github/workflows/README.md": "pull_request_target\n",
    }
    fake.seed_pr(REPO, branch=BRANCH, base_files=base)
    return fake


def test_ci_none_pending_failure_success(fake: FakeGitHub) -> None:
    gh, sha = GitHubClient(fake.client()), fake.repo().branches[BRANCH]
    fake.repo().check_runs.clear()  # a repo with no CI: the fake queues none
    assert ci_status(gh, REPO, sha) == {"state": "none", "failing": []}
    fake.add_check_run(sha, "test", status="in_progress")
    fake.add_check_run(sha, "lint", conclusion="skipped")
    assert ci_status(gh, REPO, sha)["state"] == "pending"
    fake.repo().check_runs[sha][0].status, fake.repo().check_runs[sha][0].conclusion = "completed", "success"
    fake.set_status(sha, "ci/legacy", "pending")
    assert ci_status(gh, REPO, sha)["state"] == "pending"
    fake.set_status(sha, "ci/legacy", "success")
    assert ci_status(gh, REPO, sha) == {"state": "success", "failing": []}
    fake.add_check_run(sha, "build", conclusion="timed_out")
    fake.set_status(sha, "ci/legacy", "error")
    assert ci_status(gh, REPO, sha) == {"state": "failure", "failing": ["build", "ci/legacy"]}


def test_ci_paginates_check_runs(fake: FakeGitHub) -> None:
    gh, sha = GitHubClient(fake.client()), fake.repo().branches[BRANCH]
    for i in range(150):
        fake.add_check_run(sha, f"job-{i}")
    fake.add_check_run(sha, "last", conclusion="failure")
    assert ci_status(gh, REPO, sha) == {"state": "failure", "failing": ["last"]}


def test_ci_paginates_commit_statuses(fake: FakeGitHub) -> None:
    gh, sha = GitHubClient(fake.client()), fake.repo().branches[BRANCH]
    fake.repo().check_runs.clear()
    for i in range(150):
        fake.set_status(sha, f"ci/ok-{i}", "success")
    fake.set_status(sha, "ci/last", "failure")
    assert ci_status(gh, REPO, sha) == {"state": "failure", "failing": ["ci/last"]}


def test_review_on_older_commit_not_counted(fake: FakeGitHub) -> None:
    gh = GitHubClient(fake.client())
    fake.set_role("alice", "write")
    old_head = fake.repo().pulls[1].head_sha
    fake.add_review(1, "APPROVED", user="alice")
    new_head = fake.push_external(BRANCH).oid
    assert review_state(gh, REPO, 1, new_head) == "none"
    assert review_state(gh, REPO, 1, old_head) == "approved"
    fake.add_review(1, "CHANGES_REQUESTED", user="bob")
    assert review_state(gh, REPO, 1, new_head) == "changes_requested"


def test_latest_review_per_user_wins(fake: FakeGitHub) -> None:
    gh, head = GitHubClient(fake.client()), fake.repo().pulls[1].head_sha
    fake.set_role("alice", "maintain")
    fake.add_review(1, "CHANGES_REQUESTED", user="alice")
    fake.add_review(1, "APPROVED", user="alice")
    fake.add_review(1, "COMMENTED", user="alice")
    assert review_state(gh, REPO, 1, head) == "approved"


def test_approval_without_write_access_not_counted(fake: FakeGitHub) -> None:
    gh, head = GitHubClient(fake.client()), fake.repo().pulls[1].head_sha
    fake.set_role("rita", "read")
    fake.add_review(1, "APPROVED", user="rita")
    fake.add_review(1, "APPROVED", user="stranger")  # no role at all
    assert review_state(gh, REPO, 1, head) == "none"
    fake.set_role("mona", "write")
    fake.add_review(1, "APPROVED", user="mona")
    assert review_state(gh, REPO, 1, head) == "approved"


def test_workflow_risk_flags_pull_request_target(fake: FakeGitHub) -> None:
    gh = GitHubClient(fake.client())
    assert workflow_risk(gh, REPO, "main") == [
        ".github/workflows/deploy.yml: workflow_run",
        ".github/workflows/label.yaml: pull_request_target",
    ]


def test_workflow_risk_without_workflows_dir() -> None:
    fake = FakeGitHub()
    fake.seed_pr(REPO, branch=BRANCH)
    assert workflow_risk(GitHubClient(fake.client()), REPO, "main") == []


def test_with_since_a_review_dated_earlier_does_not_count(fake: FakeGitHub) -> None:
    """Live 2026-12-16 (ddra-scratch#2): a review left on 13 Dec named the same commit id as the commit a new run
    pushed on 16 Dec, and ended that run approved. With `since`, only a review GitHub dated later counts."""
    gh, head = GitHubClient(fake.client()), fake.repo().pulls[1].head_sha
    fake.set_role("alice", "write")
    old = fake.add_review(1, "APPROVED", user="alice")
    since = fake.state.now()
    assert review_state(gh, REPO, 1, head) == "approved"  # no `since`: as before
    assert review_state(gh, REPO, 1, head, since=since) == "none"
    assert review_state(gh, REPO, 1, head, since=old.submitted_at) == "none"  # the same second is not later
    fake.add_review(1, "APPROVED", user="alice")
    assert review_state(gh, REPO, 1, head, since=since) == "approved"


def test_with_an_unreadable_since_or_review_date_nothing_counts(fake: FakeGitHub) -> None:
    gh, head = GitHubClient(fake.client()), fake.repo().pulls[1].head_sha
    fake.set_role("alice", "write")
    review = fake.add_review(1, "APPROVED", user="alice")
    assert review_state(gh, REPO, 1, head, since="not a time") == "none"
    review.submitted_at = ""
    assert review_state(gh, REPO, 1, head, since="2000-01-01T00:00:00Z") == "none"


def test_a_list_past_the_page_limit_raises_only_for_a_caller_that_asks(
    fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(observe, "MAX_PAGES", 2)
    monkeypatch.setattr(observe, "PER_PAGE", 3)
    gh, path = GitHubClient(fake.client()), f"/repos/{REPO}/issues/1/comments"
    for i in range(5):
        fake.add_comment(1, f"c{i}", user="mona")
    assert len(list(list_all(gh, path, cut=True))) == 5  # the last page is not full: this is all of it
    for i in range(3):
        fake.add_comment(1, f"d{i}", user="mona")
    assert len(list(list_all(gh, path))) == 6  # as before: the list just ends
    with pytest.raises(ListCutError):
        list(list_all(gh, path, cut=True))

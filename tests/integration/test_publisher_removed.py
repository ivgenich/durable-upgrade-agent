"""RA-04: our write landed (its answer lost), then a maintainer took the branch back to the head we wrote against in
a way other than one plain force-push. The retry must find our commit in the activity log and stop, not make a
second commit object for the same op key. Counted from the fake's journal."""

import pytest

from ddra.github.client import GitHubClient
from ddra.github.commits import CommitRequest
from ddra.publish.ledger import Status
from ddra.publish.publisher import publish
from ddra.storage.db import Conn
from tests.fakes import FakeGitHub
from tests.integration.test_publisher import REPO, _commits, _setup
from tests.integration.test_publisher import fake as fake  # the in-process fake GitHub (fixture)

pytestmark = pytest.mark.integration


def _lost_write(conn: Conn, fake: FakeGitHub) -> tuple[GitHubClient, CommitRequest, str]:
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    [ours] = fake.journal.writes_of("commit", "run-1:commit:1")
    return gh, req, str(ours.oid)


def test_a_push_on_top_then_a_force_push_back_makes_no_second_commit_object(conn: Conn, fake: FakeGitHub) -> None:
    gh, req, _ = _lost_write(conn, fake)
    fake.push_external(req.branch, {"src/other.js": "x\n"}, message="maintainer commit")  # `before` here is ours
    fake.repo(REPO).move_branch(req.branch, req.expected_head)  # force-push back: `before` is their commit
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "commit_removed")
    assert _commits(fake) == 1


def test_a_branch_deleted_and_recreated_makes_no_second_commit_object(conn: Conn, fake: FakeGitHub) -> None:
    gh, req, ours = _lost_write(conn, fake)
    repo = fake.repo(REPO)
    del repo.branches[req.branch]  # git push origin :branch, then push it again at the old head
    deletion = {
        "ref": f"refs/heads/{req.branch}",
        "before": ours,
        "after": "0" * 40,
        "activity_type": "branch_deletion",
    }
    repo.activity.append({"id": len(repo.activity) + 1, **deletion})
    repo.move_branch(req.branch, req.expected_head)  # branch_creation, `before` None
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "commit_removed")
    assert _commits(fake) == 1

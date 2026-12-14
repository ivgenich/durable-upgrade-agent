"""Publisher against the in-process fake GitHub. Duplicates are counted from the fake's journal, not our ledger."""

import httpx
import pytest

from ddra.github.client import GitHubClient
from ddra.github.commits import CommitRequest, create_commit
from ddra.github.errors import RateLimitedError
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.publish.publisher import MAX_ATTEMPTS, publish
from ddra.storage.db import Conn
from tests.fakes import FakeGitHub
from tests.fakes.wire import API

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub()


def _setup(conn: Conn, fake: FakeGitHub) -> tuple[GitHubClient, CommitRequest]:
    pr = fake.seed_pr(REPO)
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES ('run-1', %s, 1, %s, 'b', 'PUBLISHING')",
        (REPO, pr.head_sha),
    )
    conn.commit()
    req = CommitRequest(
        repo=REPO,
        branch=pr.head_ref,
        expected_head=pr.head_sha,
        headline="Fix code for js-yaml 4",
        op_key="run-1:commit:1",
        additions={"src/config.js": b"module.exports = 1\n"},
        author="ddra-app[bot]",
    )
    return GitHubClient(fake.client()), req


def _commits(fake: FakeGitHub) -> int:
    return len(fake.journal.writes_of("commit", "run-1:commit:1"))


def test_clean_publish(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    result = publish(conn, gh, "run-1", req)
    assert result.status is Status.CONFIRMED
    assert _commits(fake) == 1


def test_lost_response_is_reconciled_not_resent(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN  # the caller backs off, then calls again
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.CONFIRMED, "reconciled")
    assert _commits(fake) == 1


def test_lost_response_with_stale_commit_list_reads_the_head_itself(conn: Conn, fake: FakeGitHub) -> None:
    _, req = _setup(conn, fake)

    def stale_list(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == f"/repos/{REPO}/commits":
            return httpx.Response(200, json=[])  # the list page does not show our commit (lag, or past page 1)
        return fake.handle(request)

    gh = GitHubClient(httpx.Client(transport=httpx.MockTransport(stale_list), base_url=API))
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    result = publish(conn, gh, "run-1", req)
    head = fake.repo(REPO).branches[req.branch]
    assert (result.status, result.reason, result.sha) == (Status.CONFIRMED, "reconciled", head)
    entry = ledger.get(conn, req.op_key)
    assert entry is not None
    assert entry.status is Status.CONFIRMED
    assert _commits(fake) == 1


def test_server_error_returns_unknown_and_the_next_call_reconciles_first(conn: Conn, fake: FakeGitHub) -> None:
    """No tight retry loop: an unclear write is handed back to the caller, which backs off durably (F4)."""
    gh, req = _setup(conn, fake)
    fake.faults.fail_before_apply("graphql.*")
    first = publish(conn, gh, "run-1", req)
    assert (first.status, first.reason) == (Status.UNKNOWN, "write_unclear")
    assert _commits(fake) == 0
    second = publish(conn, gh, "run-1", req)
    assert (second.status, second.reason) == (Status.CONFIRMED, "created")
    assert _commits(fake) == 1


def test_stale_data_returns_unknown_instead_of_rewriting_at_once(conn: Conn, fake: FakeGitHub) -> None:
    _, req = _setup(conn, fake)

    def stale(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql":
            return httpx.Response(200, json={"data": None, "errors": [{"type": "STALE_DATA", "message": "lag"}]})
        return fake.handle(request)

    gh = GitHubClient(httpx.Client(transport=httpx.MockTransport(stale), base_url=API))
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.UNKNOWN, "stale_head")
    entry = ledger.get(conn, req.op_key)
    assert entry is not None
    assert (entry.status, entry.attempts) == (Status.UNKNOWN, 1)


def test_a_forged_trailer_commit_by_someone_else_is_not_ours(conn: Conn, fake: FakeGitHub) -> None:
    """L1: a writer who copies our trailer onto the expected head does not get a CONFIRMED ledger entry."""
    gh, req = _setup(conn, fake)
    fake.push_external(req.branch, files={"x.js": "1\n"}, repo=REPO, message=f"x\n\n{req.trailer}", author="mallory")
    result = publish(conn, gh, "run-1", req)
    assert result.status is Status.REJECTED
    assert _commits(fake) == 0


def test_branch_moved_by_someone_else_is_never_written(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.push_external(req.branch, files={"README.md": "changed by a human\n"}, repo=REPO)
    result = publish(conn, gh, "run-1", req)
    assert result.status is Status.REJECTED
    assert _commits(fake) == 0


def test_second_call_after_success_does_nothing(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    first = publish(conn, gh, "run-1", req)
    second = publish(conn, gh, "run-1", req)
    assert second.sha == first.sha
    assert _commits(fake) == 1


def test_crash_after_commit_before_ledger_update(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    ledger.record_intent(
        conn, op_key=req.op_key, run_id="run-1", repo=REPO, branch=req.branch, parent_sha=req.expected_head
    )
    assert create_commit(gh, req).kind == "created"  # the write landed, then the process "died"
    result = publish(conn, gh, "run-1", req)  # restart
    assert (result.status, result.reason) == (Status.CONFIRMED, "reconciled")
    assert _commits(fake) == 1


def test_rate_limit_leaves_the_intent_for_a_later_retry(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.faults.rate_limit("graphql.*", retry_after=5)
    with pytest.raises(RateLimitedError) as info:
        publish(conn, gh, "run-1", req)
    assert info.value.retry_after_s == 5
    assert _commits(fake) == 0
    assert publish(conn, gh, "run-1", req).status is Status.CONFIRMED
    assert _commits(fake) == 1


@pytest.mark.parametrize(
    ("committer", "verified"),
    [("mallory", True), ("web-flow", False)],
    ids=["pushed-not-by-github", "unsigned"],
)
def test_a_trailer_commit_with_our_author_login_but_not_made_by_github_is_not_ours(
    conn: Conn, fake: FakeGitHub, committer: str, verified: bool
) -> None:
    """L1: a writer can get our bot as the author login (its noreply e-mail), but not GitHub as the committer and
    signer of a createCommitOnBranch commit."""
    gh, req = _setup(conn, fake)
    forged = f"x\n\n{req.trailer}"
    fake.push_external(
        req.branch,
        {"x.js": "1\n"},
        repo=REPO,
        message=forged,
        author="ddra-app[bot]",
        committer=committer,
        verified=verified,
    )
    assert publish(conn, gh, "run-1", req).status is Status.REJECTED
    assert _commits(fake) == 0


def test_our_own_commit_on_another_parent_is_not_ours(conn: Conn, fake: FakeGitHub) -> None:
    """L1: the parent must be the head we wrote against, even for a commit that is otherwise exactly ours."""
    gh, req = _setup(conn, fake)
    other = fake.repo(REPO).commits[req.expected_head].parents[0]
    fake.push_external(
        req.branch, {"x.js": "1\n"}, repo=REPO, message=f"x\n\n{req.trailer}", author="ddra-app[bot]", parent=other
    )
    assert publish(conn, gh, "run-1", req).status is Status.REJECTED


def test_endless_server_errors_hand_over_to_a_human(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.faults.fail_before_apply("graphql.*", times=None)
    calls = 1
    while (result := publish(conn, gh, "run-1", req)).status is Status.UNKNOWN:
        calls += 1
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "attempts_exhausted")
    assert calls == MAX_ATTEMPTS + 1  # each write was its own call, so the caller's backoff sits between them
    assert _commits(fake) == 0

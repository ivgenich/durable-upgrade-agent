"""Publisher against the in-process fake GitHub. Duplicates are counted from the fake's journal, not our ledger."""

import httpx
import pytest

from ddra.github.client import GitHubClient
from ddra.github.commits import CommitRequest, create_commit
from ddra.github.errors import RateLimitedError, RequestRejectedError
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


# R1-01: GitHub's own timeout message arrives as HTTP 200 with an error that has no `type`.
UNTYPED = {
    "data": None,
    "errors": [{"message": "Something went wrong while executing your query. This may be the result of a timeout."}],
}


def _untyped_answer(fake: FakeGitHub, *, apply_first: bool) -> GitHubClient:
    sent = {"n": 0}

    def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql" and sent["n"] == 0:
            sent["n"] += 1
            if apply_first:
                fake.handle(request)  # GitHub applied the mutation, then cut the answer
            return httpx.Response(200, json=UNTYPED)
        return fake.handle(request)

    return GitHubClient(httpx.Client(transport=httpx.MockTransport(transport), base_url=API))


def test_an_untyped_graphql_error_after_the_write_landed_is_reconciled(conn: Conn, fake: FakeGitHub) -> None:
    _, req = _setup(conn, fake)
    gh = _untyped_answer(fake, apply_first=True)
    first = publish(conn, gh, "run-1", req)
    assert (first.status, first.reason) == (Status.UNKNOWN, "write_unclear")
    second = publish(conn, gh, "run-1", req)
    assert (second.status, second.reason) == (Status.CONFIRMED, "reconciled")
    assert _commits(fake) == 1
    assert second.sha is not None
    assert ledger.is_our_commit(conn, second.sha)


def test_an_untyped_graphql_error_with_nothing_landed_is_retried(conn: Conn, fake: FakeGitHub) -> None:
    _, req = _setup(conn, fake)
    gh = _untyped_answer(fake, apply_first=False)
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    second = publish(conn, gh, "run-1", req)
    assert (second.status, second.reason) == (Status.CONFIRMED, "created")
    assert _commits(fake) == 1


@pytest.mark.parametrize("kind", ["FORBIDDEN", "NOT_FOUND", "UNPROCESSABLE", "INSUFFICIENT_SCOPES"])
def test_a_known_refusal_is_final(conn: Conn, fake: FakeGitHub, kind: str) -> None:
    _, req = _setup(conn, fake)

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql":
            return httpx.Response(200, json={"data": None, "errors": [{"type": kind, "message": "no"}]})
        return fake.handle(request)

    gh = GitHubClient(httpx.Client(transport=httpx.MockTransport(refuse), base_url=API))
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "write_refused")


@pytest.mark.parametrize(
    "answer", [b"<html>502 Bad Gateway</html>", b"[]", b"null", b'{"data": {"createCommitOnBranch": null}}']
)
def test_an_unreadable_200_to_the_write_is_unclear(conn: Conn, fake: FakeGitHub, answer: bytes) -> None:
    # V1-02 on the write path: the answer may hide a landed commit, so the next call reconciles first.
    _, req = _setup(conn, fake)

    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql":
            return httpx.Response(200, content=answer, headers={"content-type": "application/json"})
        return fake.handle(request)

    gh = GitHubClient(httpx.Client(transport=httpx.MockTransport(broken), base_url=API))
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.UNKNOWN, "write_unclear")
    assert _commits(fake) == 0


@pytest.mark.parametrize("newer", [29, 31, 120])
def test_our_commit_under_many_newer_commits_is_found(conn: Conn, fake: FakeGitHub, newer: int) -> None:
    # R1-04: the newest-30 list and the head do not reach our commit; the comparison from the expected head does.
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    ours = fake.journal.writes_of("commit", req.op_key)[0].oid
    for i in range(newer):
        fake.push_external(req.branch, {f"f{i}.txt": "x\n"}, repo=REPO, author="maintainer", committer="maintainer")
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason, result.sha) == (Status.CONFIRMED, "reconciled", ours)
    assert _commits(fake) == 1


def test_a_lost_answer_then_a_force_push_back_makes_no_second_commit_object(conn: Conn, fake: FakeGitHub) -> None:
    """V1-01: our write landed (its answer lost), someone force-pushed the branch back to the head we wrote against,
    and the retry found nothing on the branch. It now finds our commit in the force-push log and stops."""
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    [first] = fake.journal.writes_of("commit", "run-1:commit:1")
    fake.repo(REPO).move_branch(req.branch, req.expected_head)  # git push --force to the old head
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "commit_removed")
    assert _commits(fake) == 1  # one commit object for the operation, ever
    entry = ledger.get(conn, "run-1:commit:1")
    assert entry is not None
    assert first.oid in (entry.last_error or "")


def test_a_lost_answer_with_nothing_landed_is_still_written_once(conn: Conn, fake: FakeGitHub) -> None:
    """The common case the log check must not break: a 502 before anything landed, then a retry that writes."""
    gh, req = _setup(conn, fake)
    fake.faults.fail_before_apply("graphql.*", status=502)
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.CONFIRMED, "created")
    assert _commits(fake) == 1


def test_an_unreadable_activity_log_stops_a_retry(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    fake.repo(REPO).move_branch(req.branch, req.expected_head)
    fake.faults.fail_before_apply("rest.list_activity", status=404)
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "reconcile_unavailable")
    assert _commits(fake) == 1


def _old_force_push(fake: FakeGitHub, branch: str, sha: str) -> None:
    """A force-push in the log whose `before` commit GitHub no longer has (garbage-collected long ago)."""
    fake.repo(REPO).activity.insert(
        0, {"id": 0, "ref": f"refs/heads/{branch}", "before": sha, "after": "0" * 40, "activity_type": "force_push"}
    )


def test_a_gone_commit_in_the_log_is_not_ours(conn: Conn, fake: FakeGitHub) -> None:
    """An old force-push whose `before` is gone (GitHub answers 422/404 for it) is skipped, not a hand-over."""
    gh, req = _setup(conn, fake)
    fake.faults.fail_before_apply("graphql.*", status=502)
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    _old_force_push(fake, req.branch, "f" * 40)
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.CONFIRMED, "created")
    assert _commits(fake) == 1


def test_a_gone_commit_does_not_hide_ours(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    _old_force_push(fake, req.branch, "f" * 40)
    fake.repo(REPO).move_branch(req.branch, req.expected_head)
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "commit_removed")
    assert _commits(fake) == 1


def test_reconcile_only_never_writes_and_still_confirms_a_landed_commit(conn: Conn, fake: FakeGitHub) -> None:
    """write=False: the approval could not be read again before this retry (pr_workflow._publish)."""
    gh, req = _setup(conn, fake)
    fake.faults.fail_before_apply("graphql.*")  # the write did not land; its answer was unclear
    assert publish(conn, gh, "run-1", req).reason == "write_unclear"
    for _ in range(3):
        unread = publish(conn, gh, "run-1", req, write=False)
        assert (unread.status, unread.reason) == (Status.UNKNOWN, "not_read_again")
    assert _commits(fake) == 0  # never written unread
    assert publish(conn, gh, "run-1", req).status is Status.CONFIRMED  # read again: the write goes out
    assert _commits(fake) == 1


def test_reconcile_only_recognises_a_write_that_landed(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    landed = publish(conn, gh, "run-1", req, write=False)
    assert (landed.status, landed.reason) == (Status.CONFIRMED, "reconciled")
    assert _commits(fake) == 1


def test_a_refused_branch_stays_refused_when_it_comes_back(conn: Conn, fake: FakeGitHub) -> None:
    """REJECTED is final: the branch moved, so this run's write was refused. The branch being force-pushed back to
    the expected head must not bring the write back."""
    gh, req = _setup(conn, fake)
    fake.push_external(req.branch, {"x.js": "1\n"}, repo=REPO, author="maintainer", committer="maintainer")
    refused = publish(conn, gh, "run-1", req)
    assert (refused.status, refused.reason) == (Status.REJECTED, "branch_moved")
    fake.repo(REPO).move_branch(req.branch, req.expected_head)
    again = publish(conn, gh, "run-1", req)
    assert (again.status, again.reason) == (Status.REJECTED, "already_decided")
    assert _commits(fake) == 0


def test_a_hand_over_stays_a_hand_over_when_the_write_would_work_now(conn: Conn, fake: FakeGitHub) -> None:
    """NEEDS_HUMAN is final: GitHub refused the write once and a person has the run. A later call must not write."""
    _, req = _setup(conn, fake)
    sent = {"n": 0}

    def refuse_once(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/graphql" and sent["n"] == 0:
            sent["n"] += 1
            return httpx.Response(200, json={"data": None, "errors": [{"type": "FORBIDDEN", "message": "no"}]})
        return fake.handle(request)

    gh = GitHubClient(httpx.Client(transport=httpx.MockTransport(refuse_once), base_url=API))
    assert publish(conn, gh, "run-1", req).reason == "write_refused"
    again = publish(conn, gh, "run-1", req)
    assert (again.status, again.reason) == (Status.NEEDS_HUMAN, "already_decided")
    assert _commits(fake) == 0


def test_a_branch_deleted_before_the_write_gets_no_write(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.delete_branch(req.branch)
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason, result.stopped) == (Status.UNKNOWN, "branch_gone", True)
    assert _commits(fake) == 0


@pytest.mark.parametrize("on_top", [0, 1])
def test_a_commit_that_landed_before_its_branch_was_deleted_is_confirmed(
    conn: Conn, fake: FakeGitHub, on_top: int
) -> None:
    """The write's answer was lost, then the branch was deleted. The activity log names our commit, and it is read."""
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    [ours] = fake.journal.writes_of("commit", req.op_key)
    for _ in range(on_top):
        fake.push_external(req.branch, {"x.js": "1\n"}, repo=REPO, author="maintainer", committer="maintainer")
    fake.delete_branch(req.branch)
    result = publish(conn, gh, "run-1", req, write=False)
    assert (result.status, result.sha, result.stopped) == (Status.CONFIRMED, ours.oid, False)
    assert _commits(fake) == 1


def test_a_landed_commit_is_found_when_the_log_does_not_show_the_deletion_yet(conn: Conn, fake: FakeGitHub) -> None:
    """Our commit is then only the `after` of our own push. Missing it would end the run as if nothing was pushed."""
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    [ours] = fake.journal.writes_of("commit", req.op_key)
    fake.delete_branch(req.branch)
    assert fake.repo(REPO).activity.pop()["activity_type"] == "branch_deletion"
    assert [e["after"] for e in fake.repo(REPO).activity][-1] == ours.oid
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.sha) == (Status.CONFIRMED, ours.oid)
    assert _commits(fake) == 1


def test_a_write_that_never_landed_on_a_deleted_branch_stops(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    fake.faults.fail_before_apply("graphql.*", status=502)
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    fake.delete_branch(req.branch)
    result = publish(conn, gh, "run-1", req)
    assert (result.reason, result.stopped) == ("branch_gone", True)
    assert _commits(fake) == 0


def test_a_deleted_branch_with_an_unreadable_log_goes_to_a_person(conn: Conn, fake: FakeGitHub) -> None:
    """A commit of ours may have landed unseen: not STALE, which would say the PR was only closed."""
    gh, req = _setup(conn, fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req).status is Status.UNKNOWN
    fake.delete_branch(req.branch)
    fake.faults.fail_before_apply("rest.list_activity", status=404)
    result = publish(conn, gh, "run-1", req)
    assert (result.status, result.reason) == (Status.NEEDS_HUMAN, "reconcile_unavailable")


@pytest.mark.parametrize(("route", "status"), [("rest.get_repo", 404), ("rest.get_ref", 403)])
def test_a_repo_we_cannot_read_is_not_a_deleted_branch(conn: Conn, fake: FakeGitHub, route: str, status: int) -> None:
    """The App uninstalled answers 404 for the branch too: that says nothing about the branch."""
    gh, req = _setup(conn, fake)
    fake.delete_branch(req.branch)
    fake.faults.fail_before_apply(route, status=status, times=None)
    with pytest.raises(RequestRejectedError):
        publish(conn, gh, "run-1", req)


def test_may_write_is_asked_after_the_reconcile_and_stops_only_the_write(conn: Conn, fake: FakeGitHub) -> None:
    gh, req = _setup(conn, fake)
    stopped = publish(conn, gh, "run-1", req, may_write=lambda: "PR is closed")
    assert (stopped.status, stopped.reason, stopped.stopped) == (Status.UNKNOWN, "PR is closed", True)
    entry = ledger.get(conn, req.op_key)
    assert entry is not None
    assert entry.attempts == 0
    fake.faults.drop_response_after_apply("graphql.*")
    assert publish(conn, gh, "run-1", req, may_write=lambda: None).status is Status.UNKNOWN
    landed = publish(conn, gh, "run-1", req, may_write=lambda: "PR is closed")
    assert landed.status is Status.CONFIRMED  # our commit is there: found before the question
    assert _commits(fake) == 1

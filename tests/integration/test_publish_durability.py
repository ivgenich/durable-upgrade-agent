"""Ledger changes are durable before the next GitHub call, and an unclear publish is UNKNOWN, never an error."""

from pathlib import Path

import httpx
import psycopg
import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.github.client import GitHubClient
from ddra.github.commits import CommitRequest
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.publish.publisher import publish
from ddra.storage.db import Conn
from ddra.workflows import github_steps, runtime
from tests.fakes import FakeGitHub
from tests.fakes.wire import API
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]
REPO = "acme/widget"
OP = "run-1:commit:1"


class KilledError(Exception):
    """Stands in for kill -9: nothing after it runs, and nothing uncommitted survives."""


def _url(conn: Conn) -> str:
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


@pytest.fixture
def fake(conn: Conn) -> FakeGitHub:
    gh = FakeGitHub()
    pr = gh.seed_pr(REPO)
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES ('run-1', %s, 1, %s, 'b', 'PUBLISHING')",
        (REPO, pr.head_sha),
    )
    conn.commit()
    return gh


def _req(fake: FakeGitHub) -> CommitRequest:
    pr = fake.repo(REPO).pulls[1]
    return CommitRequest(REPO, pr.head_ref, pr.head_sha, "Fix", OP, {"src/a.js": b"1\n"})


def test_crash_mid_publish_keeps_the_attempt_and_unknown_status(conn: Conn, fake: FakeGitHub) -> None:
    fake.faults.fail_before_apply("graphql.*")  # the write answers 502: unclear, so UNKNOWN, then reconcile
    commit_lists = 0

    def crash_on_reconcile(request: httpx.Request) -> httpx.Response:
        nonlocal commit_lists
        if request.method == "GET" and request.url.path == f"/repos/{REPO}/commits":
            commit_lists += 1
            if commit_lists == 2:  # the reconcile after the unclear write
                raise KilledError
        return fake.handle(request)

    gh = GitHubClient(httpx.Client(transport=httpx.MockTransport(crash_on_reconcile), base_url=API))
    worker = psycopg.connect(_url(conn))  # like publish_step: its own connection, not autocommit
    assert publish(worker, gh, "run-1", _req(fake)).status is Status.UNKNOWN  # handed back for a durable backoff
    with pytest.raises(KilledError):
        publish(worker, gh, "run-1", _req(fake))
    worker.rollback()  # the process died: whatever was not committed is gone
    worker.close()

    entry = ledger.get(conn, OP)
    conn.commit()
    assert entry is not None
    assert (entry.status, entry.attempts) == (Status.UNKNOWN, 1)


def test_rate_limited_write_does_not_use_up_an_attempt(conn: Conn, fake: FakeGitHub) -> None:
    fake.faults.rate_limit("graphql.*", times=None)
    gh = GitHubClient(fake.client())
    for _ in range(5):
        with pytest.raises(Exception, match="rate limited"):
            publish(conn, gh, "run-1", _req(fake))
    entry = ledger.get(conn, OP)
    assert entry is not None
    assert (entry.status, entry.attempts) == (Status.INTENT, 0)


@pytest.fixture
def configured(conn: Conn, fake: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ddra.github.retry.time.sleep", lambda _s: None)
    runtime.configure(
        runtime.Runtime(
            MockProvider([]),
            PriceTable.load(PRICE_FILE),
            _url(conn),
            github=lambda _repo: GitHubClient(fake.client()),
            work_dir=tmp_path / "runs",
        )
    )


def _step(fake: FakeGitHub) -> dict[str, object]:
    return _step_for(_req(fake))


def _step_for(req: CommitRequest) -> dict[str, object]:
    patch = {"src/a.js": "MQo="}
    result: dict[str, object] = github_steps.publish_step.__wrapped__(  # type: ignore[attr-defined]
        "run-1", REPO, req.branch, req.expected_head, patch, "Fix"
    )
    return result


def test_publish_step_reports_unknown_instead_of_raising(fake: FakeGitHub, configured: None) -> None:
    fake.faults.drop_response_after_apply("rest.*", times=None)  # every read of the branch times out
    assert _step(fake)["status"] == "UNKNOWN"
    fake.faults.clear()
    assert _step(fake)["status"] == "CONFIRMED"  # the next call reconciles
    assert len(fake.journal.writes_of("commit", OP)) <= 1


def test_publish_step_reports_unknown_when_the_database_is_down(
    fake: FakeGitHub, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(_url: str) -> Conn:
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(github_steps, "connect", down)
    assert _step(fake)["status"] == "UNKNOWN"


def test_a_deleted_branch_is_a_closed_pr_not_an_error(fake: FakeGitHub, configured: None) -> None:
    req = _req(fake)
    fake.delete_branch(req.branch)
    done = _step_for(req)
    assert done == {"status": "STALE", "sha": None, "reason": "PR is closed: its branch was deleted"}


def test_a_deleted_branch_our_commit_reached_is_confirmed(fake: FakeGitHub, configured: None) -> None:
    req = _req(fake)
    fake.faults.drop_response_after_apply("graphql.*")
    assert _step_for(req)["status"] == "UNKNOWN"
    fake.delete_branch(req.branch)
    done = _step_for(req)
    assert (done["status"], done["sha"]) == ("CONFIRMED", fake.journal.writes_of("commit", OP)[0].oid)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"state": "closed"}, "PR is closed"),
        ({"author": "mallory"}, "PR author is not an update bot of this repo"),
    ],
)
def test_the_pr_is_read_again_before_a_retried_write(
    fake: FakeGitHub, configured: None, change: dict[str, str], reason: str
) -> None:
    """Under a recorded `auto` nothing else reads the PR between the retries: the step does, before each write."""
    fake.faults.fail_before_apply("graphql.*", status=502)
    assert _step(fake)["status"] == "UNKNOWN"
    for name, value in change.items():
        setattr(fake.repo(REPO).pulls[1], name, value)
    assert _step(fake) == {"status": "STALE", "sha": None, "reason": reason}
    assert fake.journal.writes_of("commit", OP) == []


def test_a_pr_that_cannot_be_read_is_not_written_to(fake: FakeGitHub, configured: None) -> None:
    fake.faults.fail_before_apply("rest.get_pull", status=502)
    assert _step(fake)["status"] == "UNKNOWN"
    assert fake.journal.writes_of("commit", OP) == []
    assert _step(fake)["status"] == "CONFIRMED"

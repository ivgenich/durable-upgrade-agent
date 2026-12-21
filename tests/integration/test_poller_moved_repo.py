"""One repo that fails must not stop the poll pass for the others.

A renamed or transferred repo answers its old name with 301. Before, the poller took GitHub's "Moved Permanently"
note for the list of open PRs, failed with an AttributeError it did not catch, and no repo was polled that pass.
"""

import logging
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from ddra.app.drainer import Drainer
from ddra.app.poller import Poller
from ddra.github import poll_events
from ddra.github.client import GitHubClient
from ddra.storage import poll_targets
from ddra.storage.db import Conn
from tests.fakes import FakeGitHub, github_state
from tests.helpers import db_url
from tests.integration.test_poller import StubEngine

pytestmark = pytest.mark.integration
MOVED = "acme/old-name"
REPO = "acme/widget"


@pytest.fixture(autouse=True)
def _fresh_prs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake's PRs are opened now, inside the poller's cut-off for starting runs."""
    monkeypatch.setattr(github_state, "_EPOCH", datetime.now(UTC).replace(microsecond=0))


def _moved(_request: httpx.Request) -> httpx.Response:
    note = {"message": "Moved Permanently", "url": "https://api.github.com/repositories/1"}
    return httpx.Response(301, json=note, headers={"Location": note["url"]})


def _pass(conn: Conn, clients: Any) -> tuple[StubEngine, Poller]:
    engine = StubEngine()
    url = db_url(conn)
    poller = Poller(url, (MOVED, REPO), clients, interval_s=180)
    poller.poll_once()
    Drainer(url, engine, 60.0).run_once()
    return engine, poller


def test_a_moved_repo_is_skipped_and_named_and_the_next_repo_is_polled(
    conn: Conn, caplog: pytest.LogCaptureFixture
) -> None:
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=7)
    moved = GitHubClient(httpx.Client(transport=httpx.MockTransport(_moved)))

    def clients(repo: str) -> GitHubClient:
        return moved if repo == MOVED else GitHubClient(gh.client())

    with caplog.at_level(logging.WARNING, logger="ddra.app.poller"):
        engine, poller = _pass(conn, clients)
    assert len(engine.started) == 1
    assert REPO in engine.started[0]
    said = [r.getMessage() for r in caplog.records]
    assert any(f"GitHub moved {MOVED} (renamed or transferred?)" in m for m in said), said
    assert poller.poll_once().skipped == [MOVED]


def test_an_unexpected_error_on_one_repo_is_logged_once_and_the_pass_goes_on(
    conn: Conn, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=7)
    gh.seed_pr(MOVED, number=3, branch="dependabot/npm_and_yarn/x-2.0.0")
    real = poll_events.from_open_pulls

    def from_open_pulls(repo: str, pulls: Any, **kw: Any) -> Any:
        if repo == MOVED:
            raise AttributeError("'str' object has no attribute 'get'")
        return real(repo, pulls, **kw)

    monkeypatch.setattr(poll_events, "from_open_pulls", from_open_pulls)
    with caplog.at_level(logging.WARNING, logger="ddra.app.poller"):
        engine, poller = _pass(conn, lambda _r: GitHubClient(gh.client()))
        assert poller.poll_once().skipped == [MOVED]
    assert len(engine.started) == 1
    assert REPO in engine.started[0]
    tracebacks = [r for r in caplog.records if r.exc_info]
    assert len(tracebacks) == 1  # the second pass says it again in one line
    assert "unexpected error again" in caplog.records[-1].getMessage()


def test_a_sql_error_on_one_repo_does_not_block_the_next_repo(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed statement aborts the transaction: without a rollback, every read for the next repo fails too."""
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=7)
    gh.seed_pr(MOVED, number=3, branch="dependabot/npm_and_yarn/x-2.0.0")
    real = poll_targets.known_prs

    def known_prs(c: Conn, repo: str) -> Any:
        if repo == MOVED:
            c.execute("SELECT 1 / 0")
        return real(c, repo)

    monkeypatch.setattr(poll_targets, "known_prs", known_prs)
    engine, poller = _pass(conn, lambda _r: GitHubClient(gh.client()))
    assert len(engine.started) == 1
    assert REPO in engine.started[0]
    assert poller.poll_once().skipped == [MOVED]


def test_after_a_clean_pass_the_same_error_logs_its_traceback_again(
    conn: Conn, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeGitHub()
    gh.seed_pr(MOVED, number=3, branch="dependabot/npm_and_yarn/x-2.0.0")
    failing = [True]
    real = poll_events.from_open_pulls

    def from_open_pulls(repo: str, pulls: Any, **kw: Any) -> Any:
        if failing[0]:
            raise AttributeError("'str' object has no attribute 'get'")
        return real(repo, pulls, **kw)

    monkeypatch.setattr(poll_events, "from_open_pulls", from_open_pulls)
    poller = Poller(db_url(conn), (MOVED,), lambda _r: GitHubClient(gh.client()), interval_s=180)
    with caplog.at_level(logging.WARNING, logger="ddra.app.poller"):
        assert poller.poll_once().skipped == [MOVED]  # traceback
        failing[0] = False
        assert poller.poll_once().skipped == []  # the repo works again
        failing[0] = True
        assert poller.poll_once().skipped == [MOVED]  # a new failure: traceback again
    assert len([r for r in caplog.records if r.exc_info]) == 2

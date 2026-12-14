"""Poll mode against the fake GitHub: synthetic deliveries go through the real inbox, router and drainer (stub engine).

A new bump PR starts exactly one run, polling again starts nothing, an approval comment and a finished check suite
on our commit wake the run, conditional requests come back 304, and a rate limit backs the repo off.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from ddra.app.drainer import Drainer
from ddra.app.poller import Poller
from ddra.github.client import GitHubClient
from ddra.storage.db import Conn
from tests.fakes import FakeGitHub, github_state
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@dataclass
class StubEngine:
    started: list[str] = field(default_factory=list)
    woken: list[str] = field(default_factory=list)

    def launch(self) -> None: ...
    def shutdown(self) -> None: ...

    def status(self, run_id: str) -> str | None:
        return None

    def start(self, run_id: str) -> None:
        self.started.append(run_id)

    def wake(self, run_id: str) -> None:
        self.woken.append(run_id)


@dataclass
class Clock:
    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Setup:
    gh: FakeGitHub
    poller: Poller
    drainer: Drainer
    engine: StubEngine
    clock: Clock

    def cycle(self) -> int:
        """One poll pass and one drain pass, as the service does them. Returns how many new inbox rows."""
        stored = self.poller.poll_once().stored
        self.drainer.run_once()
        return stored


@pytest.fixture
def setup(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> Setup:
    # The fake's clock starts now, so its comment times fall after the run rows Postgres stamps with now().
    monkeypatch.setattr(github_state, "_EPOCH", datetime.now(UTC).replace(microsecond=0))
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=7)
    engine = StubEngine()
    url = db_url(conn)
    clock = Clock()
    poller = Poller(url, (REPO,), lambda _repo: GitHubClient(gh.client()), interval_s=180, clock=clock)
    return Setup(gh, poller, Drainer(url, engine, 60.0), engine, clock)


def _inbox(conn: Conn) -> list[str]:
    rows = conn.execute("SELECT delivery_id FROM webhook_inbox ORDER BY delivery_id").fetchall()
    conn.commit()
    return [str(r[0]) for r in rows]


def test_a_new_bump_pr_starts_exactly_one_run_and_repolling_starts_nothing(setup: Setup, conn: Conn) -> None:
    head = setup.gh.repo(REPO).pulls[7].head_sha
    assert setup.cycle() == 1
    assert setup.engine.started == [f"ddra:v1:{REPO}:7:{head}"]
    assert _inbox(conn) == [f"poll:opened:900007:{head}"]
    for _ in range(3):
        assert setup.cycle() == 0
    assert setup.engine.started == [f"ddra:v1:{REPO}:7:{head}"]
    assert setup.engine.woken == []
    assert len(_inbox(conn)) == 1


def test_an_approval_comment_wakes_the_run(setup: Setup) -> None:
    setup.cycle()
    run_id = setup.engine.started[0]
    setup.gh.add_comment(7, "/ddra approve abc123", user="maintainer")
    assert setup.cycle() == 1
    assert setup.engine.woken == [run_id]
    assert setup.cycle() == 0  # the same comment again is the same delivery
    assert setup.engine.woken == [run_id]


def test_a_review_wakes_the_run(setup: Setup) -> None:
    setup.cycle()
    setup.gh.add_review(7, "APPROVED")
    assert setup.cycle() == 1
    assert setup.engine.woken == setup.engine.started


def test_a_finished_check_suite_on_our_commit_wakes_the_run(setup: Setup, conn: Conn) -> None:
    setup.cycle()
    run_id = setup.engine.started[0]
    ours = setup.gh.push_external(setup.gh.repo(REPO).pulls[7].head_ref, author="ddra-app[bot]").oid
    conn.execute(
        "INSERT INTO action_ledger (op_key, run_id, kind, status, repo, result_sha)"
        " VALUES ('op-1', %s, 'COMMIT', 'CONFIRMED', %s, %s)",
        (run_id, REPO, ours),
    )
    conn.commit()
    setup.cycle()  # the push itself (a new head) and the queued CI: no CI result yet
    woken = len(setup.engine.woken)
    queued = setup.gh.repo(REPO).check_runs[ours][0]  # the CI run queued by the push finishes green
    queued.status, queued.conclusion = "completed", "success"
    assert setup.cycle() == 1
    assert setup.engine.woken[woken:] == [run_id]
    assert any(d.startswith("poll:check_suite:") for d in _inbox(conn))


def test_a_pr_from_a_person_is_ignored(setup: Setup, conn: Conn) -> None:
    setup.gh.seed_pr(REPO, number=8, branch="feature", author="octocat", title="Add a feature")
    setup.cycle()
    assert [r.split(":")[3] for r in setup.engine.started] == ["7"]
    assert len(_inbox(conn)) == 1  # not even stored: only update bots' PRs become deliveries


def test_a_closed_pr_wakes_its_run(setup: Setup) -> None:
    setup.cycle()
    setup.gh.repo(REPO).pulls[7].state = "closed"
    assert setup.cycle() == 1
    assert setup.engine.woken == setup.engine.started


def test_unchanged_lists_come_back_not_modified(setup: Setup) -> None:
    setup.cycle()  # lists the PRs; the drain makes the run
    setup.cycle()  # lists the run's comments and reviews for the first time
    before = (setup.poller.cache.requests, setup.poller.cache.not_modified)
    setup.cycle()
    requests = setup.poller.cache.requests - before[0]
    assert requests > 0
    assert setup.poller.cache.not_modified - before[1] == requests  # every list was a 304
    assert setup.gh.journal.requests[-1].outcome == "304"


def test_a_rate_limit_backs_the_repo_off_for_retry_after(setup: Setup) -> None:
    setup.gh.faults.rate_limit("rest.list_pulls", status=429, retry_after=120)
    first = setup.poller.poll_once()
    assert first.skipped == [REPO]
    assert setup.engine.started == []
    calls = len(setup.gh.journal.requests_to("rest.list_pulls"))
    setup.clock.now += 119
    assert setup.poller.poll_once().skipped == [REPO]
    assert len(setup.gh.journal.requests_to("rest.list_pulls")) == calls  # no request while backing off
    setup.clock.now += 2
    assert setup.cycle() == 1
    assert len(setup.engine.started) == 1

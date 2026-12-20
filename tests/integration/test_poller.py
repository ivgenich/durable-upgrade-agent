"""Poll mode against the fake GitHub: synthetic deliveries go through the real inbox, router and drainer (stub engine).

A new bump PR starts exactly one run, polling again starts nothing, an approval comment and a finished check suite
on our commit wake the run, conditional requests come back 304, and a rate limit backs the repo off.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from ddra.app.drainer import Drainer
from ddra.app.poller import Poller
from ddra.core.states import State
from ddra.github.client import GitHubClient
from ddra.storage import heartbeat, inbox, runs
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
        while self.drainer.run_once():  # a pass handles at most 100 deliveries
            pass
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


def _iso(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_more_than_one_page_of_open_prs_is_read(setup: Setup) -> None:
    """GitHub lists open PRs newest first, 100 per page: a bot PR on page 2 still gets its run."""
    for n in range(100, 230):
        setup.gh.seed_pr(REPO, number=n, branch=f"feature-{n}", author="octocat", title="Human PR")
    setup.gh.seed_pr(REPO, number=500, branch="dependabot/npm_and_yarn/late-2.0.0")  # 132nd: on page 2
    setup.cycle()
    assert sorted(r.split(":")[3] for r in setup.engine.started) == ["500", "7"]
    assert len(setup.gh.journal.requests_to("rest.list_pulls")) == 2


def test_an_approval_after_more_than_100_comments_still_wakes_the_run(setup: Setup) -> None:
    setup.cycle()
    run_id = setup.engine.started[0]
    for i in range(130):
        setup.gh.add_comment(7, f"chatter {i}", user="someone")
    setup.cycle()
    woken = len(setup.engine.woken)
    setup.gh.add_comment(7, "/ddra approve abc123", user="maintainer")
    assert setup.cycle() == 1
    assert setup.engine.woken[woken:] == [run_id]


def test_comments_are_listed_from_the_newest_one_already_seen(setup: Setup) -> None:
    setup.cycle()
    setup.gh.add_comment(7, "first", user="someone")
    setup.cycle()
    newest = setup.gh.repo(REPO).comments[7][-1].created_at
    setup.cycle()
    last = [r for r in setup.gh.journal.requests if r.route == "rest.list_comments"][-1]
    assert last.path.endswith("/issues/7/comments")
    since = setup.poller._comments_since[setup.engine.started[0]]
    assert since == newest


def test_reviews_past_the_first_page_are_read(setup: Setup) -> None:
    setup.cycle()
    for _ in range(105):
        setup.gh.add_review(7, "COMMENTED")
    setup.cycle()
    woken = len(setup.engine.woken)
    setup.gh.add_review(7, "APPROVED")
    assert setup.cycle() == 1
    assert setup.engine.woken[woken:] == setup.engine.started


def test_one_failing_pr_does_not_hide_the_others(setup: Setup) -> None:
    setup.gh.seed_pr(REPO, number=9, branch="dependabot/npm_and_yarn/other-2.0.0")
    setup.cycle()
    assert len(setup.engine.started) == 2
    run_9 = next(r for r in setup.engine.started if ":9:" in r)
    setup.gh.faults.fail_before_apply("rest.list_reviews", status=404, at_match=1)  # PR 7's reviews: a 404
    setup.gh.add_comment(9, "/ddra approve abc", user="maintainer")
    setup.cycle()
    assert run_9 in setup.engine.woken
    assert setup.poller.poll_once().skipped == []


def test_bot_prs_older_than_the_cut_off_get_no_run(setup: Setup) -> None:
    pr = setup.gh.repo(REPO).pulls[7]
    pr.created_at = _iso(datetime.now(UTC) - timedelta(hours=73))
    setup.cycle()
    assert setup.engine.started == []
    pr.created_at = _iso(datetime.now(UTC) - timedelta(hours=71))
    setup.cycle()
    assert len(setup.engine.started) == 1


def test_bot_prs_opened_before_the_first_start_get_no_run(setup: Setup, conn: Conn) -> None:
    heartbeat.beat(conn, version="ddra-5", ingest="poll", started=True)  # first start: now
    setup.gh.repo(REPO).pulls[7].created_at = _iso(datetime.now(UTC) - timedelta(hours=1))
    setup.cycle()
    assert setup.engine.started == []
    setup.gh.seed_pr(REPO, number=11, branch="dependabot/npm_and_yarn/late-1.0.0")
    setup.gh.repo(REPO).pulls[11].created_at = _iso(datetime.now(UTC) + timedelta(minutes=1))
    setup.cycle()
    assert [r.split(":")[3] for r in setup.engine.started] == ["11"]


def test_an_old_pr_that_already_has_a_run_is_still_followed(setup: Setup) -> None:
    setup.cycle()
    run_id = setup.engine.started[0]
    pr = setup.gh.repo(REPO).pulls[7]
    pr.created_at = _iso(datetime.now(UTC) - timedelta(days=30))
    setup.gh.push_external(pr.head_ref)  # Dependabot rebases: a new head on the old PR
    setup.cycle()
    assert run_id in setup.engine.woken  # the run hears of the new head and hands over to its successor


def _old_pr_whose_run_ended(setup: Setup, conn: Conn) -> github_state.PullRequest:
    setup.cycle()
    runs.transition(conn, setup.engine.started[0], State.FAILED, reason="github_unavailable")
    conn.commit()
    pr = setup.gh.repo(REPO).pulls[7]
    pr.created_at = _iso(datetime.now(UTC) - timedelta(hours=73))  # now older than the 72 h cut-off
    return pr


def test_a_new_head_on_an_old_pr_whose_run_ended_starts_a_run(setup: Setup, conn: Conn) -> None:
    pr = _old_pr_whose_run_ended(setup, conn)
    setup.gh.push_external(pr.head_ref)  # Dependabot rebases the old PR
    assert setup.cycle() == 1
    assert len(setup.engine.started) == 2
    assert setup.engine.started[1].endswith(pr.head_sha)


def test_the_same_head_on_an_old_pr_whose_run_ended_starts_nothing(setup: Setup, conn: Conn) -> None:
    _old_pr_whose_run_ended(setup, conn)
    conn.execute("DELETE FROM webhook_inbox")  # as after the 14-day sweep: the same head is listed again
    conn.commit()
    setup.cycle()
    assert len(setup.engine.started) == 1


def test_an_event_that_cannot_be_stored_does_not_stop_the_pass(setup: Setup, conn: Conn) -> None:
    other = "acme/zeta"
    setup.gh.seed_pr(other, number=3, branch="dependabot/npm_and_yarn/x-2.0.0")
    setup.poller = Poller(db_url(conn), (REPO, other), lambda _r: GitHubClient(setup.gh.client()), interval_s=180)
    setup.cycle()
    assert len(setup.engine.started) == 2
    setup.gh.add_comment(7, "hi \u0000 there", user="anyone")  # a NUL: Postgres cannot store it in jsonb
    setup.gh.add_comment(3, "/ddra approve abc", user="maintainer", repo=other)
    setup.cycle()  # no exception: the NUL is dropped, and the other repo's comment is stored
    bodies = conn.execute("SELECT payload->'comment'->>'body' FROM webhook_inbox WHERE event = 'issue_comment'")
    assert sorted(str(b[0]) for b in bodies.fetchall()) == ["/ddra approve abc", "hi  there"]
    conn.commit()


def test_one_event_that_fails_to_store_is_skipped(setup: Setup, conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    real = inbox.store

    def store(c: Conn, *, delivery_id: str, event: str, payload: dict[str, Any]) -> bool:
        if event == "issue_comment" and "poison" in str(payload["comment"]["body"]):
            raise psycopg.errors.UntranslatableCharacter("unsupported Unicode escape sequence")
        return real(c, delivery_id=delivery_id, event=event, payload=payload)

    monkeypatch.setattr(inbox, "store", store)
    setup.cycle()
    setup.gh.add_comment(7, "poison", user="anyone")
    setup.gh.add_comment(7, "/ddra approve abc", user="maintainer")
    assert setup.cycle() == 1
    assert setup.engine.woken == setup.engine.started


def _listed_as(setup: Setup, conn: Conn, listed: str) -> Poller:
    url = db_url(conn)
    return Poller(url, (listed,), lambda _repo: GitHubClient(setup.gh.client()), interval_s=180, clock=setup.clock)


def test_a_repo_listed_in_another_case_is_served_under_github_s_spelling(setup: Setup, conn: Conn) -> None:
    """Listed as Acme/Widget, GitHub's acme/widget: the bump PR gets its run, under the name a webhook carries, and
    the run's comments still reach it."""
    setup.poller = _listed_as(setup, conn, "Acme/Widget")
    head = setup.gh.repo(REPO).pulls[7].head_sha
    assert setup.cycle() == 1
    assert setup.engine.started == [f"ddra:v1:{REPO}:7:{head}"]
    setup.gh.add_comment(7, "/ddra approve abc123", user="maintainer")
    assert setup.cycle() == 1
    assert setup.engine.woken == setup.engine.started


def test_a_webhook_and_a_poll_in_other_spellings_make_one_run(setup: Setup, conn: Conn) -> None:
    """The webhook (GitHub's spelling) is drained first, then the poll of the repo listed as Acme/Widget: the poll's
    delivery is the same PR and head, so it makes no second run (no second paid repair)."""
    pull = setup.gh.client().get(f"/repos/{REPO}/pulls/7").json()
    webhook = {"action": "opened", "number": 7, "pull_request": pull, "repository": {"full_name": REPO}}
    inbox.store(conn, delivery_id="gh-delivery-1", event="pull_request", payload=webhook)
    setup.poller = _listed_as(setup, conn, "Acme/Widget")
    setup.cycle()
    setup.cycle()
    count = conn.execute("SELECT count(*) FROM repair_runs").fetchone()
    conn.commit()
    assert count == (1,)
    assert setup.engine.started == [f"ddra:v1:{REPO}:7:{pull['head']['sha']}"]

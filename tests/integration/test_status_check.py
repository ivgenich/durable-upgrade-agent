"""The status check's reconciler against Postgres and the fake GitHub: state by state, crashes, refusals, two
processes. No workflow runs here: the states are set in the database, as the workflow's transitions do."""

import logging
from dataclasses import dataclass, field

import pytest

from ddra.core.states import State
from ddra.github.client import GitHubClient
from ddra.github.own_checks import NAME
from ddra.status_check import records, sync, view
from ddra.status_check.backoff import Backoff
from ddra.status_check.reconciler import BUSY_PASSES, LOCK, MAX_RUNS_PER_PASS, Reconciler
from ddra.storage import runs
from ddra.storage.db import Conn, connect
from tests.fakes import FakeGitHub
from tests.fakes.ci_state import OWN_APP, CheckRun
from tests.fakes.faults import FaultKind, FaultRule
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"
WEB = "https://github.com"
WRITES = ("check_create", "check_update")


@dataclass
class World:
    conn: Conn
    fake: FakeGitHub
    now: float = 1000.0
    listed: bool = True
    proposals: dict[str, int] = field(default_factory=dict)

    def reconciler(self) -> Reconciler:
        """A fresh one is what a restarted process has: nothing in memory."""
        return Reconciler(
            db_url(self.conn),
            lambda _repo: GitHubClient(self.fake.client()),
            OWN_APP,
            WEB,
            lambda _repo: self.listed,
            self.proposals.get,
            Backoff(lambda: self.now),
        )

    def run(self, number: int = 7, repo: str = REPO) -> runs.Run:
        self.fake.seed_pr(repo, number=number, branch=f"bump-{number}")
        head = self.fake.repo(repo).pulls[number].head_sha
        run = runs.create(self.conn, repo=repo, pr_number=number, head_sha=head, base_sha="base")
        self.conn.commit()
        assert run is not None
        return run

    def move(self, run: runs.Run, *states: State, reason: str | None = None) -> None:
        for state in states:
            runs.transition(self.conn, run.run_id, state, reason=reason)
        self.conn.commit()

    def push(self, run: runs.Run) -> str:
        """Our commit lands and the ledger has it confirmed."""
        sha = self.fake.push_external(f"bump-{run.pr_number}", author="ddra-app[bot]", repo=run.repo).oid
        self.conn.execute(
            "INSERT INTO action_ledger (op_key, run_id, kind, status, repo, result_sha)"
            " VALUES (%s, %s, 'COMMIT', 'CONFIRMED', %s, %s)",
            (f"{run.run_id}:commit:1", run.run_id, run.repo, sha),
        )
        self.conn.commit()
        return sha

    def checks(self, sha: str, repo: str = REPO) -> list[CheckRun]:
        return [c for c in self.fake.repo(repo).check_runs.get(sha, []) if c.app_id == OWN_APP]

    def shown(self, sha: str) -> tuple[str, str | None, str | None]:
        (check,) = self.checks(sha)
        return check.status, check.conclusion, check.output["title"]

    def writes(self) -> int:
        return sum(w.kind in WRITES for w in self.fake.journal.writes)

    def requests(self) -> int:
        return len(self.fake.journal.requests)


@pytest.fixture
def world(conn: Conn) -> World:
    return World(conn, FakeGitHub())


TO_APPROVAL = (State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL)


def test_the_check_follows_the_run_state_by_state(world: World) -> None:
    run = world.run()
    head = run.initial_head_sha
    r = world.reconciler()
    r.run_once()
    assert world.shown(head) == ("queued", None, view.TITLES[State.RECEIVED])
    for state in TO_APPROVAL:
        world.move(run, state)
        r.run_once()
        assert world.shown(head) == ("in_progress", None, view.TITLES[state])
    world.proposals[run.run_id] = 11
    r.run_once()  # the proposal is posted a little after the state changed
    link = f"{WEB}/{REPO}/pull/7#issuecomment-11"
    assert world.checks(head)[0].details_url == link

    world.move(run, State.PUBLISHING)
    r.run_once()
    assert world.shown(head)[2] == view.TITLES[State.PUBLISHING]
    ours = world.push(run)
    for state in (State.AWAITING_CI, State.AWAITING_REVIEW):
        world.move(run, state)
        r.run_once()
        assert world.shown(head) == ("completed", "neutral", view.MOVED_TITLE)
        assert world.shown(ours) == ("in_progress", None, view.TITLES[state])
    world.move(run, State.APPROVED_AWAITING_HUMAN_MERGE, reason="review_approved")
    r.run_once()
    assert world.shown(ours) == ("completed", "neutral", view.TITLES[State.APPROVED_AWAITING_HUMAN_MERGE])
    assert world.checks(ours)[0].details_url == link
    assert world.checks(ours)[0].external_id == run.run_id

    before = world.requests()
    r.run_once()
    world.reconciler().run_once()  # a restart too: an ended run that was written is not read again
    assert world.requests() == before


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (State.NEEDS_HUMAN, "rejected_by_human"),
        (State.NEEDS_HUMAN, "ci_failed"),
        (State.FAILED, "workflow_version_retired"),  # ended by the drainer, not by its workflow
        (State.SUPERSEDED, "head_moved"),
        (State.CANCELLED, "pr_closed"),
    ],
)
def test_every_ending_closes_the_check_as_neutral(world: World, state: State, reason: str) -> None:
    run = world.run()
    r = world.reconciler()
    r.run_once()
    world.move(run, state, reason=reason)
    world.fake.repo().pulls[7].state = "closed"
    world.fake.repo().branches.pop("bump-7")  # the branch may be gone; GitHub keeps a PR's commits
    r.run_once()
    status, conclusion, _ = world.shown(run.initial_head_sha)
    assert (status, conclusion) == ("completed", "neutral")
    assert f"`{reason}`" in str(world.checks(run.initial_head_sha)[0].output["summary"])


def test_nothing_changed_means_no_call(world: World) -> None:
    world.run()
    r = world.reconciler()
    r.run_once()
    before = world.requests()
    for _ in range(5):
        r.run_once()
    world.reconciler().run_once()
    assert world.requests() == before


def test_a_crash_between_the_state_change_and_the_check_write_heals(world: World) -> None:
    run = world.run()
    world.reconciler().run_once()
    world.move(run, State.PREFLIGHT, State.NEEDS_HUMAN, reason="no_bump_in_lockfile")  # and the process dies here
    assert world.shown(run.initial_head_sha)[0] == "queued"  # stale until a process runs again
    world.reconciler().run_once()
    assert world.shown(run.initial_head_sha)[:2] == ("completed", "neutral")


@pytest.mark.parametrize("ended", [False, True])
def test_a_crash_between_the_check_write_and_its_record_makes_no_second_check(
    world: World, monkeypatch: pytest.MonkeyPatch, ended: bool
) -> None:
    run = world.run()
    if ended:
        world.move(run, State.CANCELLED, reason="pr_closed")
    real = records.record

    def die(*_a: object, **_k: object) -> None:
        raise KeyboardInterrupt  # not an Exception: nothing in the pass may catch it, as nothing survives a kill

    monkeypatch.setattr(records, "record", die)
    with pytest.raises(KeyboardInterrupt):
        world.reconciler().run_once()
    assert len(world.checks(run.initial_head_sha)) == 1
    monkeypatch.setattr(records, "record", real)
    world.reconciler().run_once()
    assert len(world.checks(run.initial_head_sha)) == 1
    assert world.writes() == 1


def test_a_lost_answer_to_the_create_makes_no_second_check(world: World) -> None:
    run = world.run()
    world.fake.faults.drop_response_after_apply("rest.create_check_run")
    r = world.reconciler()
    r.run_once()
    world.now += 31
    r.run_once()
    assert len(world.checks(run.initial_head_sha)) == 1


def test_a_missing_permission_is_said_once_and_heals_when_accepted(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    world.fake.state.checks_permission = "read"
    some = [world.run(n) for n in (7, 8, 9)]
    r = world.reconciler()
    for _ in range(10):
        r.run_once()
        world.now += 15
    said = [m for m in caplog.messages if "checks: write" in m]
    assert len(said) == 1
    assert "ddra-admin doctor acme/widget" in said[0]
    assert len(world.fake.journal.requests_to("rest.create_check_run")) == 1  # the account is paused, not retried
    states = world.conn.execute("SELECT DISTINCT state FROM repair_runs").fetchall()
    assert states == [("RECEIVED",)]
    world.fake.state.checks_permission = "write"
    world.now += 3600
    r.run_once()
    assert all(len(world.checks(run.initial_head_sha)) == 1 for run in some)


def test_github_down_stops_the_pass_early_and_backs_off(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    for n in range(7, 13):
        world.run(n)
    world.fake.faults.fail_before_apply("rest.*", status=503, times=None)
    r = world.reconciler()
    r.run_once()
    assert world.requests() == MAX_RUNS_PER_PASS
    r.run_once()
    r.run_once()
    assert world.requests() == 6  # each run once; none again before its delay
    assert len(caplog.messages) == 1
    world.fake.faults.clear()
    world.now += 31
    r.run_once()
    r.run_once()
    assert len([w for w in world.fake.journal.writes if w.kind == "check_create"]) == 6


def test_a_rate_limit_pauses_the_account_for_the_time_github_says(world: World) -> None:
    world.run(7)
    world.run(8)
    other = world.run(9, repo="beta/app")
    world.fake.faults.rate_limit("rest.list_check_runs", retry_after=120)
    r = world.reconciler()
    r.run_once()
    assert len(world.checks(other.initial_head_sha, "beta/app")) == 1  # another installation has its own limit
    before = world.requests()
    world.now += 100
    r.run_once()
    assert world.requests() == before
    world.now += 21
    r.run_once()
    assert len([w for w in world.fake.journal.writes if w.kind == "check_create"]) == 3


def test_a_commit_github_does_not_know_is_left_after_a_few_tries(world: World) -> None:
    run = world.run()
    del world.fake.repo().commits[run.initial_head_sha]  # POST answers 422
    r = world.reconciler()
    for _ in range(40):
        r.run_once()
        world.now += 60
    assert len(world.fake.journal.requests_to("rest.create_check_run")) == 5


def test_two_processes_at_once_make_one_check(world: World) -> None:
    run = world.run()
    with connect(db_url(world.conn)) as other:
        other.execute("SELECT pg_advisory_lock(hashtext(%s))", (LOCK,))
        assert world.reconciler().run_once() == 0  # the other process is in its pass
        assert world.requests() == 0
    one, two = world.reconciler(), world.reconciler()
    overlapped: list[int] = []
    make = one.clients

    def meanwhile(repo: str) -> GitHubClient:
        overlapped.append(two.run_once())  # its whole pass, in the middle of the other's
        return make(repo)

    one.clients = meanwhile
    assert one.run_once() == 1
    assert overlapped == [0]
    assert len(world.checks(run.initial_head_sha)) == 1


def test_a_double_check_is_closed_with_the_run(world: World) -> None:
    """If the lock was lost during a create there can be two. Neither may stay open."""
    run = world.run()
    r = world.reconciler()
    r.run_once()
    (one,) = world.checks(run.initial_head_sha)
    world.fake.repo().check_runs[run.initial_head_sha].append(
        CheckRun(10_001, NAME, "in_progress", None, OWN_APP, one.external_id)
    )
    world.move(run, State.CANCELLED, reason="pr_closed")
    r.run_once()
    assert [c.status for c in world.checks(run.initial_head_sha)] == ["completed", "completed"]


def test_a_repo_taken_off_the_list_has_its_check_closed_and_gets_no_new_one(world: World) -> None:
    run = world.run(7)
    r = world.reconciler()
    r.run_once()
    world.move(run, *TO_APPROVAL)
    world.listed = False
    later = world.run(8)
    r.run_once()
    assert world.shown(run.initial_head_sha) == ("completed", "neutral", view.UNLISTED_TITLE)
    assert world.checks(later.initial_head_sha) == []
    world.listed = True  # listed again: a closed check is not opened again, a new one is made
    r.run_once()
    old, new = world.checks(run.initial_head_sha)
    assert (old.status, new.status) == ("completed", "in_progress")


def test_a_pass_is_capped_and_the_rest_follow(world: World) -> None:
    for n in range(1, MAX_RUNS_PER_PASS + 3):
        world.run(n)
    r = world.reconciler()
    assert r.run_once() == MAX_RUNS_PER_PASS
    assert r.run_once() == 2


def test_runs_that_ended_long_before_the_setting_was_turned_on_get_no_check(world: World) -> None:
    run = world.run()
    world.move(run, State.CANCELLED, reason="pr_closed")
    world.conn.execute("UPDATE repair_runs SET updated_at = now() - interval '2 days'")
    world.conn.commit()
    world.reconciler().run_once()
    assert world.requests() == 0


def test_a_check_left_open_is_still_closed_days_later(world: World) -> None:
    run = world.run()
    world.reconciler().run_once()
    world.move(run, State.CANCELLED, reason="pr_closed")
    world.conn.execute("UPDATE repair_runs SET updated_at = now() - interval '6 days'")
    world.conn.commit()
    world.reconciler().run_once()
    assert world.shown(run.initial_head_sha)[0] == "completed"


def test_a_broken_proposal_lookup_still_shows_the_state(world: World) -> None:
    run = world.run()
    world.move(run, *TO_APPROVAL)
    r = world.reconciler()

    def broken(_run_id: str) -> int | None:
        raise RuntimeError("DBOS is shutting down")

    r.proposal_id = broken
    r.run_once()
    assert world.shown(run.initial_head_sha)[2] == view.TITLES[State.AWAITING_APPROVAL]


def test_an_ended_run_waits_for_its_link_when_the_lookup_fails(world: World) -> None:
    run = world.run()
    world.move(run, *TO_APPROVAL)
    world.move(run, State.NEEDS_HUMAN, reason="rejected_by_human")
    world.proposals[run.run_id] = 11
    r = world.reconciler()
    works = r.proposal_id

    def broken(_run_id: str) -> int | None:
        raise RuntimeError("the database is away")

    r.proposal_id = broken
    r.run_once()
    r.run_once()
    assert world.requests() == 0
    r.proposal_id = works
    world.now += 31
    r.run_once()
    (check,) = world.checks(run.initial_head_sha)
    assert (check.status, check.details_url) == ("completed", f"{WEB}/{REPO}/pull/7#issuecomment-11")


def test_a_lookup_that_never_works_does_not_leave_the_check_open(world: World) -> None:
    run = world.run()
    r = world.reconciler()
    r.run_once()
    world.move(run, State.CANCELLED, reason="pr_closed")

    def broken(_run_id: str) -> int | None:
        raise RuntimeError("a record that cannot be read")

    r.proposal_id = broken
    for _ in range(40):
        r.run_once()
        world.now += 60
    assert world.shown(run.initial_head_sha)[:2] == ("completed", "neutral")


def test_a_failed_lookup_and_a_refused_write_still_come_to_an_end(world: World) -> None:
    run = world.run()
    world.move(run, State.CANCELLED, reason="pr_closed")
    del world.fake.repo().commits[run.initial_head_sha]  # POST answers 422
    r = world.reconciler()

    def broken(_run_id: str) -> int | None:
        raise RuntimeError("a record that cannot be read")

    r.proposal_id = broken
    for _ in range(100):
        r.run_once()
        world.now += 60
    assert len(world.fake.journal.requests_to("rest.create_check_run")) == 5


def test_a_deleted_check_is_made_again_at_a_later_state(world: World) -> None:
    """Deleted, or made by an App used before: the update answers 404."""
    run = world.run()
    r = world.reconciler()
    r.run_once()
    world.fake.repo().check_runs[run.initial_head_sha].clear()
    world.move(run, State.PREFLIGHT)
    for _ in range(40):
        r.run_once()
        world.now += 60
    assert len(world.fake.journal.requests_to("rest.update_check_run")) == 5
    world.move(run, State.REPAIRING)
    r.run_once()
    assert world.shown(run.initial_head_sha) == ("in_progress", None, view.TITLES[State.REPAIRING])


def test_another_runs_check_on_the_same_commit_is_not_taken(world: World) -> None:
    old = world.run()
    r = world.reconciler()
    r.run_once()
    world.move(old, State.CANCELLED, reason="pr_closed")
    new = runs.create(world.conn, repo=REPO, pr_number=7, head_sha=old.initial_head_sha, base_sha="base")
    world.conn.commit()
    assert new is not None
    world.fake.faults.fail_before_apply("rest.list_check_runs", status=503)  # the old run's: its check stays open
    r.run_once()
    assert len(world.checks(old.initial_head_sha)) == 2
    world.now += 31
    r.run_once()
    found = {c.external_id: c.status for c in world.checks(old.initial_head_sha)}
    assert found == {old.run_id: "completed", new.run_id: "queued"}


def test_an_ended_run_gets_no_check_when_the_pr_has_a_newer_run(world: World) -> None:
    """Made now, it would be the newest check of the name and hide the newer run's."""
    old = world.run()
    world.move(old, State.CANCELLED, reason="pr_closed")
    new = runs.create(world.conn, repo=REPO, pr_number=7, head_sha=old.initial_head_sha, base_sha="base")
    world.conn.commit()
    assert new is not None
    r = world.reconciler()
    for _ in range(3):
        r.run_once()
    assert [c.external_id for c in world.checks(old.initial_head_sha)] == [new.run_id]


def test_an_ended_run_is_done_only_after_its_last_commits_check(world: World) -> None:
    run = world.run()
    r = world.reconciler()
    r.run_once()
    world.move(run, *TO_APPROVAL, State.PUBLISHING)
    ours = world.push(run)
    world.move(run, State.NEEDS_HUMAN, reason="ci_failed")
    world.fake.faults.fail_before_apply("rest.create_check_run", status=503)
    r.run_once()
    assert world.shown(run.initial_head_sha)[0] == "completed"  # the old head's, written before the failure
    assert world.checks(ours) == []
    world.now += 31
    r.run_once()
    assert world.shown(ours)[0] == "completed"


@pytest.mark.parametrize("status", ["INTENT", "UNKNOWN", "REJECTED"])
def test_a_commit_the_ledger_has_not_confirmed_gets_no_check(world: World, status: str) -> None:
    run = world.run()
    world.move(run, *TO_APPROVAL, State.PUBLISHING)
    sha = world.push(run)
    world.conn.execute("UPDATE action_ledger SET status = %s", (status,))
    world.conn.commit()
    world.reconciler().run_once()
    assert world.checks(sha) == []
    assert world.shown(run.initial_head_sha)[2] == view.TITLES[State.PUBLISHING]


def test_a_wrong_app_key_is_never_given_up(world: World) -> None:
    run = world.run()
    world.fake.faults.fail_before_apply("rest.*", status=401, times=None)
    r = world.reconciler()
    for _ in range(40):
        r.run_once()
        world.now += 900
    assert world.requests() == 40
    world.fake.faults.clear()  # the key was put right; the state did not change meanwhile
    r.run_once()
    assert len(world.checks(run.initial_head_sha)) == 1


def test_a_rate_limit_without_headers_is_a_pause_not_a_refusal(world: World) -> None:
    run = world.run()
    world.fake.faults.add(FaultRule(FaultKind.QUIET_RATE_LIMIT, "rest.create_check_run", times=8))
    r = world.reconciler()
    r.run_once()
    before = world.requests()
    world.now += 59
    r.run_once()
    assert world.requests() == before
    for _ in range(8):
        world.now += 60
        r.run_once()
    assert len(world.checks(run.initial_head_sha)) == 1


def test_a_lock_that_stays_busy_is_said_once(world: World, caplog: pytest.LogCaptureFixture) -> None:
    world.run()
    r = world.reconciler()
    with connect(db_url(world.conn)) as other:
        other.execute("SELECT pg_advisory_lock(hashtext(%s))", (LOCK,))
        for _ in range(BUSY_PASSES - 1):
            r.run_once()
        assert caplog.messages == []
        for _ in range(BUSY_PASSES):
            r.run_once()
        assert len([m for m in caplog.messages if LOCK in m]) == 1
    assert r.run_once() == 1


def test_a_bug_in_the_write_stays_out_of_the_run(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    run = world.run()

    def boom(*_a: object, **_k: object) -> None:
        raise ValueError("a bug")

    monkeypatch.setattr(sync, "write", boom)
    assert world.reconciler().run_once() == 0
    found = runs.get(world.conn, run.run_id)
    assert found is not None
    assert found.state is State.RECEIVED

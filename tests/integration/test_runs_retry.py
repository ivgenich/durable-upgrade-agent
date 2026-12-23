"""`ddra-admin runs retry` against Postgres: which runs it picks, the service's rules it keeps, the run it makes, and
that ddra-serve's drainer starts that run in its turn."""

from typing import Any

import pytest

from ddra.admin import runs_retry
from ddra.admin.retry_reasons import CRASHED, RETRYABLE
from ddra.admin.retry_select import RETRIED_AS, RETRY_OF
from ddra.app.drainer import Drainer
from ddra.core.repo_settings import AccountEntry, RepoEntry, RepoPolicy
from ddra.core.states import State
from ddra.storage import admission, runs
from ddra.storage.db import Conn
from tests.app.test_service import StubEngine, _db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"
ACCOUNT = 4242
DAY = 24 * 3600.0


def _pull(pr: int, head: str, *, state: str = "open", merged: bool = False, author: str = "dependabot[bot]") -> Any:
    return {
        "number": pr,
        "state": state,
        "merged": merged,
        "user": {"login": author, "type": "Bot" if author.endswith("[bot]") else "User"},
        "head": {"sha": head, "ref": f"dependabot/npm_and_yarn/x-{pr}", "repo": {"full_name": REPO}},
        "base": {"sha": "base2", "ref": "main"},
    }


class Fake:
    """GitHub as the command reads it: one pull per PR, and the account that holds the repo."""

    def __init__(self) -> None:
        self.pulls: dict[int, Any] = {}
        self.reads: list[int] = []

    def read_pull(self, repo: str, pr: int) -> Any:
        self.reads.append(pr)
        return self.pulls[pr]

    @staticmethod
    def account_of(repo: str) -> int:
        return ACCOUNT


CALL = 0.5  # the least one call reserves, for these tests


def _service(fake: Fake, policy: RepoPolicy | None = None, daily: float = 10.0) -> runs_retry.Service:
    return runs_retry.Service(
        policy=policy or RepoPolicy.from_repo_list((REPO,), "approve_first"),
        daily_usd=daily,
        read_pull=fake.read_pull,
        account_of=fake.account_of,
        call_usd=CALL,
    )


def _failed(conn: Conn, pr: int, reason: str = "docker_unavailable", repo: str = REPO, head: str = "") -> str:
    run = runs.create(conn, repo=repo, pr_number=pr, head_sha=head or f"h{pr}", base_sha="b")
    assert run is not None
    runs.transition(conn, run.run_id, State.FAILED, reason=reason)
    conn.commit()
    return run.run_id


def _go(conn: Conn, fake: Fake, **kw: Any) -> list[runs_retry.Line]:
    service = kw.pop("service", None) or _service(fake)
    return runs_retry.run(conn, service, since_s=kw.pop("since_s", DAY), **kw)


def test_an_outage_failure_gets_a_new_waiting_run_with_audit_on_both(conn: Conn) -> None:
    old = _failed(conn, 1)
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [dry] = _go(conn, fake)
    assert dry.skip is None
    assert dry.new_run is None
    assert dry.head == "h1"
    assert runs.active_for(conn, REPO, 1) is None  # the dry run changed nothing
    [line] = _go(conn, fake, apply=True)
    assert line.new_run == runs.run_id_for(REPO, 1, "h1", 1)  # the same head: its next generation
    new = runs.get(conn, line.new_run)
    assert new is not None
    assert new.state is State.RECEIVED
    assert new.base_sha == "base2"
    assert admission.is_waiting(conn, line.new_run)
    rows = conn.execute(
        "SELECT run_id, kind, data->>'run_id' FROM audit_events WHERE kind = ANY(%s) ORDER BY id",
        ([RETRIED_AS, RETRY_OF],),
    ).fetchall()
    assert rows == [(old, RETRIED_AS, line.new_run), (line.new_run, RETRY_OF, old)]


def test_a_listed_bots_pr_is_retried_only_while_the_bot_is_listed(conn: Conn) -> None:
    _failed(conn, 1)
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1", author="acme-updates[bot]")
    [refused] = _go(conn, fake)
    assert refused.skip == "author acme-updates[bot] is not an update bot"
    policy = RepoPolicy(repos={REPO: RepoEntry(extra_update_bots=["acme-updates[bot]"])}, names=(REPO,))
    [line] = _go(conn, fake, service=_service(fake, policy))
    assert line.skip is None


def test_running_it_twice_makes_one_run(conn: Conn) -> None:
    _failed(conn, 1)
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [first] = _go(conn, fake, apply=True)
    [second] = _go(conn, fake, apply=True)
    assert first.new_run is not None
    assert second.skip == f"already retried as {first.new_run}"
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (2,)


def test_a_moved_head_gets_a_run_for_the_current_head(conn: Conn) -> None:
    _failed(conn, 1)
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1-new")
    [line] = _go(conn, fake, apply=True)
    assert line.new_run == runs.run_id_for(REPO, 1, "h1-new")


@pytest.mark.parametrize(
    ("pull", "why"),
    [
        (_pull(1, "h1", state="closed"), "the PR is closed"),
        (_pull(1, "h1", state="closed", merged=True), "the PR is merged"),
        (_pull(1, "h1", author="someone"), "author someone is not an update bot"),
    ],
)
def test_a_closed_merged_or_human_pr_is_skipped(conn: Conn, pull: Any, why: str) -> None:
    _failed(conn, 1)
    fake = Fake()
    fake.pulls[1] = pull
    [line] = _go(conn, fake, apply=True)
    assert line.skip == why
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (1,)


def test_selection_takes_outage_failures_in_the_window_only(conn: Conn) -> None:
    outage = _failed(conn, 1, "github_unavailable")
    retired = _failed(conn, 2, "workflow_version_retired")
    _failed(conn, 3, "internal_error:KeyError")
    _failed(conn, 4, "workflow_cancelled")
    capped = runs.create(conn, repo=REPO, pr_number=5, head_sha="h5", base_sha="b")
    assert capped is not None
    runs.transition(conn, capped.run_id, State.NEEDS_HUMAN, reason="agent_budget")
    daily = runs.create(conn, repo=REPO, pr_number=8, head_sha="h8", base_sha="b")
    assert daily is not None
    runs.transition(conn, daily.run_id, State.NEEDS_HUMAN, reason="daily_cap")
    old = _failed(conn, 6, "model_unavailable")
    conn.execute("UPDATE repair_runs SET updated_at = now() - interval '2 days' WHERE run_id = %s", (old,))
    other = _failed(conn, 7, "docker_unavailable", repo="other/repo")
    conn.commit()
    fake = Fake()
    found = [line.run_id for line in _go(conn, fake)]
    assert found == [outage, retired, daily.run_id, other]
    assert [line.run_id for line in _go(conn, fake, repo="ACME/widget")] == [outage, retired, daily.run_id]
    assert old in [line.run_id for line in _go(conn, fake, since_s=3 * DAY)]


def test_a_run_a_daily_cap_stopped_is_retried_and_counts_toward_the_heads_runs(conn: Conn) -> None:
    run = runs.create(conn, repo=REPO, pr_number=5, head_sha="h5", base_sha="b")
    assert run is not None
    runs.transition(conn, run.run_id, State.NEEDS_HUMAN, reason="daily_cap")
    conn.commit()
    last = run.run_id
    fake = Fake()
    fake.pulls[5] = _pull(5, "h5")
    for _ in range(2):
        (line,) = _go(conn, fake, run_ids=[last], apply=True)
        assert line.new_run is not None, line
        assert admission.is_waiting(conn, line.new_run)
        last = line.new_run
        runs.transition(conn, last, State.NEEDS_HUMAN, reason="daily_cap")
        conn.commit()
    (line,) = _go(conn, fake, run_ids=[last], apply=True)
    assert line.skip is not None
    assert "already had 3 runs" in line.skip


def test_a_named_run_says_why_it_is_not_retried(conn: Conn) -> None:
    bug = _failed(conn, 1, "internal_error:KeyError")
    active = runs.create(conn, repo=REPO, pr_number=2, head_sha="h2", base_sha="b")
    assert active is not None
    conn.commit()
    lines = _go(conn, Fake(), run_ids=[bug, active.run_id, "nope"], apply=True)
    assert [line.skip for line in lines] == [
        "not an outage or a daily cap, so not retried",
        "still active (RECEIVED): only an ended run is retried",
        "no such run",
    ]


def test_a_repo_taken_off_the_list_gets_no_retry_and_no_github_call(conn: Conn) -> None:
    _failed(conn, 1, repo="old/repo")
    fake = Fake()
    [line] = _go(conn, fake, apply=True)
    assert line.skip == "old/repo is not listed in DDRA_REPOS"
    assert fake.reads == []
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (1,)


def _spent(conn: Conn, run_id: str, usd: float) -> None:
    conn.execute("UPDATE repair_runs SET account_id = %s WHERE run_id = %s", (ACCOUNT, run_id))
    conn.execute(
        "INSERT INTO spend_reservations (call_key, run_id, usd) VALUES (%s, %s, %s)", (f"{run_id}:k", run_id, usd)
    )
    conn.commit()


def test_a_capped_account_stays_capped(conn: Conn) -> None:
    other = runs.create(conn, repo="acme/other", pr_number=9, head_sha="h9", base_sha="b")
    assert other is not None
    _spent(conn, other.run_id, 3.0)  # the account's other repo used its whole cap
    _failed(conn, 1)
    policy = RepoPolicy(
        repos={REPO: RepoEntry(), "acme/other": RepoEntry()}, accounts={str(ACCOUNT): AccountEntry(daily_budget_usd=3)}
    )
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [line] = _go(conn, fake, service=_service(fake, policy), apply=True)
    assert line.skip == (
        f"capped: account {ACCOUNT} used $3.00 of its $3.00 in the last 24 hours; a first call reserves at least $0.50"
    )
    assert runs.active_for(conn, REPO, 1) is None
    roomy = RepoPolicy(repos=policy.repos, accounts={str(ACCOUNT): AccountEntry(daily_budget_usd=5)})
    [line] = _go(conn, fake, service=_service(fake, roomy), apply=True)
    assert line.new_run is not None


def test_the_service_wide_and_repo_caps_hold_too(conn: Conn) -> None:
    spender = runs.create(conn, repo=REPO, pr_number=9, head_sha="h9", base_sha="b")
    assert spender is not None
    _spent(conn, spender.run_id, 2.0)
    _failed(conn, 1)
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [line] = _go(conn, fake, service=_service(fake, daily=2.0))
    assert line.skip is not None
    assert line.skip.startswith("capped: all runs used $2.00 of its $2.00 in the last 24 hours")
    capped_repo = RepoPolicy(repos={REPO: RepoEntry(daily_budget_usd=1.5)})
    [line] = _go(conn, fake, service=_service(fake, capped_repo))
    assert line.skip is not None
    assert line.skip.startswith(f"capped: repo {REPO} used $2.00 of its $1.50 in the last 24 hours")


def test_a_pr_with_a_newer_or_active_run_is_skipped(conn: Conn) -> None:
    old = _failed(conn, 1)
    newer = runs.create(conn, repo=REPO, pr_number=1, head_sha="h1b", base_sha="b")
    assert newer is not None
    conn.commit()
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1b")
    [line] = _go(conn, fake, run_ids=[old], apply=True)
    assert line.skip == f"the PR has a newer run, {newer.run_id}"


def test_a_newer_run_in_another_letter_case_is_seen(conn: Conn) -> None:
    old = _failed(conn, 1)
    newer = runs.create(conn, repo=REPO.upper(), pr_number=1, head_sha="h1b", base_sha="b")
    assert newer is not None
    conn.commit()
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1b")
    [line] = _go(conn, fake, run_ids=[old], apply=True)
    assert line.skip == f"the PR has a newer run, {newer.run_id}"


def test_runs_on_the_head_in_another_letter_case_count(conn: Conn) -> None:
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    for _ in range(3):  # not outages: these count toward the head's limit (storage/head_runs.py)
        other = runs.create(conn, repo=REPO.upper(), pr_number=1, head_sha="h1", base_sha="b")
        assert other is not None
        runs.transition(conn, other.run_id, State.NEEDS_HUMAN, reason="rejected")
        conn.commit()
    _failed(conn, 1)
    lines = _go(conn, fake, apply=True)
    assert all(line.new_run is None for line in lines)
    assert any(line.skip == "its head already had 3 runs (limit 3; outage endings not counted)" for line in lines)


def test_a_head_that_had_three_runs_gets_no_fourth(conn: Conn) -> None:
    """Runs that did not end in an outage count; the outage failures (each retried) do not."""
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    _failed(conn, 1)
    for _ in range(3):  # each retry ends by a cap, then an outage ends a new run for the head
        *_, line = _go(conn, fake, apply=True)
        assert line.new_run is not None
        runs.transition(conn, line.new_run, State.NEEDS_HUMAN, reason="agent_budget")
        conn.commit()
        _failed(conn, 1)
    *_, line = _go(conn, fake, apply=True)
    assert line.skip == "its head already had 3 runs (limit 3; outage endings not counted)"


def test_a_head_ddra_pushed_is_skipped(conn: Conn) -> None:
    old = _failed(conn, 1)
    conn.execute(
        "INSERT INTO action_ledger (op_key, run_id, kind, status, repo, result_sha)"
        " VALUES ('k', %s, 'COMMIT', 'CONFIRMED', %s, 'ours')",
        (old, REPO),
    )
    conn.commit()
    fake = Fake()
    fake.pulls[1] = _pull(1, "ours")
    [line] = _go(conn, fake, apply=True)
    assert line.skip == "the PR's head is a commit ddra pushed"


def test_the_running_service_admits_the_retried_run_under_its_limit_and_list(conn: Conn) -> None:
    """The drainer starts waiting runs it did not make itself, in its turn: here after the run already doing work
    frees its place. A run of a repo the service no longer lists stays waiting."""
    busy = runs.create(conn, repo=REPO, pr_number=8, head_sha="h8", base_sha="b")
    assert busy is not None
    _failed(conn, 1)
    conn.commit()
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [line] = _go(conn, fake, apply=True)
    assert line.new_run is not None
    engine = StubEngine()
    url = _db_url(conn)
    Drainer(url, engine, max_active=1, allowed=lambda repo: repo == REPO).run_once()
    assert engine.started == []  # the limit is full
    runs.transition(conn, busy.run_id, State.CANCELLED, reason="pr_not_open")
    conn.commit()
    Drainer(url, engine, max_active=1, allowed=lambda repo: False).run_once()
    assert engine.started == []
    assert admission.is_waiting(conn, line.new_run)
    conn.commit()
    Drainer(url, engine, max_active=1, allowed=lambda repo: repo == REPO).run_once()
    assert engine.started == [line.new_run]


def test_two_retries_at_once_make_one_run(conn: Conn) -> None:
    """Both read the run before either made one: the second sees the first's run under the lock."""
    from ddra.admin import retry_create, retry_select

    _failed(conn, 1)
    [seen] = retry_select.candidates(conn, since_s=DAY, reasons=RETRYABLE)
    conn.commit()
    first = retry_create.make(conn, seen, head_sha="h1", base_sha="b")
    second = retry_create.make(conn, seen, head_sha="h1", base_sha="b")
    assert first.run_id is not None
    assert second == retry_create.Made(None, f"the PR has a newer run, {first.run_id}")


def _account_policy(cap: float) -> RepoPolicy:
    return RepoPolicy(
        repos={REPO: RepoEntry(), "acme/other": RepoEntry()},
        accounts={str(ACCOUNT): AccountEntry(daily_budget_usd=cap)},
    )


def test_a_cap_with_room_for_less_than_one_call_is_skipped(conn: Conn) -> None:
    """The workflow refuses a call when spent + the call's reservation passes the cap, not only at zero room."""
    other = runs.create(conn, repo="acme/other", pr_number=9, head_sha="h9", base_sha="b")
    assert other is not None
    _spent(conn, other.run_id, 3.0)
    _failed(conn, 1)
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [line] = _go(conn, fake, service=_service(fake, _account_policy(3.3)), apply=True)
    assert line.skip is not None
    assert line.skip.startswith(f"capped: account {ACCOUNT} used $3.00 of its $3.30")
    assert runs.active_for(conn, REPO, 1) is None


@pytest.mark.parametrize("apply", [False, True])
def test_runs_made_in_one_batch_count_against_the_cap(conn: Conn, apply: bool) -> None:
    """Room for one first call ($3 spent of $4, a call $0.50): the first PR gets a run, the second does not."""
    other = runs.create(conn, repo="acme/other", pr_number=9, head_sha="h9", base_sha="b")
    assert other is not None
    _spent(conn, other.run_id, 3.0)
    _failed(conn, 1)
    _failed(conn, 2)
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    fake.pulls[2] = _pull(2, "h2")
    first, second = _go(conn, fake, service=_service(fake, _account_policy(3.6)), apply=apply)
    assert first.skip is None
    assert second.skip == (
        f"capped: account {ACCOUNT} used $3.00 + $0.50 for runs made now of its $3.60 in the last 24 hours;"
        " a first call reserves at least $0.50"
    )


def test_a_crash_loop_is_retried_only_with_the_flag(conn: Conn) -> None:
    crashed = _failed(conn, 1, CRASHED)
    bug = _failed(conn, 2, "internal_error:KeyError")
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    fake.pulls[2] = _pull(2, "h2")
    assert _go(conn, fake, apply=True) == []  # not in the default selection
    [named] = _go(conn, fake, run_ids=[crashed], apply=True)
    assert named.skip == f"a crash loop: retried only with --include-crashed ({CRASHED})"
    [line] = _go(conn, fake, apply=True, include_crashed=True)  # in the window too; a bug still is not
    assert line.run_id == crashed
    assert line.new_run is not None
    assert "CRASH LOOP" in line.text(apply=True)
    [still] = _go(conn, fake, run_ids=[bug], apply=True, include_crashed=True)
    assert still.skip == "not an outage or a daily cap, so not retried"

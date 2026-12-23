"""Which runs `ddra-admin runs retry` looks at, read from the database.

By default: FAILED runs with a retryable reason (admin/retry_reasons.py, `allowed`) and runs a daily cap stopped
(NEEDS_HUMAN `daily_cap`) that ended in the window. With
run ids: those runs, whatever their state or age, so the command can say why one is not retried. Each row carries
what the checks need: the PR's newest run, and the run this one was already retried as, if any.
"""

from dataclasses import dataclass

from ddra.core.states import State
from ddra.storage import head_runs
from ddra.storage.db import Conn
from ddra.storage.spend_scope import DAILY_CAP

RETRIED_AS = "retried_as"  # audit kind on the old run: {"run_id": the new run}
RETRY_OF = "retry_of"  # audit kind on the new run: {"run_id": the old run, "reason": its reason}


@dataclass(frozen=True)
class Candidate:
    run_id: str
    repo: str
    pr_number: int
    head_sha: str
    state: State
    reason: str | None
    account_id: int | None
    newest: str  # the PR's newest run id (this one, unless the PR has had a run since)
    retried_as: str | None  # the run this one was already retried as


_COLUMNS = (
    "SELECT r.run_id, r.repo, r.pr_number, r.initial_head_sha, r.state, r.reason_code, r.account_id,"
    " (SELECT n.run_id FROM repair_runs n WHERE lower(n.repo) = lower(r.repo) AND n.pr_number = r.pr_number"
    "   ORDER BY n.created_at DESC, n.run_id DESC LIMIT 1),"
    " (SELECT a.data->>'run_id' FROM audit_events a WHERE a.run_id = r.run_id AND a.kind = %(retried)s"
    "   ORDER BY a.id DESC LIMIT 1)"
    " FROM repair_runs r"
)


def candidates(
    conn: Conn,
    *,
    since_s: float,
    reasons: frozenset[str],
    repo: str | None = None,
    run_ids: list[str] | None = None,
) -> list[Candidate]:
    """The runs to look at, oldest ending first: FAILED with one of `reasons` or stopped by a daily cap, ended
    within `since_s`. `run_ids` replaces the state, reason and window filters."""
    params: dict[str, object] = {"retried": RETRIED_AS, "repo": repo}
    if run_ids:
        where = " WHERE r.run_id = ANY(%(ids)s)"
        params["ids"] = run_ids
    else:
        where = (
            " WHERE (r.state = %(failed)s AND r.reason_code = ANY(%(reasons)s)"
            "  OR r.state = %(human)s AND r.reason_code = %(capped)s)"
            " AND r.updated_at > now() - make_interval(secs => %(since)s)"
        )
        params.update(failed=State.FAILED.value, reasons=sorted(reasons), since=since_s)
        params.update(human=State.NEEDS_HUMAN.value, capped=DAILY_CAP)
    where += " AND (%(repo)s::text IS NULL OR lower(r.repo) = lower(%(repo)s::text))"
    rows = conn.execute(_COLUMNS + where + " ORDER BY r.updated_at, r.run_id", params).fetchall()
    return [_candidate(row) for row in rows]


def _candidate(row: tuple[object, ...]) -> Candidate:
    run_id, repo, pr, head, state, reason, account, newest, retried = row
    return Candidate(
        run_id=str(run_id),
        repo=str(repo),
        pr_number=int(str(pr)),
        head_sha=str(head),
        state=State(str(state)),
        reason=None if reason is None else str(reason),
        account_id=None if account is None else int(str(account)),
        newest=str(newest),
        retried_as=None if retried is None else str(retried),
    )


def runs_for_head(conn: Conn, repo: str, pr_number: int, head_sha: str) -> int:
    """The head's runs as the per-head limit counts them: outage failures left out (storage/head_runs.py)."""
    return head_runs.counted(conn, repo, pr_number, head_sha)

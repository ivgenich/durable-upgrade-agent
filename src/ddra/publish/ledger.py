"""action_ledger rows. Every status change commits before the next GitHub call, so a crash leaves a true record."""

from dataclasses import dataclass
from enum import StrEnum

from ddra.storage import own_commits
from ddra.storage.db import Conn as Conn  # re-exported: older imports (and fixer-owned modules) still use it


class Status(StrEnum):
    INTENT = "INTENT"
    UNKNOWN = "UNKNOWN"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    NEEDS_HUMAN = "NEEDS_HUMAN"


@dataclass(frozen=True)
class Entry:
    op_key: str
    status: Status
    parent_sha: str | None  # None for a COMMENT row
    result_sha: str | None
    attempts: int
    last_error: str | None


def get(conn: Conn, op_key: str) -> Entry | None:
    row = conn.execute(
        "SELECT op_key, status, parent_sha, result_sha, attempts, last_error FROM action_ledger WHERE op_key = %s",
        (op_key,),
    ).fetchone()
    if row is None:
        return None
    return Entry(str(row[0]), Status(str(row[1])), _opt(row[2]), _opt(row[3]), int(str(row[4])), _opt(row[5]))


def _opt(value: object) -> str | None:
    return None if value is None else str(value)


def record_intent(conn: Conn, *, op_key: str, run_id: str, repo: str, branch: str, parent_sha: str) -> Entry:
    """Insert the intent once; a second call (after a crash) returns the existing row unchanged."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO action_ledger (op_key, run_id, kind, status, repo, branch, parent_sha)"
            " VALUES (%s, %s, 'COMMIT', 'INTENT', %s, %s, %s) ON CONFLICT (op_key) DO NOTHING",
            (op_key, run_id, repo, branch, parent_sha),
        )
    entry = get(conn, op_key)
    assert entry is not None
    return entry


def record_comment_intent(conn: Conn, *, op_key: str, run_id: str, repo: str) -> Entry:
    """A COMMENT row (the outcome edit of the proposal comment): no branch, no parent. Idempotent like a commit's."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO action_ledger (op_key, run_id, kind, status, repo)"
            " VALUES (%s, %s, 'COMMENT', 'INTENT', %s) ON CONFLICT (op_key) DO NOTHING",
            (op_key, run_id, repo),
        )
    entry = get(conn, op_key)
    assert entry is not None
    return entry


def count_attempt(conn: Conn, op_key: str) -> int:
    with conn.transaction():
        row = conn.execute(
            "UPDATE action_ledger SET attempts = attempts + 1, updated_at = now() WHERE op_key = %s RETURNING attempts",
            (op_key,),
        ).fetchone()
    assert row is not None
    return int(str(row[0]))


def refund_attempt(conn: Conn, op_key: str) -> None:
    """Take back an attempt GitHub refused before doing anything (a rate limit): it must not count toward the cap."""
    with conn.transaction():
        conn.execute(
            "UPDATE action_ledger SET attempts = GREATEST(attempts - 1, 0), updated_at = now() WHERE op_key = %s",
            (op_key,),
        )


def set_status(
    conn: Conn, op_key: str, status: Status, *, result_sha: str | None = None, error: str | None = None
) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE action_ledger SET status = %s, result_sha = COALESCE(%s, result_sha),"
            " last_error = COALESCE(%s, last_error), updated_at = now() WHERE op_key = %s",
            (status.value, result_sha, error, op_key),
        )


def is_our_commit(conn: Conn, sha: str) -> bool:
    """The event router ignores pushes of commits we made ourselves (the query lives in storage.own_commits)."""
    return own_commits.is_our_commit(conn, sha)


def for_run(conn: Conn, run_id: str) -> list[Entry]:
    """Every COMMIT row of one run (a run that has any may have written to its branch). The outcome comment's
    row is not one: it is written after the run ended and never touches the branch."""
    rows = conn.execute(
        "SELECT op_key, status, parent_sha, result_sha, attempts, last_error FROM action_ledger"
        " WHERE run_id = %s AND kind = 'COMMIT' ORDER BY created_at",
        (run_id,),
    ).fetchall()
    return [Entry(str(r[0]), Status(str(r[1])), _opt(r[2]), _opt(r[3]), int(str(r[4])), _opt(r[5])) for r in rows]


def unsettled_comments(conn: Conn, op_suffix: str, *, max_age_s: float) -> list[tuple[str, int]]:
    """(run id, attempts) of every COMMENT row `<run id><op_suffix>` still INTENT or UNKNOWN and younger than
    max_age_s: the drainer's notices that have not settled (never started, still running, lost, or unclear)."""
    rows = conn.execute(
        "SELECT run_id, attempts FROM action_ledger WHERE kind = 'COMMENT' AND status IN ('INTENT', 'UNKNOWN')"
        " AND op_key = run_id || %s AND created_at > now() - make_interval(secs => %s) ORDER BY created_at",
        (op_suffix, max_age_s),
    ).fetchall()
    return [(str(r[0]), int(str(r[1]))) for r in rows]


def comment_runs(conn: Conn, op_suffix: str, *, max_age_s: float) -> list[str]:
    """Run ids of every COMMENT row `<run id><op_suffix>` younger than max_age_s, whatever its status."""
    rows = conn.execute(
        "SELECT run_id FROM action_ledger WHERE kind = 'COMMENT' AND op_key = run_id || %s"
        " AND created_at > now() - make_interval(secs => %s) ORDER BY created_at",
        (op_suffix, max_age_s),
    ).fetchall()
    return [str(r[0]) for r in rows]


def expire_comments(conn: Conn, op_suffix: str, *, max_age_s: float, error: str) -> list[str]:
    """Mark NEEDS_HUMAN every COMMENT row `<run id><op_suffix>` still INTENT or UNKNOWN and max_age_s old or older.
    Returns their run ids."""
    with conn.transaction():
        rows = conn.execute(
            "UPDATE action_ledger SET status = 'NEEDS_HUMAN', last_error = %s, updated_at = now()"
            " WHERE kind = 'COMMENT' AND status IN ('INTENT', 'UNKNOWN') AND op_key = run_id || %s"
            " AND created_at <= now() - make_interval(secs => %s) RETURNING run_id",
            (error, op_suffix, max_age_s),
        ).fetchall()
    return [str(r[0]) for r in rows]


def advance_unsettled(conn: Conn, op_key: str, attempts: int, *, give_up: str | None = None) -> int | None:
    """Compare and set on an unsettled COMMENT row: only if it is still INTENT or UNKNOWN with `attempts`. Without
    `give_up`, add one to attempts and return the new count; with it, mark the row NEEDS_HUMAN (that error) and
    return `attempts`. None when the row moved meanwhile (settled, or another process advanced it): do nothing."""
    with conn.transaction():
        if give_up is None:
            row = conn.execute(
                "UPDATE action_ledger SET attempts = attempts + 1, updated_at = now() WHERE op_key = %s"
                " AND attempts = %s AND status IN ('INTENT', 'UNKNOWN') RETURNING attempts",
                (op_key, attempts),
            ).fetchone()
        else:
            row = conn.execute(
                "UPDATE action_ledger SET status = 'NEEDS_HUMAN', last_error = %s, updated_at = now()"
                " WHERE op_key = %s AND attempts = %s AND status IN ('INTENT', 'UNKNOWN') RETURNING attempts",
                (give_up, op_key, attempts),
            ).fetchone()
    return None if row is None else int(str(row[0]))


def settle_comment(conn: Conn, op_key: str, status: Status, *, error: str) -> None:
    """The notice's own end. CONFIRMED or REJECTED is written whatever the row says (it is what happened on GitHub).
    UNKNOWN is written only over an unsettled row: a notice that ends unclear after the drainer gave up on it
    (NEEDS_HUMAN, expired or capped) leaves that, so the row is not reopened and its end is not logged again."""
    with conn.transaction():
        conn.execute(
            "UPDATE action_ledger SET status = %s, last_error = %s, updated_at = now() WHERE op_key = %s"
            " AND (%s <> 'UNKNOWN' OR status IN ('INTENT', 'UNKNOWN'))",
            (status.value, error, op_key, status.value),
        )

"""Migration 0004_repo_case on a database at 0003 that holds rows: the one-active-run index ignores letter case,
audit_events gets its run index, and two active runs that differ only by case stop the migration with a clear
message, leaving nothing of it applied."""

import io

import psycopg
import pytest

from ddra.admin.cli import main
from ddra.storage.migrate import RefusedMigrationError, applied, check, migrate
from ddra.storage.migration_files import load

pytestmark = pytest.mark.integration
Conn = psycopg.Connection[tuple[object, ...]]
UP_TO_0003 = load()[:3]
VERSION = 4


def _at_0003(conn: Conn) -> None:
    migrate(conn, UP_TO_0003)
    assert sorted(applied(conn)) == [1, 2, 3]
    conn.commit()


def _insert(conn: Conn, run_id: str, repo: str, pr: int, *, terminal: bool) -> None:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal)"
        " VALUES (%s, %s, %s, 'h', 'b', %s, %s)",
        (run_id, repo, pr, "NEEDS_HUMAN" if terminal else "RECEIVED", terminal),
    )
    conn.execute("INSERT INTO audit_events (run_id, kind) VALUES (%s, 'created')", (run_id,))


def _indexes(conn: Conn) -> set[str]:
    rows = conn.execute("SELECT indexname FROM pg_indexes WHERE tablename IN ('repair_runs', 'audit_events')")
    names = {str(r[0]) for r in rows.fetchall()}
    conn.commit()
    return names


def _rows(conn: Conn) -> list[tuple[object, ...]]:
    rows = conn.execute("SELECT run_id, repo, terminal FROM repair_runs ORDER BY run_id").fetchall()
    conn.commit()
    return rows


def test_it_is_pending_on_a_database_at_0003(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        _at_0003(conn)
        assert check(conn) == [VERSION]


def test_it_applies_on_a_database_at_0003_and_keeps_every_row(blank_db: str) -> None:
    """Ended runs of one PR in two spellings are allowed: only active runs must be one per PR."""
    with psycopg.connect(blank_db) as conn:
        _at_0003(conn)
        _insert(conn, "old-ended", "Acme/Widget", 3, terminal=True)
        _insert(conn, "new-ended", "acme/widget", 3, terminal=True)
        _insert(conn, "live", "acme/widget", 3, terminal=False)
        conn.commit()
        before = _rows(conn)
        assert migrate(conn).ran == [VERSION]
        assert _rows(conn) == before
        found = _indexes(conn)
        assert {"repair_runs_one_active_per_pr_lower", "audit_events_run_kind", "audit_events_no_run"} <= found
        assert "repair_runs_one_active_per_pr" not in found
        with pytest.raises(psycopg.errors.UniqueViolation):
            _insert(conn, "second", "ACME/widget", 3, terminal=False)
        conn.rollback()
        assert check(conn) == []


def test_two_active_runs_differing_only_by_case_stop_it_and_name_both(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        _at_0003(conn)
        _insert(conn, "run-a", "Acme/Widget", 3, terminal=False)
        _insert(conn, "run-b", "acme/widget", 3, terminal=False)
        _insert(conn, "other-pr", "Acme/Widget", 4, terminal=False)
        conn.commit()
        with pytest.raises(RefusedMigrationError, match=r"0004_repo_case stopped: .*acme/widget#3: run-a, run-b"):
            migrate(conn)
        assert sorted(applied(conn)) == [1, 2, 3]  # nothing of 0004 applied
        out = io.StringIO()
        assert main(["--database-url", blank_db, "migrate"], out=out) == 1  # one line, no traceback
        assert out.getvalue().startswith("ddra-admin: migration 0004_repo_case stopped: ")
        assert "let each of these pull requests keep one active run" in out.getvalue()
        found = _indexes(conn)
        assert "repair_runs_one_active_per_pr" in found
        assert "audit_events_run_kind" not in found
        conn.execute("UPDATE repair_runs SET state = 'NEEDS_HUMAN', terminal = true WHERE run_id = 'run-b'")
        conn.commit()
        assert migrate(conn).ran == [VERSION]  # once one of them has ended, it applies

"""A migration that deadlocks with another session stops with an error that names it, and nothing of it is applied.

The other session wrote to audit_events and then reads repair_runs, while 0004_repo_case holds repair_runs and
waits to build its index on audit_events.
"""

import threading
import time

import psycopg
import psycopg.sql
import pytest

from ddra.storage.migrate import DeadlockError, applied, migrate
from ddra.storage.migration_files import load

pytestmark = pytest.mark.integration
Conn = psycopg.Connection[tuple[object, ...]]


def _waits_on_audit_events(probe: Conn) -> bool:
    row = probe.execute(
        "SELECT count(*) FROM pg_locks WHERE NOT granted AND relation = 'audit_events'::regclass"
    ).fetchone()
    return bool(row and int(str(row[0])) > 0)


def test_a_deadlock_with_another_session_names_the_migration(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        migrate(conn, load()[:3])
        conn.commit()
    # Postgres looks for a deadlock once per wait, after deadlock_timeout. 5 s for the migration's session leaves
    # room for a slow runner between the wait and the other session's read, and stays under its 10 s lock limit.
    with psycopg.connect(blank_db, autocommit=True) as admin:
        name = admin.execute("SELECT current_database()").fetchone()
        admin.execute(
            psycopg.sql.SQL("ALTER DATABASE {} SET deadlock_timeout = '5s'").format(
                psycopg.sql.Identifier(str(name[0]) if name else "")
            )
        )
    errors: list[BaseException] = []

    def run() -> None:
        with psycopg.connect(blank_db) as mig:
            try:
                migrate(mig)
            except BaseException as exc:  # handed to the test thread
                errors.append(exc)

    with psycopg.connect(blank_db) as other, psycopg.connect(blank_db, autocommit=True) as probe:
        other.execute("SET deadlock_timeout = '30s'")  # the migration's session finds the deadlock, not this one
        other.execute("INSERT INTO audit_events (run_id, kind) VALUES (NULL, 'inbox_dead')")
        worker = threading.Thread(target=run)
        worker.start()
        deadline = time.monotonic() + 10
        while not _waits_on_audit_events(probe):
            assert time.monotonic() < deadline, "the migration never waited on audit_events"
            time.sleep(0.05)
        other.execute("SELECT count(*) FROM repair_runs").fetchone()  # waits until the migration gives up
        other.commit()
        worker.join(timeout=30)
    assert len(errors) == 1
    assert isinstance(errors[0], DeadlockError)
    assert str(errors[0]).startswith("migration 0004_repo_case stopped: a deadlock with another session;")
    with psycopg.connect(blank_db) as conn:
        assert sorted(applied(conn)) == [1, 2, 3]

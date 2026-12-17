"""Start-up with a locked-down user, a busy lock, a foreign or leftover object, or a dropped connection: each ends
in a clear error or succeeds, never a hang or a raw error from the clean-up."""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from ddra.storage.migrate import LOCK, ForeignTableError, LockBusyError, MigrationError, PrivilegeError, migrate
from ddra.storage.migration_files import from_bytes, load
from ddra.storage.schema_adopt import PROBE_SCHEMA, AdoptionError

pytestmark = pytest.mark.integration
Conn = psycopg.Connection[tuple[object, ...]]


@pytest.fixture
def dml_role(blank_db: str) -> Iterator[str]:
    """A login role with CONNECT, USAGE on public and only SELECT/INSERT/UPDATE/DELETE on its tables. Yields its URL."""
    name, password = f"ddra_dml_{uuid.uuid4().hex[:8]}", uuid.uuid4().hex
    with psycopg.connect(blank_db, autocommit=True) as admin:
        admin.execute(f"CREATE ROLE {name} LOGIN PASSWORD '{password}'")
        admin.execute(f"GRANT CONNECT ON DATABASE {admin.info.dbname} TO {name}")
        admin.execute(f"GRANT USAGE ON SCHEMA public TO {name}")
        admin.execute(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {name}"
        )
        admin.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO {name}")
    try:
        yield make_conninfo(blank_db, user=name, password=password)
    finally:
        with psycopg.connect(blank_db, autocommit=True) as admin:
            admin.execute(f"DROP OWNED BY {name}")
            admin.execute(f"DROP ROLE {name}")


def test_a_dml_only_user_starts_on_a_migrated_database(blank_db: str, dml_role: str) -> None:
    with psycopg.connect(blank_db) as owner:
        assert migrate(owner).ran == [m.version for m in load()]
    with psycopg.connect(dml_role) as limited:
        out = migrate(limited)
    assert (out.ran, out.adopted) == ([], None)


def test_a_dml_only_user_on_a_fresh_database_is_told_which_grant(blank_db: str, dml_role: str) -> None:
    with psycopg.connect(dml_role) as limited, pytest.raises(PrivilegeError, match="GRANT CREATE ON DATABASE"):
        migrate(limited)


def test_a_leftover_probe_schema_gets_a_clear_message(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        conn.execute(f"CREATE SCHEMA {PROBE_SCHEMA}")
        conn.commit()
        with pytest.raises(AdoptionError, match=f"a schema named {PROBE_SCHEMA} already exists"):
            migrate(conn)


def test_a_foreign_schema_migrations_table_is_named(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        conn.execute("CREATE TABLE schema_migrations (version bigint PRIMARY KEY, dirty boolean NOT NULL)")
        conn.commit()
        with pytest.raises(ForeignTableError, match="Another migration tool"):
            migrate(conn)


def test_the_lock_wait_gives_up_with_a_clear_error(blank_db: str) -> None:
    with psycopg.connect(blank_db, autocommit=True) as holder, psycopg.connect(blank_db) as conn:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (LOCK,))
        with pytest.raises(MigrationError, match="waiting for the schema-migration lock"):
            migrate(conn, lock_wait_s=1.5)


def test_a_migration_does_not_queue_behind_a_busy_table(conn: Conn, blank_db: str) -> None:
    n = len(load()) + 1
    todo = [*load(), from_bytes(n, "add_col", b"ALTER TABLE repair_runs ADD COLUMN extra int")]
    with psycopg.connect(blank_db) as busy:
        busy.execute("SELECT count(*) FROM repair_runs")  # holds ACCESS SHARE until its transaction ends
        with pytest.raises(
            LockBusyError, match=rf"{n:04d}_add_col waited 0\.3 s for a lock on table repair_runs"
        ) as err:
            migrate(conn, todo, lock_timeout_ms=300)
        assert "pg_stat_activity" in str(err.value)
        assert "ddra-live" in str(err.value)
        busy.rollback()
    assert migrate(conn, todo).ran == [n]


def test_a_dropped_connection_shows_the_real_error(blank_db: str) -> None:
    todo = [*load(), from_bytes(len(load()) + 1, "kill", b"SELECT pg_terminate_backend(pg_backend_pid())")]
    with psycopg.connect(blank_db) as conn, pytest.raises(psycopg.OperationalError):
        migrate(conn, todo)
    with psycopg.connect(blank_db) as again:  # the lock went with the session
        row = again.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (LOCK,)).fetchone()
        assert row == (True,)


def test_a_schema_whose_name_needs_quotes_is_adopted(blank_db: str) -> None:
    with psycopg.connect(blank_db, autocommit=True) as admin:
        admin.execute('CREATE SCHEMA "Odd Name"')
    with psycopg.connect(blank_db) as conn:
        conn.execute('SET search_path TO "Odd Name"')  # for the session, not one transaction
        conn.commit()
        assert migrate(conn, load()[:1]).ran == [1]
        conn.execute("DROP TABLE schema_migrations")
        conn.commit()
        out = migrate(conn)  # adopts the baseline, then runs the later files in that schema
    assert (out.adopted, out.adopted_ran_baseline) == (1, False)
    assert out.ran == [m.version for m in load()[1:]]

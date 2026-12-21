"""The migration rules: a changed file and a newer database are hard errors, each migration is its own transaction,
and two starters cannot race (an advisory lock)."""

import threading
import time

import psycopg
import pytest

from ddra.storage.migrate import (
    LOCK,
    ChangedMigrationError,
    DatabaseNewerError,
    MigrationError,
    Outcome,
    RefusedMigrationError,
    applied,
    migrate,
)
from ddra.storage.migration_files import Migration, from_bytes, load
from ddra.storage.schema_adopt import AdoptionError

pytestmark = pytest.mark.integration
Conn = psycopg.Connection[tuple[object, ...]]


SHIPPED = [m.version for m in load()]


def _with(*extra: tuple[str, str]) -> list[Migration]:
    shipped = load()
    return shipped + [from_bytes(len(shipped) + i, name, sql.encode()) for i, (name, sql) in enumerate(extra, 1)]


def test_an_applied_migration_whose_file_changed_is_refused(conn: Conn) -> None:
    conn.execute("UPDATE schema_migrations SET sha256 = 'not-the-file' WHERE version = 1")
    conn.commit()
    with pytest.raises(ChangedMigrationError, match="0001_baseline was applied"):
        migrate(conn)


def test_a_database_newer_than_the_code_is_refused(conn: Conn) -> None:
    conn.execute("INSERT INTO schema_migrations (version, name, sha256) VALUES (99, 'later', 'x')")
    conn.commit()
    with pytest.raises(DatabaseNewerError, match="schema version 0099, newer than this code knows"):
        migrate(conn)


def test_new_migrations_apply_in_order(conn: Conn) -> None:
    todo = _with(("add_t", "CREATE TABLE t (id int)"), ("add_col", "ALTER TABLE t ADD COLUMN v text"))
    n = len(SHIPPED)
    assert migrate(conn, todo).ran == [n + 1, n + 2]
    assert sorted(applied(conn)) == [*SHIPPED, n + 1, n + 2]
    assert migrate(conn, todo).ran == []


def test_a_failing_migration_leaves_nothing_of_itself(conn: Conn) -> None:
    todo = _with(("ok", "CREATE TABLE t (id int)"), ("bad", "CREATE TABLE u (id int); SELECT no_such_column FROM t"))
    with pytest.raises(psycopg.errors.UndefinedColumn):
        migrate(conn, todo)
    assert sorted(applied(conn)) == [*SHIPPED, len(SHIPPED) + 1]  # "ok" committed on its own; "bad" rolled back whole
    assert conn.execute("SELECT to_regclass('u')").fetchone() == (None,)


def test_a_migration_that_refuses_its_data_names_itself_and_leaves_nothing(conn: Conn) -> None:
    refuse = (
        "CREATE TABLE u (id int); DO $$ BEGIN RAISE EXCEPTION 'rows a-1, a-2 clash' USING HINT = 'End one.'; END $$"
    )
    with pytest.raises(RefusedMigrationError) as caught:
        migrate(conn, _with(("check_rows", refuse)))
    n = len(SHIPPED) + 1
    assert str(caught.value) == (
        f"migration {n:04d}_check_rows stopped: rows a-1, a-2 clash. Nothing of it was applied. End one."
    )
    assert sorted(applied(conn)) == SHIPPED
    assert conn.execute("SELECT to_regclass('u')").fetchone() == (None,)


def test_a_hand_changed_table_is_not_adopted(conn: Conn) -> None:
    conn.execute("ALTER TABLE repair_runs ALTER COLUMN reason_code TYPE varchar(10)")
    conn.execute("DROP TABLE schema_migrations")
    conn.commit()
    with pytest.raises(AdoptionError, match="reason_code"):
        migrate(conn)
    assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (0,)


def test_two_concurrent_starters_both_succeed_and_apply_once(blank_db: str) -> None:
    gate = threading.Barrier(2)
    results: list[Outcome | BaseException] = []

    def start() -> None:
        try:
            with psycopg.connect(blank_db) as c:
                gate.wait()
                results.append(migrate(c))
        except BaseException as exc:
            results.append(exc)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    outcomes = [r for r in results if isinstance(r, Outcome)]
    assert len(outcomes) == 2, results
    assert sorted(o.ran for o in outcomes) == [[], SHIPPED]
    with psycopg.connect(blank_db) as c:
        assert sorted(applied(c)) == SHIPPED


def test_a_starter_waits_while_another_holds_the_lock(blank_db: str) -> None:
    done = threading.Event()
    errors: list[MigrationError | Exception] = []

    def start() -> None:
        try:
            with psycopg.connect(blank_db) as c:
                migrate(c)
        except Exception as exc:
            errors.append(exc)
        done.set()

    with psycopg.connect(blank_db, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (LOCK,))
        t = threading.Thread(target=start)
        t.start()
        time.sleep(1.0)
        assert not done.is_set()  # blocked on the lock
        holder.execute("SELECT pg_advisory_unlock(hashtext(%s))", (LOCK,))
        assert done.wait(30)
    t.join()
    assert errors == []

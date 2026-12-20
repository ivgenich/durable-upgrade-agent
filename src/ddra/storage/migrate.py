"""Bring the database to the code's schema version: numbered migrations, recorded in schema_migrations.

ddra-serve, ddra-live, `ddra-admin migrate` and the tests call migrate(). Under an advisory lock
(storage/migration_lock.py), so two starters cannot race (the second waits, then finds nothing to do):

1. schema_migrations is created if missing.
2. A database built before migrations (our tables, no rows here) is adopted: storage/schema_adopt.py.
3. Every recorded migration must still match its file (sha256), and none may be unknown to this code.
4. Each pending migration runs in its own transaction, together with its schema_migrations row, with a short
   lock_timeout: a migration that would queue behind the live service's locks fails instead of stalling it. A
   migration may check the data before it changes anything and stop with RAISE EXCEPTION; that becomes a
   RefusedMigrationError.

check() does steps 3 and the pending list without changing anything (`ddra-admin prune` uses it).

DBOS's own tables (schema `dbos`) are not ours: DBOS creates and migrates them itself at launch.
"""

import contextlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

import psycopg

from ddra.storage import migration_lock, schema_adopt
from ddra.storage.db import Conn
from ddra.storage.migration_files import Migration, load

LOCK = migration_lock.KEY
LOCK_TIMEOUT_MS = 10_000  # per migration transaction: how long one statement may wait for a table lock
_COLUMNS = {"version", "name", "sha256", "applied_at"}


class MigrationError(RuntimeError):
    pass


class ChangedMigrationError(MigrationError):
    pass


class DatabaseNewerError(MigrationError):
    pass


class PrivilegeError(MigrationError):
    pass


class ForeignTableError(MigrationError):
    pass


class LockBusyError(MigrationError):
    pass


class DeadlockError(MigrationError):
    pass


class RefusedMigrationError(MigrationError):
    """A migration's own check stopped it (a RAISE EXCEPTION in its SQL): a person must act on the data."""


@dataclass
class Outcome:
    ran: list[int] = field(default_factory=list)  # versions whose SQL ran now
    adopted: int | None = None  # the baseline recorded for a database built before migrations
    adopted_ran_baseline: bool = False  # adoption had to run the baseline (an older layout)


def migrate(
    conn: Conn,
    migrations: list[Migration] | None = None,
    *,
    lock_wait_s: float = migration_lock.WAIT_S,
    lock_timeout_ms: int = LOCK_TIMEOUT_MS,
) -> Outcome:
    """Call with no transaction open. `migrations`: the shipped files unless a test passes its own."""
    todo = load() if migrations is None else migrations
    conn.commit()
    try:
        migration_lock.acquire(conn, wait_s=lock_wait_s)
    except migration_lock.LockTimeoutError as exc:
        raise MigrationError(str(exc)) from None
    try:
        return _migrate_locked(conn, todo, lock_timeout_ms)
    except psycopg.errors.InsufficientPrivilege as exc:
        raise PrivilegeError(_privilege_message(conn, exc)) from exc
    finally:
        _release(conn)


def check(conn: Conn, migrations: list[Migration] | None = None) -> list[int]:
    """The versions still to apply; raises as migrate() would on a changed file or a newer database. Changes
    nothing and takes no lock."""
    todo = load() if migrations is None else migrations
    with conn.transaction():
        if not _table_exists(conn):
            return [m.version for m in todo]
        done = applied(conn)
    _check(done, todo)
    return [m.version for m in todo if m.version not in done]


def applied(conn: Conn) -> dict[int, tuple[str, str]]:
    """version -> (name, sha256), from schema_migrations."""
    _require_our_columns(conn)
    rows = conn.execute("SELECT version, name, sha256 FROM schema_migrations").fetchall()
    return {int(str(v)): (str(n), str(h)) for v, n, h in rows}


def _migrate_locked(conn: Conn, todo: list[Migration], lock_timeout_ms: int) -> Outcome:
    out = Outcome()
    with conn.transaction():
        if not _table_exists(conn):  # skipped when present: CREATE ... IF NOT EXISTS needs CREATE on the schema
            conn.execute(
                "CREATE TABLE schema_migrations (version integer PRIMARY KEY, name text NOT NULL,"
                " sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
            )
    done = _read(conn)
    if not done and todo:
        with (
            _name_lock_waits(conn, f"{todo[0].version:04d}_{todo[0].name} (adoption)", lock_timeout_ms),
            conn.transaction(),
        ):
            _set_lock_timeout(conn, lock_timeout_ms)
            if schema_adopt.has_our_tables(conn, todo[0]):
                out.adopted_ran_baseline = schema_adopt.adopt(conn, todo[0])
                _record(conn, todo[0])
                out.adopted = todo[0].version
        done = _read(conn)
    _check(done, todo)
    for mig in todo:
        if mig.version in done:
            continue
        with (
            _name_refusal(f"{mig.version:04d}_{mig.name}"),
            _name_lock_waits(conn, f"{mig.version:04d}_{mig.name}", lock_timeout_ms),
            conn.transaction(),
        ):
            _set_lock_timeout(conn, lock_timeout_ms)
            conn.execute(mig.sql)
            _record(conn, mig)
        out.ran.append(mig.version)
    return out


@contextlib.contextmanager
def _name_lock_waits(conn: Conn, label: str, lock_timeout_ms: int) -> Iterator[None]:
    """Turn a lock_timeout, or a deadlock, into an error that names the migration and says what to do."""
    try:
        yield
    except psycopg.errors.DeadlockDetected as exc:
        raise DeadlockError(
            f"migration {label} stopped: a deadlock with another session; nothing of it was applied. Stop the"
            " service and run it again."
        ) from exc
    except psycopg.errors.LockNotAvailable as exc:
        table = _locked_table(conn, exc)
        on = f" on table {table}" if table else ""
        raise LockBusyError(
            f"migration {label} waited {lock_timeout_ms / 1000:g} s for a lock{on} and stopped; nothing of it was"
            " applied. Another session holds a lock on that table. Find it in pg_stat_activity (often an open"
            " ddra-live run, or a psql session left inside a transaction), end it, and start again."
        ) from exc


@contextlib.contextmanager
def _name_refusal(label: str) -> Iterator[None]:
    """Turn a migration's RAISE EXCEPTION into an error that names the migration and keeps its message and hint."""
    try:
        yield
    except psycopg.errors.RaiseException as exc:
        hint = f" {exc.diag.message_hint}" if exc.diag.message_hint else ""
        raise RefusedMigrationError(
            f"migration {label} stopped: {exc.diag.message_primary}. Nothing of it was applied.{hint}"
        ) from exc


def _locked_table(conn: Conn, exc: psycopg.Error) -> str | None:
    """The table named in the error, by name or by OID (resolved through a regclass cast), or None."""
    text = f"{exc} {exc.diag.context or ''}"
    m = re.search(r'relation "?([^" ]+)"?', text)
    if m is None:
        return None
    if not m.group(1).isdigit():
        return m.group(1)
    if conn.closed or conn.broken:
        return f"with OID {m.group(1)}"
    try:
        with conn.transaction():
            row = conn.execute("SELECT %s::oid::regclass::text", (int(m.group(1)),)).fetchone()
    except psycopg.Error:
        return f"with OID {m.group(1)}"
    return str(row[0]) if row else f"with OID {m.group(1)}"


def _table_exists(conn: Conn) -> bool:
    row = conn.execute("SELECT to_regclass('schema_migrations')").fetchone()
    return row is not None and row[0] is not None


def _require_our_columns(conn: Conn) -> None:
    rows = conn.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = to_regclass('schema_migrations')"
        " AND attnum > 0 AND NOT attisdropped"
    ).fetchall()
    found = {str(r[0]) for r in rows}
    if not found >= _COLUMNS:
        raise ForeignTableError(
            f"the table schema_migrations has columns {sorted(found)}, not ddra's {sorted(_COLUMNS)}. Another"
            " migration tool (golang-migrate, for one) made it. Give ddra its own database, or its own schema"
            " through the user's search_path."
        )


def _set_lock_timeout(conn: Conn, ms: int) -> None:
    conn.execute(f"SET LOCAL lock_timeout = {int(ms)}")


def _read(conn: Conn) -> dict[int, tuple[str, str]]:
    with conn.transaction():  # its own transaction: each migration below must commit, not become a savepoint
        return applied(conn)


def _record(conn: Conn, mig: Migration) -> None:
    conn.execute(
        "INSERT INTO schema_migrations (version, name, sha256) VALUES (%s, %s, %s)", (mig.version, mig.name, mig.sha256)
    )


def _release(conn: Conn) -> None:
    """Never hide the real error: on a dead connection Postgres has dropped the lock already."""
    if conn.closed or conn.broken:
        return
    with contextlib.suppress(psycopg.Error):
        conn.rollback()
        migration_lock.release(conn)


def _privilege_message(conn: Conn, exc: psycopg.errors.InsufficientPrivilege) -> str:
    who = conn.info.user
    db = conn.info.dbname
    return (
        f"the database user {who!r} lacks a privilege the schema migrations need ({exc.diag.message_primary})."
        f" A fresh install or an adoption builds tables and a scratch schema: use the database's owner, or"
        f' GRANT CREATE ON DATABASE "{db}" TO "{who}" and GRANT CREATE ON SCHEMA public TO "{who}".'
        ' A "must be owner" error needs the owner: run it as the owner of the table it names.'
        " Once migrated, the schema migrations pass with a user that has only SELECT, INSERT, UPDATE and DELETE,"
        " until a later release brings a new migration. DBOS's own schema needs more, and that is not tested."
    )


def _check(done: dict[int, tuple[str, str]], todo: list[Migration]) -> None:
    known = {m.version: m for m in todo}
    newer = sorted(v for v in done if v not in known)
    if newer:
        latest = max(known, default=0)
        raise DatabaseNewerError(
            f"the database has schema version {newer[-1]:04d}, newer than this code knows (latest {latest:04d})."
            " A newer release migrated it. Run that release or a newer one, or restore a backup taken before it."
        )
    for version, (name, sha) in sorted(done.items()):
        mig = known[version]
        if sha != mig.sha256:
            raise ChangedMigrationError(
                f"migration {version:04d}_{name} was applied with sha256 {sha[:12]}..., but its file now has"
                f" {mig.sha256[:12]}... An applied migration must never be edited: restore the file and put the"
                " change in a new migration."
            )

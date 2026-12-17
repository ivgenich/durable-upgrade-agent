"""Bring the database to the code's schema version: numbered migrations, recorded in schema_migrations.

Every start (ddra-serve, ddra-live, `ddra-admin migrate`, the tests) calls migrate(). Under a Postgres advisory
lock, so two starters cannot race (the second waits, then finds nothing to do):

1. schema_migrations is created if missing.
2. A database built before migrations (our tables, no rows here) is adopted: storage/schema_adopt.py.
3. Every recorded migration must still match its file (sha256), and none may be unknown to this code.
4. Each pending migration runs in its own transaction, together with its schema_migrations row.

DBOS's own tables (schema `dbos`) are not ours: DBOS creates and migrates them itself at launch.
"""

from dataclasses import dataclass, field

from ddra.storage import schema_adopt
from ddra.storage.db import Conn
from ddra.storage.migration_files import Migration, load

LOCK = "ddra:schema-migrations"  # hashtext() of this is the advisory lock key


class MigrationError(RuntimeError):
    pass


class ChangedMigrationError(MigrationError):
    pass


class DatabaseNewerError(MigrationError):
    pass


@dataclass
class Outcome:
    ran: list[int] = field(default_factory=list)  # versions whose SQL ran now
    adopted: int | None = None  # the baseline recorded for a database built before migrations
    adopted_ran_baseline: bool = False  # adoption had to run the baseline (an older layout)


def migrate(conn: Conn, migrations: list[Migration] | None = None) -> Outcome:
    """Call with no transaction open. `migrations`: the shipped files unless a test passes its own."""
    todo = load() if migrations is None else migrations
    conn.commit()
    conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (LOCK,))
    conn.commit()
    try:
        return _migrate_locked(conn, todo)
    finally:
        conn.rollback()
        conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (LOCK,))
        conn.commit()


def applied(conn: Conn) -> dict[int, tuple[str, str]]:
    """version -> (name, sha256), from schema_migrations."""
    rows = conn.execute("SELECT version, name, sha256 FROM schema_migrations").fetchall()
    return {int(str(v)): (str(n), str(h)) for v, n, h in rows}


def _migrate_locked(conn: Conn, todo: list[Migration]) -> Outcome:
    out = Outcome()
    with conn.transaction():
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version integer PRIMARY KEY, name text NOT NULL,"
            " sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
    done = _read(conn)
    if not done and todo:
        with conn.transaction():  # one transaction: the check, any baseline run and its row
            if schema_adopt.has_our_tables(conn, todo[0]):
                out.adopted_ran_baseline = schema_adopt.adopt(conn, todo[0])
                _record(conn, todo[0])
                out.adopted = todo[0].version
        done = _read(conn)
    _check(done, todo)
    for mig in todo:
        if mig.version in done:
            continue
        with conn.transaction():
            conn.execute(mig.sql)
            _record(conn, mig)
        out.ran.append(mig.version)
    return out


def _read(conn: Conn) -> dict[int, tuple[str, str]]:
    with conn.transaction():  # its own transaction: each migration below must commit, not become a savepoint
        return applied(conn)


def _record(conn: Conn, mig: Migration) -> None:
    conn.execute(
        "INSERT INTO schema_migrations (version, name, sha256) VALUES (%s, %s, %s)", (mig.version, mig.name, mig.sha256)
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

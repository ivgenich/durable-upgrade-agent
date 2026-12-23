"""Backups of the service database: `pg_dump -Fc` into ~/Library/Application Support/ddra/backups, 14 kept.

The dump holds everything the service knows: runs, the ledger of GitHub writes, usage rows and the DBOS workflow
state (schema `dbos`). The password never goes on argv (where `ps` shows it): it is taken out of the URL and passed
in PGPASSWORD. Errors are masked. `restore` creates the target database if needed and refuses one that already
has tables, so it never overwrites a live database; point DDRA_DATABASE_URL at the restored one.

`tools.prefix` runs the Postgres tools somewhere else, e.g. inside the compose container
(`docker exec -i -e PGPASSWORD <postgres container>`), and `tools.host` is then the address they use to reach the
database from there.
"""

import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from ddra.offhost import envelope

KEEP = 14
PREFIX = "ddra-"
SUFFIX = ".dump"


class BackupError(RuntimeError):
    """pg_dump or pg_restore failed, or the URL cannot be read. The message never contains the password."""


Run = Callable[..., tuple[int, str]]  # (argv, *, env, stdin, stdout) -> (exit code, stderr text)


def run_tool(
    argv: list[str], *, env: dict[str, str], stdin: BinaryIO | None, stdout: BinaryIO | None
) -> tuple[int, str]:
    done = subprocess.run(argv, env=env, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE, check=False)  # noqa: S603
    return done.returncode, done.stderr.decode(errors="replace")


@dataclass(frozen=True)
class Tools:
    prefix: tuple[str, ...] = ()  # nothing: pg_dump and pg_restore from PATH (Homebrew)
    host: str | None = None  # host:port the tools use instead of the URL's (inside a container: 127.0.0.1:5432)


LOCAL = Tools()  # pg_dump and pg_restore from PATH


@dataclass(frozen=True)
class DbUrl:
    without_password: str
    password: str | None
    dbname: str

    def with_db(self, name: str) -> DbUrl:
        parts = urlsplit(self.without_password)
        return DbUrl(urlunsplit(parts._replace(path=f"/{name}")), self.password, name)

    def full(self) -> str:
        """For our own psycopg connection only (never argv, never printed)."""
        if self.password is None:
            return self.without_password
        parts = urlsplit(self.without_password)
        user, _, host = parts.netloc.rpartition("@")
        return urlunsplit(parts._replace(netloc=f"{user}:{self.password}@{host}"))

    def for_tools(self, tools: Tools) -> str:
        if tools.host is None:
            return self.without_password
        parts = urlsplit(self.without_password)
        user, at, _ = parts.netloc.rpartition("@")
        return urlunsplit(parts._replace(netloc=f"{user}{at}{tools.host}"))


def parse(url: str) -> DbUrl:
    try:
        parts = urlsplit(url)
    except ValueError:  # its text can quote the user, password and host
        raise BackupError(
            "the database URL (DDRA_DATABASE_URL, or the one on the command line) cannot be read:"
            " percent-encode special characters in the password"
        ) from None
    password = parts.password
    netloc = parts.netloc
    if password is not None:
        creds, _, host = netloc.rpartition("@")
        netloc = f"{creds.split(':', 1)[0]}@{host}"
    return DbUrl(urlunsplit(parts._replace(netloc=netloc)), password, parts.path.lstrip("/"))


def mask(text: str, db: DbUrl) -> str:
    if not db.password:
        return text
    return text.replace(db.password, "***").replace(unquote(db.password), "***")


ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")


def _env(db: DbUrl) -> dict[str, str]:
    """Only what the tools need: not the service's other secrets (DDRA_*, ANTHROPIC_API_KEY)."""
    env = {k: v for k, v in os.environ.items() if k in ENV_KEEP}
    if db.password is not None:
        env["PGPASSWORD"] = unquote(db.password)  # the URL form is percent-encoded
    return env


def backup(
    url: str, dest: Path, *, now: datetime | None = None, keep: int = KEEP, tools: Tools = LOCAL, run: Run = run_tool
) -> Path:
    """One dump, named by its UTC time; then delete all but the newest `keep`. Returns the new file."""
    db = parse(url)
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    target = dest / f"{PREFIX}{stamp}{SUFFIX}"
    partial = target.with_suffix(".partial")
    argv = [*tools.prefix, "pg_dump", "-Fc", "--dbname", db.for_tools(tools)]
    partial.unlink(missing_ok=True)  # an older one could carry wider permissions
    try:
        # 0600 from the first byte: the dump holds every secret-adjacent row (installation ids, run logs).
        with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            rc, err = run(argv, env=_env(db), stdin=None, stdout=out)
        if rc != 0 or partial.stat().st_size == 0:
            raise BackupError(f"pg_dump failed (exit {rc}): {mask(err, db).strip()[-400:]}")
        partial.rename(target)
    except BaseException:  # a missing pg_dump (FileNotFoundError) or Ctrl-C included: no half dump stays behind
        partial.unlink(missing_ok=True)
        raise
    prune(dest, keep)
    return target


def prune(dest: Path, keep: int = KEEP) -> list[Path]:
    """Delete all but the newest `keep` dumps (names sort by time). Returns what was deleted."""
    dumps = sorted(dest.glob(f"{PREFIX}*{SUFFIX}"))
    old = dumps[: max(len(dumps) - keep, 0)]
    for path in old:
        path.unlink()
    return old


def _user_tables(conn: psycopg.Connection[tuple[object, ...]]) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT table_schema, table_name FROM information_schema.tables WHERE table_type = 'BASE TABLE'"
        " AND table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2"
    ).fetchall()
    return [(str(s), str(t)) for s, t in rows]


def restore(dump: Path, to_url: str, *, tools: Tools = LOCAL, run: Run = run_tool) -> None:
    """Restore `dump` into the database `to_url` names, creating it if needed. Refuses a database with tables."""
    if envelope.is_sealed(dump):  # never hand an unchecked off-host copy to pg_restore
        raise BackupError(f"{dump.name} is an encrypted off-host copy: check and decrypt it with `ddra-offhost open`")
    target = parse(to_url)
    if not target.dbname:
        raise BackupError("the target URL names no database")
    with psycopg.connect(target.with_db("postgres").full(), autocommit=True) as admin:
        exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target.dbname,)).fetchone()
        if exists is None:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target.dbname)))
    with psycopg.connect(target.full()) as conn:
        if tables := _user_tables(conn):
            raise BackupError(
                f"database {target.dbname} already has {len(tables)} tables: restore into a new, empty database"
            )
    argv = [*tools.prefix, "pg_restore", "--no-owner", "--exit-on-error", "--dbname", target.for_tools(tools)]
    with dump.open("rb") as src:
        rc, err = run(argv, env=_env(target), stdin=src, stdout=None)
    if rc != 0:
        raise BackupError(f"pg_restore failed (exit {rc}): {mask(err, target).strip()[-400:]}")


def row_counts(url: str) -> dict[str, int]:
    """Exact row count of every user table, as schema.table."""
    with psycopg.connect(parse(url).full()) as conn:
        counts: dict[str, int] = {}
        for schema, table in _user_tables(conn):
            query = sql.SQL("SELECT count(*) FROM {}.{}").format(sql.Identifier(schema), sql.Identifier(table))
            row = conn.execute(query).fetchone()
            counts[f"{schema}.{table}"] = int(str(row[0])) if row else 0
        return counts

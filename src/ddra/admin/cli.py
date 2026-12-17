"""`ddra-admin`: database upkeep, on any host.

  ddra-admin [--database-url URL] migrate
      Apply pending schema migrations and print the applied versions. Stop the service before, start it after.
  ddra-admin [--database-url URL] prune [--days N] [--apply] [--export-audit FILE]
      Delete old processed inbox rows, and the rows of runs that ended more than N days ago (default 90, at least
      7). DBOS workflows (with the model turns), audit rows and evidence are the audit trail: they are kept unless
      --export-audit FILE is given, and then they are appended to FILE (JSON lines, mode 0600) and fsynced before
      they are deleted. Prints the counts; deletes only with --apply. Never migrates: it refuses a database with
      migrations pending or newer than this code.

--database-url goes before the subcommand. Leave it out where you can: a URL with a password shows in `ps` and in
the shell history. The default is DDRA_DATABASE_URL, read from the same places as ddra-serve's settings.
docs/OPERATIONS.md has the details.
"""

import argparse
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

import psycopg
import sqlalchemy.exc
from dbos._error import DBOSException  # not exported by dbos itself (as in app/engine.py)

from ddra.admin import prune_run
from ddra.admin.audit_export import AuditExport, ExportFileError, ExportWriteError
from ddra.core.config import Settings
from ddra.storage.db import connect
from ddra.storage.migrate import MigrationError, applied, check, migrate
from ddra.storage.prune import DEFAULT_RETENTION_DAYS, MIN_RETENTION_DAYS
from ddra.storage.schema_adopt import AdoptionError


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ddra-admin", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument(
        "--database-url",
        default=None,
        help="before the subcommand; default: DDRA_DATABASE_URL (prefer it: no password in ps)",
    )
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply pending schema migrations")
    pr = sub.add_parser("prune", help="delete old rows of ended runs (a dry run unless --apply)")
    pr.add_argument(
        "--days", type=float, default=DEFAULT_RETENTION_DAYS, help=f"retention, at least {MIN_RETENTION_DAYS:g}"
    )
    pr.add_argument("--apply", action="store_true", help="delete; without it nothing changes")
    pr.add_argument(
        "--export-audit",
        type=Path,
        default=None,
        metavar="FILE",
        help="append old DBOS workflows, audit and evidence rows to FILE, then delete them (kept without this)",
    )
    return p


def main(
    argv: list[str] | None = None,
    *,
    settings: Callable[[], Settings] = Settings,
    out: TextIO | None = None,
    dbos_client: prune_run.ClientFactory = prune_run.dbos_client,
) -> int:
    args = _parser().parse_args(argv)
    write = (out or sys.stdout).write
    if args.command == "prune" and not (math.isfinite(args.days) and args.days >= MIN_RETENTION_DAYS):
        write(f"ddra-admin: --days must be a number of days, at least {MIN_RETENTION_DAYS:g}\n")
        return 2
    url = args.database_url or settings().database_url
    try:
        with connect(url) as conn:
            if args.command == "migrate":
                migrate(conn)
                for version, (name, sha) in sorted(applied(conn).items()):
                    write(f"{version:04d}_{name}  sha256 {sha}\n")
                return 0
            pending = check(conn)
            if pending:
                write(
                    f"ddra-admin: the database has migrations pending ({', '.join(f'{v:04d}' for v in pending)})."
                    " Run `ddra-admin migrate` (or start the service) before pruning.\n"
                )
                return 1
            export = AuditExport(args.export_audit) if args.apply and args.export_audit is not None else None
            # A dry run never deletes, so a planned export only changes what the counts say.
            planned = export if export is not None else (_planned if args.export_audit is not None else None)
            try:
                lines = prune_run.run(
                    conn, url, days=args.days, apply=args.apply, export=planned, dbos_client=dbos_client
                )
            finally:
                if export is not None:
                    export.close()
            for line in lines:
                write(line + "\n")
            if export is not None:
                write(f"exported to {export.path}\n")
    except (MigrationError, AdoptionError) as exc:
        write(f"ddra-admin: {exc}\n")
        return 1
    except ExportWriteError as exc:
        write(f"ddra-admin: audit export failed: {exc}\n")
        write(
            "ddra-admin: nothing written by the failed write was deleted. Rows written before it are in the export"
            " file and deleted, except the audit and evidence rows of the same batch (their delete rolled back) and"
            " the DBOS workflows of a run held back: those are still in the database. Run prune again to finish;"
            " it writes those again.\n"
        )
        return 1
    except (DBOSException, sqlalchemy.exc.SQLAlchemyError) as exc:
        write(f"ddra-admin: DBOS error: {type(exc).__name__}: {_top_line(exc)}\n")
        write(
            "ddra-admin: nothing of the run it was on was deleted, nor our rows of its batch. With --export-audit,"
            " runs before it are in the export file and their DBOS workflows may be deleted. Run prune again to"
            " finish.\n"
        )
        return 1
    except ExportFileError as exc:
        write(f"ddra-admin: audit export refused, nothing deleted: {exc}\n")
        return 1
    except psycopg.Error as exc:
        write(f"ddra-admin: database error: {type(exc).__name__}: {_one_line(exc)}\n")
        return 1
    return 0


def _planned(table: str, rows: list[str]) -> None:
    raise AssertionError("a dry run never deletes")


def _top_line(exc: Exception) -> str:
    """The top line only: SQLAlchemy adds the statement and its parameters on the lines after it."""
    lines = str(exc).splitlines()
    return (lines[0] if lines else "")[:300]


def _one_line(exc: psycopg.Error) -> str:
    """The server's own message on one line. The URL is never printed."""
    primary = exc.diag.message_primary if exc.diag is not None else None
    lines = str(exc).splitlines()
    text = primary or (lines[0] if lines else type(exc).__name__)
    return text[:300]

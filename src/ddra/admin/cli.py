"""`ddra-admin`: database upkeep, on any host.

  migrate                       apply pending schema migrations and print the applied versions
  prune [--days N] [--apply]    delete DBOS workflows, audit rows and evidence of runs that ended more than N days
                                ago (default 90, at least 7), plus old processed inbox rows. Prints the counts;
                                deletes only with --apply.

Settings (the database URL) come from the same places as ddra-serve's. docs/OPERATIONS.md has the details.
"""

import argparse
import sys
from collections.abc import Callable
from typing import TextIO

from ddra.admin import prune_run
from ddra.core.config import Settings
from ddra.storage.db import connect
from ddra.storage.migrate import MigrationError, applied, migrate
from ddra.storage.prune import DEFAULT_RETENTION_DAYS, MIN_RETENTION_DAYS
from ddra.storage.schema_adopt import AdoptionError


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ddra-admin", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--database-url", default=None, help="default: DDRA_DATABASE_URL")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply pending schema migrations")
    pr = sub.add_parser("prune", help="delete old rows of ended runs (a dry run unless --apply)")
    pr.add_argument(
        "--days", type=float, default=DEFAULT_RETENTION_DAYS, help=f"retention, at least {MIN_RETENTION_DAYS:g}"
    )
    pr.add_argument("--apply", action="store_true", help="delete; without it nothing changes")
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
    url = args.database_url or settings().database_url
    if args.command == "prune" and args.days < MIN_RETENTION_DAYS:
        write(f"ddra-admin: --days must be at least {MIN_RETENTION_DAYS:g}\n")
        return 2
    with connect(url) as conn:
        try:
            migrate(conn)
        except (MigrationError, AdoptionError) as exc:
            write(f"ddra-admin: {exc}\n")
            return 1
        if args.command == "migrate":
            for version, (name, sha) in sorted(applied(conn).items()):
                write(f"{version:04d}_{name}  sha256 {sha}\n")
            return 0
        for line in prune_run.run(conn, url, days=args.days, apply=args.apply, dbos_client=dbos_client):
            write(line + "\n")
    return 0

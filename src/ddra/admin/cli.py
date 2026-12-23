"""`ddra-admin`: database upkeep and a per-repo check, on any host.

  ddra-admin [--database-url URL] migrate
      Apply pending schema migrations and print the applied versions. Stop the service before, start it after.
  ddra-admin [--database-url URL] prune [--days N] [--apply] [--export-audit FILE]
      Delete old processed inbox rows, and the rows of runs that ended more than N days ago (default 90, at least
      7). DBOS workflows (with the model turns), audit rows and evidence are the audit trail: they are kept unless
      --export-audit FILE is given, and then they are appended to FILE (JSON lines, mode 0600) and fsynced before
      they are deleted. With --apply the trace files of those runs go too. Prints the counts; deletes only with
      --apply. Never migrates: it refuses a database with migrations pending or newer than this code.
  ddra-admin [--database-url URL] purge-repo OWNER/NAME [--apply] [--export-audit FILE]
      Delete the stored data of one repository's ended runs, whatever their age over 24 hours: DBOS workflows (the
      model turns and patches), audit rows, evidence, processed deliveries and trace files. Prints the counts;
      deletes only with --apply, and without an export no copy is made. A run that has not ended, ended in the last
      24 hours or has a workflow still active is kept whole. The rows that stop a second run or push, and the
      spend, are kept. Dumps and off-host copies are not reached.
  ddra-admin [--database-url URL] runs retry [--since 24h] [--repo OWNER/NAME] [--run RUN_ID] [--yes]
                                             [--include-crashed]
      Give the PRs of runs that an outage ended (FAILED github_unavailable, docker_unavailable, ...) or a daily cap
      stopped (NEEDS_HUMAN daily_cap) a new run, under the service's own settings: a repo off the list, a closed or
      merged PR, or a cap without room for a first call gets none. Lists them unless --yes. The new runs wait;
      ddra-serve starts them in its turn. Never retries internal_error:* (a bug); a crash loop only with
      --include-crashed. Needs the service's settings and App key.
  ddra-admin attest keygen FILE
  ddra-admin [--database-url URL] attest sign RUN_ID | --repo OWNER/NAME
  ddra-admin [--database-url URL] attest export RUN_ID | --repo OWNER/NAME [--out FILE]
  ddra-admin attest verify FILE --key PUB [--key PUB2] [--repo-dir CHECKOUT] [--commit SHA]
      Signed approval records: who approved which patch, and which commit carries it (docs/ATTESTATION.md). ddra-serve
      signs them itself with DDRA_ATTEST_KEY_PATH set; `sign` is for an older push or after a change of the key.
      `verify` needs the public key only, no database, settings or network. Exit 0 good, 1 not good, 2 a wrong call.
  ddra-admin doctor owner/repo [--check-key] [--json]
      Why a repo gets no run. Read-only: GitHub reads with the App's token scoped to the repo, a read-only
      database session, no call to Anthropic unless --check-key is given. One line per check, OK/WARN/FAIL, why,
      and what to do: the App installed on the repo, its permissions and events, the allowlist (and its letter case
      against GitHub's), the lockfile kind on the default branch, push policy and approvers in effect, whether the
      model has a price, caps and today's spend, waiting runs, open bump PRs. Exit 0 if the repo would get runs, 1
      if not. Run it as the service's user, with its settings.
      --check-key adds one request to Anthropic: a free token count that says whether the API key and DDRA_MODEL
      are accepted. Nothing of the repo is sent and no model answers. Use it when you set the service up.
      Host checks (settings, database, sandbox engine, TLS) are not doctor's: the start-up refusals, GET /healthz
      and ddra-alert cover them.

--database-url goes before the subcommand. Leave it out where you can: a URL with a password shows in `ps` and in
the shell history. The default is DDRA_DATABASE_URL, read from the same places as ddra-serve's settings.
docs/OPERATIONS.md has the details.
"""

import argparse
import math
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

import psycopg
import sqlalchemy.exc
from dbos._error import DBOSException  # not exported by dbos itself (as in app/engine.py)

from ddra.admin import attest_cli, prune_errors, prune_run, purge_errors, purge_run, run_delete, runs_cli, trace_files
from ddra.admin.audit_export import AuditExport, ExportFileError, ExportWriteError
from ddra.admin.doctor.run import main as doctor
from ddra.console.errors import explain, plain_errors
from ddra.core import keychain, secret_files, version
from ddra.core.config import Settings
from ddra.storage.db import connect
from ddra.storage.migrate import MigrationError, applied, check, migrate
from ddra.storage.prune import DEFAULT_RETENTION_DAYS, MIN_RETENTION_DAYS
from ddra.storage.schema_adopt import AdoptionError

Write = Callable[[str], object]
_REPO = re.compile(r"[^/\s]+/[^/\s]+")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ddra-admin", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    version.add_flag(p)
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
    pu = sub.add_parser("purge-repo", help="delete the stored data of one repo's ended runs (a dry run unless --apply)")
    pu.add_argument("repo", metavar="OWNER/NAME", help="the repository, in any letter case")
    pu.add_argument("--apply", action="store_true", help="delete; without it nothing changes")
    pu.add_argument(
        "--export-audit",
        type=Path,
        default=None,
        metavar="FILE",
        help="append the DBOS workflows, audit and evidence rows to FILE before they go (without this: no copy)",
    )
    runs_cli.add_parser(sub)
    attest_cli.add_parser(sub)
    dr = sub.add_parser(
        "doctor",
        help="why a repo gets no run (read-only)",
        description="Why a repo gets no run. Read-only: no GitHub write, no database write, and no call to Anthropic"
        " unless --check-key is given. Exit 0 if the repo would get runs, 1 if not. Host checks (settings, database,"
        " sandbox engine, TLS) are not doctor's: the start-up refusals, GET /healthz and ddra-alert cover them.",
    )
    dr.add_argument("repo", help="owner/name")
    dr.add_argument(
        "--check-key",
        action="store_true",
        help="also ask Anthropic whether it accepts the API key and DDRA_MODEL: one free token count, no model call",
    )
    dr.add_argument("--json", action="store_true", help="print JSON instead of lines")
    return p


@plain_errors("ddra-admin")
def main(
    argv: list[str] | None = None,
    *,
    settings: Callable[[], Settings] = Settings,
    out: TextIO | None = None,
    dbos_client: run_delete.ClientFactory = run_delete.dbos_client,
) -> int:
    args = _parser().parse_args(argv)
    write = (out or sys.stdout).write
    if args.command == "attest" and args.attest_command in attest_cli.OFFLINE:
        return attest_cli.offline(args, write)
    secret_files.load()  # DDRA_DATABASE_URL_FILE (the compose stack)
    if args.command in ("runs", "attest"):
        try:
            if args.command == "attest":
                return attest_cli.command(args, settings, write)
            return runs_cli.command(args, settings, write, args.database_url)
        except psycopg.Error as exc:
            say = sys.stderr.write if args.command == "attest" else write  # `attest export` is redirected to a file
            say(f"ddra-admin: database error: {type(exc).__name__}: {explain(exc) or _one_line(exc)}\n")
            return 1
        except (MigrationError, AdoptionError) as exc:  # a database this code cannot use, as for prune
            write(f"ddra-admin: {exc}\n")
            return 1
    if args.command == "doctor":
        cfg = settings()
        if args.database_url:
            cfg = cfg.model_copy(update={"database_url": args.database_url})
        return doctor(
            args.repo,
            as_json_output=args.json,
            settings=keychain.apply(cfg),
            out=out or sys.stdout,
            ask_anthropic=args.check_key,
        )
    if args.command == "prune" and not (math.isfinite(args.days) and args.days >= MIN_RETENTION_DAYS):
        write(f"ddra-admin: --days must be a number of days, at least {MIN_RETENTION_DAYS:g}\n")
        return 2
    if args.command == "purge-repo" and not _REPO.fullmatch(args.repo):
        write(f"ddra-admin: expected OWNER/NAME, not {args.repo!r}\n")
        return 2
    if args.command == "migrate":
        return _migrate(args.database_url or settings().database_url, write)
    return _delete(args, settings(), write, dbos_client)


def _migrate(url: str, write: Write) -> int:
    try:
        with connect(url) as conn:
            migrate(conn)
            for number, (name, sha) in sorted(applied(conn).items()):
                write(f"{number:04d}_{name}  sha256 {sha}\n")
    except (MigrationError, AdoptionError) as exc:
        write(f"ddra-admin: {exc}\n")
        return 1
    except psycopg.Error as exc:
        write(f"ddra-admin: database error: {type(exc).__name__}: {explain(exc) or _one_line(exc)}\n")
        return 1
    return 0


def _delete(args: argparse.Namespace, cfg: Settings, write: Write, dbos_client: run_delete.ClientFactory) -> int:
    """prune and purge-repo. The settings say where the trace files are, also with --database-url."""
    url, apply, purge = args.database_url or cfg.database_url, args.apply, args.command == "purge-repo"
    deletes = apply and args.export_audit is not None
    try:
        with connect(url) as conn:
            pending = check(conn)
            if pending:
                write(
                    f"ddra-admin: the database has migrations pending ({', '.join(f'{v:04d}' for v in pending)})."
                    f" Run `ddra-admin migrate` (or start the service) before {'a purge' if purge else 'pruning'}.\n"
                )
                return 1
            export = AuditExport(args.export_audit) if deletes else None
            # A dry run never deletes, so a planned export only changes what the counts say.
            planned = export if export is not None else (_planned if args.export_audit is not None else None)
            try:
                with trace_files.opened(trace_files.folders(cfg)) as traces:
                    if purge:
                        lines = purge_run.run(
                            conn, url, args.repo, apply=apply, traces=traces, export=planned, dbos_client=dbos_client
                        )
                    else:
                        lines = prune_run.run(
                            conn,
                            url,
                            days=args.days,
                            apply=apply,
                            traces=traces,
                            export=planned,
                            dbos_client=dbos_client,
                        )
            finally:
                if export is not None:
                    export.close()
            for line in lines:
                write(line + "\n")
            if export is not None:
                write(f"exported to {export.path}\n")
            return 1 if traces.failed else 0
    except (MigrationError, AdoptionError, purge_run.UnknownRepoError) as exc:
        write(f"ddra-admin: {exc}\n")
    except ExportWriteError as exc:
        write(f"ddra-admin: audit export failed: {exc}\n")
        write(f"ddra-admin: {(purge_errors if purge else prune_errors).after_write_failure()}\n")
    except (DBOSException, sqlalchemy.exc.SQLAlchemyError) as exc:
        write(f"ddra-admin: DBOS error: {type(exc).__name__}: {_top_line(exc)}\n")
        said = prune_errors.after_dbos_error(apply=apply, deletes=deletes)
        write(f"ddra-admin: {purge_errors.after_error(apply=apply) if purge else said}\n")
    except ExportFileError as exc:
        write(f"ddra-admin: audit export refused, nothing deleted: {exc}\n")
    except psycopg.Error as exc:
        write(f"ddra-admin: database error: {type(exc).__name__}: {explain(exc) or _one_line(exc)}\n")
        said = prune_errors.after_database_error(apply=apply, deletes=deletes)
        write(f"ddra-admin: {purge_errors.after_error(apply=apply) if purge else said}\n")
    return 1


def _planned(table: str, rows: list[str]) -> None:
    raise AssertionError("a dry run never deletes")


def _top_line(exc: Exception) -> str:
    """The top line only: SQLAlchemy adds the statement and its parameters on the lines after it."""
    lines = str(exc).splitlines()
    return (lines[0] if lines else "")[:300]


def _one_line(exc: psycopg.Error) -> str:
    """The server's own message on one line. Not for a failed connect, whose text can hold a part of the URL."""
    primary = exc.diag.message_primary if exc.diag is not None else None
    lines = str(exc).splitlines()
    text = primary or (lines[0] if lines else type(exc).__name__)
    return text[:300]

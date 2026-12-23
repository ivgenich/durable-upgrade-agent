"""The `ddra-admin runs retry` subcommand: its arguments, the service's settings, and the printed lines."""

import argparse
import re
import textwrap
from collections.abc import Callable
from typing import Any

from ddra.admin import runs_retry
from ddra.admin.retry_call_usd import first_call_usd
from ddra.admin.retry_reasons import CRASHED, RETRYABLE
from ddra.core import keychain, repo_settings_file
from ddra.core.config import Settings
from ddra.core.repo_settings_file import RepoSettingsError
from ddra.live.github_app import app_from
from ddra.storage.db import connect
from ddra.storage.migrate import check
from ddra.storage.spend_scope import DAILY_CAP

DEFAULT_SINCE = "24h"
EPILOG = textwrap.fill(
    "Retried: FAILED runs that ended "
    + ", ".join(sorted(RETRYABLE))
    + f", and runs a daily cap stopped (NEEDS_HUMAN {DAILY_CAP}). With --include-crashed also {CRASHED}. Never retried:"
    " internal_error:* (a bug), workflow_cancelled, and every other NEEDS_HUMAN ending. The daily caps"
    " are an early filter: the new run's workflow still checks every call.",
    width=100,
)
CRASHED_WARNING = (
    f"WARNING: --include-crashed: runs that ended {CRASHED} are retried too. Their process crashed again and again;"
    " if a bug did it, the new run crashes the same way and pays for its calls again."
)
_SINCE = re.compile(r"([0-9]+(?:\.[0-9]+)?)([mhd])")
_UNIT_S = {"m": 60.0, "h": 3600.0, "d": 86400.0}


def since_seconds(text: str) -> float:
    """'90m', '24h' or '7d' as seconds. Raises ValueError for anything else, or zero."""
    match = _SINCE.fullmatch(text.strip())
    if match is None or float(match.group(1)) <= 0:
        raise ValueError(f"--since must be a number with m, h or d (like 24h), not {text!r}")
    return float(match.group(1)) * _UNIT_S[match.group(2)]


def add_parser(sub: Any) -> None:
    runs = sub.add_parser("runs", help="act on runs; `runs retry` restarts runs an outage ended")
    verbs = runs.add_subparsers(dest="runs_command", required=True)
    r = verbs.add_parser(
        "retry",
        help="give the PRs of runs an outage ended a new run (lists them unless --yes)",
        description=runs_retry.__doc__,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    r.add_argument("--since", default=DEFAULT_SINCE, help="runs that ended within this long: 90m, 24h, 7d (24h)")
    r.add_argument("--repo", default=None, metavar="OWNER/NAME", help="only this repo's runs")
    r.add_argument(
        "--run", action="append", default=None, metavar="RUN_ID", dest="run_ids", help="only this run (repeatable)"
    )
    r.add_argument("--yes", action="store_true", help="make the new runs; without it nothing changes")
    r.add_argument(
        "--include-crashed",
        action="store_true",
        help=f"also retry runs that ended {CRASHED} (a crash loop: may be a bug that crashes again)",
    )


def command(
    args: argparse.Namespace,
    settings: Callable[[], Settings],
    write: Callable[[str], object],
    database_url: str | None,
    app: Callable[[Settings], tuple[Any, runs_retry.AccountOf, str]] = app_from,
) -> int:
    try:
        since_s = since_seconds(args.since)
    except ValueError as exc:
        write(f"ddra-admin: {exc}\n")
        return 2
    cfg = keychain.apply(settings())  # the App key may be in the macOS Keychain, as for the service
    if refused := _settings_refusal(cfg):
        write(f"ddra-admin: {refused}\n")
        return 1
    try:
        policy = repo_settings_file.from_settings(cfg)
    except RepoSettingsError as exc:
        write(f"ddra-admin: {exc}\n")
        return 1
    clients, account_of, _bot = app(cfg)
    assert cfg.budget_usd_per_day is not None  # _settings_refusal
    service = runs_retry.Service(
        policy=policy,
        daily_usd=cfg.budget_usd_per_day,
        read_pull=lambda repo, pr: clients(repo).get(f"/repos/{repo}/pulls/{pr}"),
        account_of=account_of,
        call_usd=first_call_usd(cfg.model, fallback=cfg.model_fallback),
    )
    with connect(database_url or cfg.database_url) as conn:
        if pending := check(conn):
            write(
                f"ddra-admin: the database has migrations pending ({', '.join(f'{v:04d}' for v in pending)})."
                " Run `ddra-admin migrate` (or start the service) first.\n"
            )
            return 1
        if args.include_crashed:
            write(CRASHED_WARNING + "\n")
        # Each line is printed as it is made: every new run is committed at once, so an error part-way must not
        # hide the runs already made.
        lines = runs_retry.run(
            conn,
            service,
            since_s=since_s,
            repo=args.repo,
            run_ids=args.run_ids,
            apply=args.yes,
            include_crashed=args.include_crashed,
            emit=lambda line: write(line.text(args.yes) + "\n"),
        )
    write(_summary(lines, args.yes) + "\n")
    return 0


def _settings_refusal(cfg: Settings) -> str | None:
    """The service's own start refusals that matter here: no repo list, no daily cap."""
    if not cfg.repo_list and cfg.repo_settings is None:
        return "no repositories are listed: set DDRA_REPOS or DDRA_REPO_SETTINGS as for ddra-serve"
    if cfg.budget_usd_per_day is None:
        return "DDRA_BUDGET_USD_PER_DAY is not set: ddra-serve does not start without it, and runs retry follows it"
    return None


def _summary(lines: list[runs_retry.Line], apply: bool) -> str:
    go = sum(1 for line in lines if line.skip is None)
    skipped = len(lines) - go
    if apply:
        return f"new runs made: {go}, skipped: {skipped}. They wait; ddra-serve starts them in its turn."
    return f"dry run: {go} to retry, {skipped} skipped. Nothing changed; add --yes to make the new runs."

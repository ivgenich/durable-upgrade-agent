"""`ddra-bench cases mine`: screen public Dependabot and Renovate PRs into <work dir>/mined/candidates.jsonl.

Read-only GitHub through `gh api` (GET and GraphQL queries), cached under <work dir>/mined/http/. No repository
code runs. Validate the picks afterwards: `ddra-bench cases validate --suite real --cases mined__<owner>__<repo>__<pr>`.
"""

import argparse
from pathlib import Path

from ddra.bench.real.mined import record
from ddra.bench.real.mined.gh import Gh
from ddra.bench.real.mined.mine import mine
from ddra.bench.real.mined.queries import MERGED_SINCE, PACKAGES


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--out", type=Path, help="candidates file (default: <work dir>/mined/candidates.jsonl)")
    p.add_argument("--packages", nargs="*", help="only these packages (default: the built-in list; * = any package)")
    p.add_argument("--max-pages", type=int, default=3, help="commit-search pages (100 hits) per (bot, package) query")
    p.add_argument("--max-picks", type=int, help="stop once this many PRs are picked in total")
    p.add_argument(
        "--source",
        default="commits",
        choices=["commits", "prs"],
        help="commits: squash commits a human co-authored (few, rich hits); prs: every merged bot PR (GraphQL)",
    )
    p.add_argument(
        "--since",
        default=MERGED_SINCE,
        help="YYYY-MM-DD (on or after) or YYYY-MM-DD..YYYY-MM-DD: only PRs merged (commits authored) then",
    )
    p.add_argument("--offline", action="store_true", help="use only cached GitHub responses")


def main(args: argparse.Namespace) -> int:
    out: Path = args.out or record.default_path()
    gh = Gh(offline=args.offline)
    stats = mine(gh, out, packages=tuple(args.packages or PACKAGES), max_pages=args.max_pages,
                 max_picks=args.max_picks, source=args.source, since=args.since)  # fmt: skip
    print(f"seen {stats.seen} new PRs, {stats.screened} reached the repo screen, {stats.picked} picked in total; "
          f"{gh.calls} GitHub requests; -> {out}")  # fmt: skip
    for reason, n in stats.reasons.most_common(15):
        print(f"  {n:5} {reason}")
    return 0

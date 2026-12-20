"""`ddra-bench shadow discover|repair|grade|report`: shadow mode's nightly steps (docs/SHADOW.md).

discover  read-only GitHub search -> new "case" lines in the ledger, and one line in passes.jsonl about the pass
repair    paid: does nothing unless DDRA_SHADOW_PAID=1 and ANTHROPIC_API_KEY are both set (ddra.shadow.caps);
          refuses uncommitted code unless --allow-dirty (ddra.bench.provenance)
grade     $0: repaired cases whose PR got a human fix, graded on its changed tests in the sandbox (ddra.shadow.grade)
report    $0: results/shadow/summary.json and summary.md from the ledger (ddra.shadow.report)
"""

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from ddra.bench import provenance
from ddra.bench.real.mined.gh import Gh
from ddra.bench.run_cli import add_allow_dirty
from ddra.core.paths import work_dir
from ddra.shadow import caps, discover, ledger, repair

PASSES = Path("results/shadow/passes.jsonl")
DEFAULT_MODEL = "claude-sonnet-5-5"


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("shadow", help="shadow mode on new public Dependabot PRs (docs/SHADOW.md)")
    s = p.add_subparsers(dest="shadow_command", required=True)
    d = s.add_parser("discover", help="register new failing Dependabot PRs (read-only GitHub)")
    d.add_argument("--ledger", type=Path, default=ledger.LEDGER)
    d.add_argument("--passes", type=Path, default=PASSES)
    d.add_argument("--hours", type=int, default=24, help="look back this many hours from now")
    d.add_argument("--slice-hours", type=int, default=6, help="search window size (search stops at 1,000 hits)")
    d.add_argument("--max-screen", type=int, default=60, help="per-PR REST screens per pass, in hash order")
    d.add_argument("--dry-run", action="store_true", help="print what would be registered; write nothing")
    r = s.add_parser("repair", help="repair registered cases in the sandbox (paid; off unless switched on)")
    r.add_argument("--ledger", type=Path, default=ledger.LEDGER)
    r.add_argument("--patches", type=Path, default=ledger.PATCHES)
    r.add_argument("--agent", default=DEFAULT_MODEL, help="a claude-* model")
    r.add_argument("--effort", default="medium")
    r.add_argument("--max-age-hours", type=float, default=repair.MAX_AGE_HOURS)
    add_allow_dirty(r)
    for name, text in (("grade", "grade repaired cases against the human fix ($0, Docker)"),
                       ("report", "write the shadow summary from the ledger ($0)")):  # fmt: skip
        s.add_parser(name, help=text, add_help=False)  # its own arguments: passed through by passthrough()


def _discover(args: argparse.Namespace) -> int:
    registered = ledger.cases(ledger.read(args.ledger))
    known = {f"{c.repo}#{c.pr}" for c in registered}
    known_repos = {c.repo for c in registered}  # one case per repository, across passes
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    gh = Gh(work_dir("shadow", "http", stamp))  # a fresh cache per pass: open PRs change
    found, stats = discover.discover(gh, hours=args.hours, slice_hours=args.slice_hours,
                                     max_screen=args.max_screen, known=known,
                                     known_repos=known_repos)  # fmt: skip
    summary = stats.as_dict(args.max_screen, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    print(f"seen {stats.seen}, screened {stats.screened}, registered {stats.registered}; {gh.calls} GitHub requests")
    for reason, n in stats.reasons.most_common(12):
        print(f"  {n:5} {reason}")
    if args.dry_run:
        return 0
    ledger.append(args.ledger, found)
    args.ledger.touch()  # an empty night still publishes a ledger file
    args.passes.parent.mkdir(parents=True, exist_ok=True)
    with args.passes.open("a", encoding="utf-8") as f:
        f.write(json.dumps(summary, sort_keys=True) + "\n")
    return 0


def _repair(args: argparse.Namespace) -> int:
    if not caps.paid_enabled(os.environ):
        print(f"paid repair is off ({caps.PAID_SWITCH}=1 and {caps.KEY_ENV} are both needed): nothing done")
        return 0
    if not args.agent.startswith("claude-"):
        raise SystemExit(f"unknown agent {args.agent}")
    provenance.require_clean("ddra-bench shadow repair", allow_dirty=args.allow_dirty)
    limits = caps.from_env(os.environ)
    from ddra.shadow import runtime

    print(f"sandbox runtime: {runtime.configure(os.environ)}")
    import functools

    from ddra.agent.anthropic_provider import AnthropicProvider, make_client
    from ddra.bench import agents
    from ddra.pricing import load_prices
    from ddra.shadow import reserve
    from ddra.shadow.spend import MeteredProvider, SpendMeter

    prices = load_prices()
    if args.agent not in prices.models:
        raise SystemExit(f"{args.agent} has no price in {prices.version}: its calls could not be reserved or booked")
    # No SDK retries: a retry is a call the meter and the reservation never see. A timed-out call comes back as a
    # turn charged at its reservation (AnthropicProvider.complete); any other API error ends the case with a row.
    client = make_client(api_key=os.environ.get(caps.KEY_ENV), sdk_retries=0)
    inner = AnthropicProvider(client, model=args.agent, effort=args.effort)
    meter = SpendMeter()  # the same price as the agent's budget, kept outside the attempt so a failure can book it
    provider = MeteredProvider(inner, meter, lambda turn: prices.turn_cost(turn, requested=args.agent))
    real = functools.partial(agents.real, client=None, provider=provider, model=args.agent, effort=args.effort,
                             prices=prices, max_usd=limits.case_usd,
                             reserve=reserve.derived(inner, prices))  # fmt: skip
    attempt = repair.sandbox_attempt(lambda c, t, chk, fail: real(c, t, chk, fail), provider="anthropic",
                                     model=args.agent, effort=args.effort, pricing_version=prices.version)  # fmt: skip
    print(f"paid repair on: night cap ${limits.night_usd:.2f}, case cap ${limits.case_usd:.2f}")
    repair.repair_all(args.ledger, attempt, patches=args.patches, model=args.agent, caps=limits,
                      max_age_hours=args.max_age_hours, meter=meter)  # fmt: skip
    return 0


def passthrough(argv: list[str]) -> int | None:
    """`shadow grade ...` and `shadow report ...` keep their own argument parsers: run them, else None."""
    if argv[:1] != ["shadow"] or argv[1:2] not in (["grade"], ["report"]):
        return None
    from ddra.shadow import grade, report, runtime

    if argv[1] == "grade":
        runtime.configure(os.environ)  # repository tests run in the sandbox: gVisor when the workflow asks for it
        return grade.main(argv[2:])
    return report.main(argv[2:])


def main(args: argparse.Namespace) -> int:
    if args.shadow_command == "discover":
        return _discover(args)
    return _repair(args)

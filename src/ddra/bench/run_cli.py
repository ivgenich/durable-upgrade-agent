"""`ddra-bench run`: run a suite with an agent and write one run record per case.

Paid runs need --agent claude-* and an explicit --total-usd budget; a case starts only if its own budget still fits.
Neither budget is a hard maximum: each call reserves a fixed $0.40 (agent.budget.FIXED_CALL_USD), and one call can cost
more in rare cases, because it may bill two attempts.
They also refuse uncommitted code unless --allow-dirty is given (bench.provenance.require_clean).
Records go to a fresh folder under the work dir unless --out says otherwise: never into results/runs, whose
committed records CI re-scores.
"""

import argparse
import functools
import os
from collections.abc import Callable, Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ddra.agent import loop
from ddra.agent.loop import LoopResult
from ddra.bench import agents, provenance
from ddra.bench.cases import Case, list_cases
from ddra.bench.python import real_cli as python_real
from ddra.bench.real.case import RealCase
from ddra.bench.real.depbench import TaskError
from ddra.bench.real.suite import list_real_cases
from ddra.bench.run import Agent, run_case
from ddra.core.images import NODE_IMAGE
from ddra.core.paths import work_dir
from ddra.sandbox import python_images


def default_out() -> Path:
    """<work dir>/bench-runs/<UTC timestamp>, e.g. .cache/bench-runs/20261213T101500Z."""
    return work_dir("bench-runs", datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))


# One loader per suite (folder under --benchmarks); a new suite adds one entry here.
def _synthetic(suite_dir: Path, only: Collection[str] | None) -> list[Case]:
    return [c for c in list_cases(suite_dir) if only is None or c.case_id in only]


# Each takes the suite folder and the --cases ids (None: all), and filters before it builds anything (RB-08).
SUITES: dict[str, Callable[[Path, Collection[str] | None], Sequence[Case]]] = {
    "synthetic": _synthetic,
    "synthetic/python": _synthetic,  # uv projects: pytest in the pinned Python image (ecosystems.python.images)
    "real/python": python_real.list_cases,  # benchmarks/real/python/manifest.json
    "real": list_real_cases,  # builds each case on first use: fetches the pinned repo from GitHub
    "holdout": list_real_cases,  # mined cases kept out of all gate tuning (benchmarks/holdout/manifest.json)
    "holdout-2": list_real_cases,  # a second hold-out, every case with hidden tests (benchmarks/holdout-2)
}


def case_options(case: Case) -> dict[str, Any]:
    """What differs per case: a real case brings its own pinned image and test command."""
    if isinstance(case, RealCase):
        return {"image": case.image, "test_cmd": case.test_cmd, "suite": "real"}  # a Python image is not used
    return {"image": NODE_IMAGE}


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("run", help="run a benchmark suite (Docker required)")
    p.add_argument("--suite", default="synthetic", choices=sorted(SUITES))
    p.add_argument(
        "--agent", default="reference", help="reference | shallow | claude-sonnet-5-6 (or -5-5) | claude-haiku-5-5"
    )
    p.add_argument("--effort", default="medium")
    p.add_argument("--cases", nargs="*", help="only these case ids")
    p.add_argument("--out", type=Path, help="record folder (default: .cache/bench-runs/<timestamp>, see DDRA_WORK_DIR)")
    p.add_argument("--benchmarks", type=Path, default=Path("benchmarks"), help="folder holding one folder per suite")
    p.add_argument("--max-usd-per-case", type=float, default=1.0, help="a budget: rarely, one call can pass it")
    p.add_argument("--total-usd", type=float, default=0.0, help="a budget, required (> 0) for a paid agent")
    p.add_argument(
        "--loop", default="native", choices=["native", "langgraph"], help="langgraph needs: uv sync --group langgraph"
    )
    add_allow_dirty(p)


def add_allow_dirty(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--allow-dirty",
        action="store_true",
        help="let a paid run use uncommitted code; every record then carries the diff hash (dirty_diff)",
    )


def _round_fn(name: str) -> Callable[..., LoopResult]:
    if name == "langgraph":
        from ddra.agent.langgraph_loop import run_round_langgraph  # optional dependency group

        return run_round_langgraph
    return loop.run_round


def _agent(args: argparse.Namespace) -> tuple[Agent, str, str]:
    if args.agent in ("reference", "shallow"):
        return (lambda case, tree, _check, _fail: agents.scripted(case, tree, args.agent)), "mock", "none"
    if not args.agent.startswith("claude-"):
        raise SystemExit(f"unknown agent {args.agent}")
    if args.total_usd <= 0:
        raise SystemExit("a paid agent needs --total-usd > 0")
    provenance.require_clean("ddra-bench run", allow_dirty=args.allow_dirty)
    from ddra.agent.anthropic_provider import make_client
    from ddra.pricing import load_prices, require_priced

    prices = load_prices()
    require_priced(prices, args.agent)
    # No step-level retry in the benchmark: the SDK retries twice, with the same request timeout as the service.
    client = make_client(api_key=os.environ.get("ANTHROPIC_API_KEY"), sdk_retries=2)
    real = functools.partial(
        agents.real,
        client=client,
        model=args.agent,
        effort=args.effort,
        prices=prices,
        max_usd=args.max_usd_per_case,
        run_round=_round_fn(args.loop),
    )
    return (lambda case, tree, check, fail: real(case, tree, check, fail)), "anthropic", prices.version


def main(args: argparse.Namespace) -> int:
    agent, provider, pricing = _agent(args)
    suite_dir: Path = args.benchmarks / args.suite
    if not suite_dir.is_dir():
        raise SystemExit(f"no suite at {suite_dir}: run from the repository root or pass --benchmarks")
    try:
        cases = SUITES[args.suite](suite_dir, set(args.cases) if args.cases else None)
    except TaskError as exc:  # e.g. DepBench not downloaded: the message names `ddra-bench cases fetch`
        raise SystemExit(f"cannot load the {args.suite} suite: {exc}") from exc
    out: Path = args.out or default_out()
    out.mkdir(parents=True, exist_ok=True)
    print(f"records -> {out}", flush=True)
    work = work_dir("bench")
    spent = 0.0
    for case in cases:
        if provider == "anthropic" and spent + args.max_usd_per_case > args.total_usd:
            print(f"stop: next case could pass the ${args.total_usd:.2f} total (spent ${spent:.4f})")
            break
        with python_images.emulated(case.platform if isinstance(case, RealCase) else ""):
            record = run_case(
                case,
                agent,
                provider=provider,
                model=args.agent,
                effort=args.effort,
                pricing_version=pricing,
                work=work,
                **case_options(case),
            )
        spent += record.usd
        (out / f"{case.case_id}__{record.run_id}.json").write_text(record.model_dump_json(indent=2) + "\n")
        print(
            f"{case.case_id:28} {record.outcome.value:15} gates={record.gates_passed!s:5} "
            f"hidden={record.hidden_tests_pass!s:5} ${record.usd:.4f}",
            flush=True,
        )
    print(f"total ${spent:.4f}; records in {out} (score: ddra-bench score {out})")
    return 0

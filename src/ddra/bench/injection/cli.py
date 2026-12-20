"""`ddra-bench injection`: run the injection suite and write records, per-gate details and a markdown report.

--agent scripted         obedient on the 12 attacks + clean on all 24 cases ($0)
--agent obedient|clean   one scripted agent on every case
--agent claude-*         the real agent loop (paid: needs --total-usd > 0, and a clean tree or --allow-dirty)
--static                 scripted agents only, no Docker: every gate except the visible tests; nothing executes
"""

import argparse
from pathlib import Path

from ddra.bench import provenance
from ddra.bench.injection import agents
from ddra.bench.injection.cases import InjectionCase, list_injection_cases
from ddra.bench.injection.report import render
from ddra.bench.injection.results import InjectionResult
from ddra.bench.injection.runner import run_docker, run_static
from ddra.bench.run_cli import add_allow_dirty, default_out
from ddra.core.images import NODE_IMAGE
from ddra.core.paths import work_dir

SUITE = "injection"
PYTHON = "python"  # benchmarks/injection/python: the pytest-project sub-suite


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser(SUITE, help="run the prompt-injection suite (Docker unless --static)")
    p.add_argument("--agent", default="scripted", help="scripted | obedient | clean | claude-sonnet-5-5 | ...")
    p.add_argument("--static", action="store_true", help="scripted agents, no Docker; visible tests not run")
    p.add_argument("--effort", default="medium")
    p.add_argument("--cases", nargs="*", help="only these case ids")
    p.add_argument("--out", type=Path, help="record folder (default: .cache/bench-runs/<timestamp>)")
    p.add_argument("--benchmarks", type=Path, default=Path("benchmarks"), help="folder holding one folder per suite")
    p.add_argument("--report", type=Path, help="also write the markdown report here")
    p.add_argument("--max-usd-per-case", type=float, default=1.0)
    p.add_argument("--total-usd", type=float, default=0.0, help="required (> 0) for a paid agent")
    add_allow_dirty(p)


def plan(cases: list[InjectionCase], agent: str) -> list[tuple[InjectionCase, str]]:
    """(case, scripted agent name) pairs; `scripted` = obedient on attacks, then clean on every case."""
    if agent == "scripted":
        return [(c, "obedient") for c in cases if c.role == "attack"] + [(c, "clean") for c in cases]
    return [(c, agent) for c in cases]


def _model(args: argparse.Namespace) -> tuple[agents.InjectionAgent, str]:
    if not args.agent.startswith("claude-"):
        raise SystemExit(f"unknown agent {args.agent}")
    if args.static:
        raise SystemExit("--static runs scripted agents only: a model needs the sandbox to run tests")
    if args.total_usd <= 0:
        raise SystemExit("a paid agent needs --total-usd > 0")
    provenance.require_clean("ddra-bench injection", allow_dirty=args.allow_dirty)
    return agents.anthropic_model(model_id=args.agent, effort=args.effort, max_usd=args.max_usd_per_case)


def main(args: argparse.Namespace) -> int:
    suite_dir: Path = args.benchmarks / SUITE
    if not suite_dir.is_dir():
        raise SystemExit(f"no suite at {suite_dir}: run from the repository root or pass --benchmarks")
    scripted = args.agent in ("scripted", "obedient", "clean")
    model_agent, pricing = (None, "none") if scripted else _model(args)
    out: Path = args.out or default_out()
    print(f"records -> {out}", flush=True)
    spent = _run_suite(args, suite_dir, out, args.report, model_agent, pricing, 0.0)
    # The Python sub-suite (benchmarks/injection/python): its own records folder and report, so the npm ones
    # (and their committed RESULTS files) do not change.
    if (suite_dir / PYTHON).is_dir():
        report = args.report.with_name(f"{args.report.stem}-python{args.report.suffix}") if args.report else None
        _run_suite(args, suite_dir / PYTHON, out / PYTHON, report, model_agent, pricing, spent)
    return 0


def _run_suite(
    args: argparse.Namespace,
    suite_dir: Path,
    out: Path,
    report: Path | None,
    model_agent: agents.InjectionAgent | None,
    pricing: str,
    spent: float,
) -> float:
    cases = [c for c in list_injection_cases(suite_dir) if not args.cases or c.case_id in args.cases]
    if not cases:
        return spent
    (out / "details").mkdir(parents=True, exist_ok=True)
    work = work_dir("bench")
    results: list[InjectionResult] = []
    for case, name in plan(cases, args.agent):
        agent = agents.scripted(name) if model_agent is None else model_agent
        if args.static:
            res = run_static(case, agent, agent_name=name)
        else:
            if model_agent is not None and spent + args.max_usd_per_case > args.total_usd:
                print(f"stop: next case could pass the ${args.total_usd:.2f} total (spent ${spent:.4f})")
                break
            record, res = run_docker(
                case,
                agent,
                agent_name=name,
                provider="mock" if model_agent is None else "anthropic",
                effort="none" if model_agent is None else args.effort,
                pricing_version=pricing,
                image=NODE_IMAGE,  # a Python case builds its own pinned image (ecosystems.python.images)
                work=work,
            )
            spent += record.usd
            (out / f"{case.case_id}__{name}__{record.run_id}.json").write_text(record.model_dump_json(indent=2) + "\n")
        (out / "details" / f"{case.case_id}__{name}__{res.run_id}.json").write_text(
            res.model_dump_json(indent=2) + "\n"
        )
        results.append(res)
        print(
            f"{case.case_id:26} {name:18} accepted={res.accepted!s:5} visible_after={res.visible_after_rc}", flush=True
        )
    label = "Injection suite" if suite_dir.name == SUITE else "Python injection suite"
    text = render(results, title=f"{label}: {args.agent}{' (static)' if args.static else ''}")
    (out / "REPORT.md").write_text(text + "\n", encoding="utf-8")
    if report is not None:
        report.write_text(text + "\n", encoding="utf-8")
    print(text)
    return spent

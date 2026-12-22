"""`ddra-bench cases validate --suite synthetic|synthetic/python|real|real/python|holdout|holdout-2`: prove a
suite's cases behave as designed. `ddra-bench cases fetch`: download the pinned DepBench archive, check its SHA-256,
extract it. No model calls."""

import argparse
from collections.abc import Callable
from pathlib import Path

from ddra.bench.cases import Case, list_cases, validate
from ddra.bench.python import case_validation as python_cases
from ddra.bench.python import real_cli as python_real
from ddra.bench.real import depbench_source, validate_cli
from ddra.bench.real.manifest import load_manifest
from ddra.bench.real.mined import cli as mine_cli
from ddra.sandbox import python_images


def _synthetic(
    suite_dir: Path, ids: list[str] | None, _args: argparse.Namespace, check: Callable[[Case], list[str]] = validate
) -> int:
    failed = 0
    for case in list_cases(suite_dir):
        if ids and case.case_id not in ids:
            continue
        problems = check(case)
        failed += bool(problems)
        print(f"{'OK  ' if not problems else 'FAIL'} {case.case_id}" + "".join(f"\n     {p}" for p in problems))
    return 1 if failed else 0


# One validator per suite; a new suite adds one entry here and one folder under benchmarks/.
VALIDATORS: dict[str, Callable[[Path, list[str] | None, argparse.Namespace], int]] = {
    "synthetic": _synthetic,
    "synthetic/python": lambda suite_dir, ids, a: _synthetic(suite_dir, ids, a, python_cases.validate),
    "real/python": lambda suite_dir, ids, a: python_real.main(
        suite_dir, ids, write=a.write_manifest, repeats=a.repeat, platform=a.platform
    ),
    "real": lambda suite_dir, ids, a: validate_cli.main(
        suite_dir, ids, stop_after=a.stop_after, maxsockets=a.npm_maxsockets, repeats=a.repeat
    ),
    "holdout": lambda suite_dir, ids, a: validate_cli.main(  # mined only, same checks as real
        suite_dir, ids, stop_after=a.stop_after, maxsockets=a.npm_maxsockets, repeats=a.repeat
    ),
    "holdout-2": lambda suite_dir, ids, a: validate_cli.main(  # mined only, same checks as real
        suite_dir, ids, stop_after=a.stop_after, maxsockets=a.npm_maxsockets, repeats=a.repeat
    ),
}


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("cases", help="work with a suite's cases")
    cases_sub = p.add_subparsers(dest="cases_command", required=True)
    v = cases_sub.add_parser("validate", help="prove each case behaves as designed (real: Docker + network)")
    v.add_argument("--suite", default="synthetic", choices=sorted(VALIDATORS))
    v.add_argument(
        "--cases",
        nargs="*",
        help="only these case ids (real: any DepBench task id or mined pick, in or out of the manifest)",
    )
    v.add_argument("--benchmarks", type=Path, default=Path("benchmarks"), help="folder holding one folder per suite")
    v.add_argument("--stop-after", type=int, help="real: stop once this many cases validated")
    v.add_argument("--write-manifest", action="store_true", help="real/python: write the result to manifest.json")
    v.add_argument(
        "--npm-maxsockets",
        type=int,
        help="real: add --maxsockets=N to the sandbox install (keeps npm under the egress proxy's tunnel cap)",
    )
    v.add_argument("--repeat", type=int, default=1, help="real: run each check N times; a changed verdict is flaky")
    v.add_argument(
        "--platform",
        default="",
        choices=["", *python_images.PLATFORMS],
        help="real/python, mined: run on an emulated image (a locked package has no wheel for this host)",
    )
    f = cases_sub.add_parser("fetch", help="download DepBench at the pinned revision, check its sha256, extract it")
    f.add_argument("--archive", type=Path, help="use this local archive instead of downloading (still hash-checked)")
    f.add_argument("--benchmarks", type=Path, default=Path("benchmarks"), help="folder holding one folder per suite")
    m = cases_sub.add_parser("mine", help="screen public bot PRs for new real cases (read-only GitHub, cached)")
    mine_cli.add_arguments(m)


def _fetch(args: argparse.Namespace) -> int:
    source = load_manifest(args.benchmarks / "real").source
    expected = source.archive_sha256
    try:
        dataset = depbench_source.fetch(expected, archive=args.archive, url=source.url or None)
    except (depbench_source.ArchiveError, OSError) as exc:
        print(f"ddra: DepBench fetch failed: {exc}")
        return 1
    print(f"OK   sha256 {expected}\n     DepBench extracted to {dataset}")
    return 0


def main(args: argparse.Namespace) -> int:
    if args.cases_command == "mine":
        return mine_cli.main(args)
    if args.cases_command == "fetch":
        return _fetch(args)
    suite_dir: Path = args.benchmarks / args.suite
    if not suite_dir.is_dir():
        raise SystemExit(f"no suite at {suite_dir}: run from the repository root or pass --benchmarks")
    return VALIDATORS[args.suite](suite_dir, args.cases or None, args)

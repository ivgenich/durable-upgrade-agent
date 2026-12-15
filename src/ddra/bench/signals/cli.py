"""`python -m ddra.bench.signals.cli coverage|report`: measure candidate risk signals on the stored patches, $0.

coverage  runs the visible tests of every patched tree with coverage on (Docker, the bench's sandbox) and copies
          each bumped package's changelog out of the install; raw rows go to .cache/signals/ (local, not committed)
report    computes the three signals from those rows and the stored patches and writes results/signals/
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from ddra.bench.real.case import RealCase
from ddra.bench.signals import coverage_run, report
from ddra.bench.signals.patches import Patch, _real_cases, load_all

ROOT = Path.cwd()
CACHE = ROOT / ".cache" / "signals"
RAW = CACHE / "coverage.jsonl"
NOTES = CACHE / "notes"
NOT_MEASURABLE = {"mined__mcollina__borp__55": "the test runner (borp --coverage) sets NODE_V8_COVERAGE itself"}
TYPECHECK_ONLY = ("tsc", "run type")  # visible "tests" that type-check and run no project code


def runs_code(test_cmd: str) -> bool:
    return not any(t in test_cmd for t in TYPECHECK_ONLY)


def _done() -> set[str]:
    if not RAW.is_file():
        return set()
    return {json.loads(line)["key"] for line in RAW.read_text(encoding="utf-8").splitlines() if line.strip()}


def cmd_coverage(only: list[str], redo: bool = False) -> int:
    patches = [p for p in load_all(ROOT) if p.repo_dir is not None]
    real = _real_cases(ROOT)
    done = set() if redo else _done()
    by_case: dict[str, list[Patch]] = defaultdict(list)
    for p in patches:
        if coverage_run.key(p) not in done and (not only or p.case_id in only):
            by_case[p.case_id].append(p)
    CACHE.mkdir(parents=True, exist_ok=True)
    with RAW.open("a", encoding="utf-8") as out:

        def emit(row: dict[str, object]) -> None:
            out.write(json.dumps(row) + "\n")
            out.flush()

        for i, (case_id, group) in enumerate(sorted(by_case.items()), 1):
            print(f"[{i}/{len(by_case)}] {case_id}: {len(group)} patches", flush=True)
            test_cmd = real[case_id].test_cmd if case_id in real else "npm test"
            why = NOT_MEASURABLE.get(case_id) or ("" if runs_code(test_cmd) else "visible check is a type check only")
            if why:
                for p in group:
                    emit({"key": coverage_run.key(p), "not_applicable": why})
                continue
            try:
                coverage_run.run_case(case_id, group, real, work=CACHE / "work", notes_dir=NOTES, emit=emit)
            except Exception as exc:  # one broken case must not stop the rest
                for p in group:
                    emit({"key": coverage_run.key(p), "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
    return 0


def cmd_report(out_dir: Path) -> int:
    patches = load_all(ROOT)
    real: dict[str, RealCase] = _real_cases(ROOT)
    rows = {}
    if RAW.is_file():
        for line in RAW.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[row["key"]] = row  # the last row for a key wins (a re-run)
    report.write(patches, rows, real, NOTES, out_dir)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ddra-signals")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("coverage")
    c.add_argument("--case", action="append", default=[])
    c.add_argument("--redo", action="store_true", help="run again patches that already have a row")
    r = sub.add_parser("report")
    r.add_argument("--out", type=Path, default=ROOT / "results" / "signals")
    args = ap.parse_args(argv)
    return cmd_coverage(args.case, args.redo) if args.cmd == "coverage" else cmd_report(args.out)


if __name__ == "__main__":
    sys.exit(main())

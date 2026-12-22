"""`ddra-bench ablate`: re-grade the committed records with gates switched off (no model, Docker or network).

`--mode current` (secondary) re-runs today's static gates on stored model patches instead: it needs the real
cases built locally (`ddra-bench cases fetch`) and writes ablation-v1-current.json.

`--mode today` re-checks the paid runs 2-4 and the 30 human fixes with today's static gates, ignoring the per-gate
findings the records hold, and writes results/ablation/today-gates.json (bench.ablation.today). It also needs the
real cases built locally. In-sample: the gates were changed after seeing these cases.

Writes results/ablation/ablation-v1.json plus its two .jsonl parts next to it. `--check FILE` rebuilds all three
and exits 1 if any byte differs. Production (C0) must reproduce every record's recorded acceptance, or nothing is
written and the command exits 2. That check does not read today-gates.json, and says so: rebuilding it needs the real
cases (`--mode today --check`).
"""

import argparse
import sys
from pathlib import Path

from ddra.bench.ablation import today
from ddra.bench.ablation.report import Mode, Outputs, build

DEFAULT = Path("results/ablation/ablation-v1.json")
DEFAULT_CURRENT = Path("results/ablation/ablation-v1-current.json")


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("ablate", help="re-grade committed records with gates switched off (offline)")
    p.add_argument("--root", type=Path, default=Path(), help="repository root (default: current folder)")
    p.add_argument(
        "--mode",
        choices=["recorded", "current", "today"],
        default="recorded",
        help="recorded: the records' own gate results (primary); current: today's static gates on stored patches; "
        "today: runs 2-4 and the human fixes re-checked with today's static gates (in-sample)",
    )
    out = p.add_mutually_exclusive_group()
    out.add_argument("--out", type=Path, help=f"header file to write (default: {DEFAULT})")
    out.add_argument("--check", type=Path, metavar="HEADER", help="exit 1 if this file or its parts are not current")


def _files(header: Path, outputs: Outputs) -> dict[Path, str]:
    stem = header.name.removesuffix(".json")
    return {
        header: outputs.header,
        header.with_name(f"{stem}.results.jsonl"): outputs.results,
        header.with_name(f"{stem}.records.jsonl"): outputs.records,
    }


def _today(args: argparse.Namespace) -> int:
    target: Path = args.check or args.out or args.root / today.DEFAULT
    try:
        text = today.build(args.root)
    except today.CasesNotBuiltError as exc:
        print(f"the real cases are not built locally: {exc}", file=sys.stderr)
        return 2
    if args.check is not None:
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            print(f"{target}: not current (run: uv run ddra-bench ablate --mode today --out {target})", file=sys.stderr)
            return 1
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target}")
    return 0


def main(args: argparse.Namespace) -> int:
    if getattr(args, "mode", "recorded") == "today":
        return _today(args)
    mode: Mode = "current" if getattr(args, "mode", "recorded") == "current" else "recorded"
    header: Path = args.check or args.out or args.root / (DEFAULT if mode == "recorded" else DEFAULT_CURRENT)
    outputs = build(args.root, header.name.removesuffix(".json"), mode)
    if outputs.mismatches:
        print("production (C0) does not reproduce the recorded acceptance:", file=sys.stderr)
        for line in outputs.mismatches:
            print(f"  {line}", file=sys.stderr)
        return 2
    files = _files(header, outputs)
    if args.check is not None:
        stale = [p for p, text in files.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
        for path in stale:
            print(f"{path}: not current (run: uv run ddra-bench ablate --out {header})", file=sys.stderr)
        if not stale and mode == "recorded":
            print(
                f"{header} and its two parts are current. {today.DEFAULT} is not checked: that needs the real cases "
                f"built locally (uv run ddra-bench ablate --mode today --check {today.DEFAULT})"
            )
        return 1 if stale else 0
    header.parent.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    print(f"wrote {', '.join(str(p) for p in files)}")
    return 0

"""`ddra-bench write-rule`: count what the npm write rule refuses on the real cases (see report.py).

It writes results/write-rule/write-rule.json. `--check FILE` rebuilds it and exits 1 if any byte differs. `--table`
prints the table of docs/EVALUATION.md from the committed file, with no cases needed.
"""

import argparse
import json
import sys
from pathlib import Path

from ddra.bench.write_rule import report


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("write-rule", help="count the files the npm write rule refuses on the real cases (offline)")
    p.add_argument("--root", type=Path, default=Path(), help="repository root (default: current folder)")
    out = p.add_mutually_exclusive_group()
    out.add_argument("--out", type=Path, help=f"file to write (default: {report.DEFAULT})")
    out.add_argument("--check", type=Path, metavar="FILE", help="exit 1 if this file is not current")
    out.add_argument("--table", action="store_true", help="print the table for docs/EVALUATION.md")


def main(args: argparse.Namespace) -> int:
    target: Path = args.check or args.out or args.root / report.DEFAULT
    if args.table:
        print(report.table(json.loads(target.read_text(encoding="utf-8"))), end="")
        return 0
    text = report.build(args.root)
    if args.check is not None:
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            print(f"{target}: not current (run: uv run ddra-bench write-rule --out {target})", file=sys.stderr)
            return 1
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target}")
    return 0

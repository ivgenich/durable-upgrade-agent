"""ddra-bench: score run records offline (`score`), run a suite (`run`), validate a suite's cases (`cases validate`),
build the evidence page (`site`), re-grade with gates switched off (`ablate`), shadow mode on new public
Dependabot PRs (`shadow`, docs/SHADOW.md), count what the npm write rule refuses (`write-rule`).

`score` needs no model, Docker or network. `cases validate --suite synthetic` runs node on the host (our own
vendored fixtures only); `--suite real` fetches the pinned repos and runs them in the Docker sandbox.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from ddra.bench import cases_cli, run_cli
from ddra.bench.ablation import cli as ablation_cli
from ddra.bench.injection import cli as injection_cli
from ddra.bench.records import load_dir
from ddra.bench.score import score
from ddra.bench.site import cli as site_cli
from ddra.bench.write_rule import cli as write_rule_cli
from ddra.core import version
from ddra.shadow import cli as shadow_cli


def to_json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def _flatten(value: object, prefix: str = "") -> dict[str, object]:
    if isinstance(value, dict):
        out: dict[str, object] = {}
        for key, child in value.items():
            out.update(_flatten(child, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: value}


def diff(expected: object, actual: object) -> list[str]:
    """One line per path whose value differs, is missing, or is new."""
    exp, act = _flatten(expected), _flatten(actual)
    lines = []
    for key in sorted(exp.keys() | act.keys()):
        if key not in act:
            lines.append(f"{key}: expected {exp[key]!r}, missing")
        elif key not in exp:
            lines.append(f"{key}: unexpected {act[key]!r}")
        elif exp[key] != act[key]:
            lines.append(f"{key}: expected {exp[key]!r}, got {act[key]!r}")
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ddra-bench", description=__doc__)
    version.add_flag(parser)
    sub = parser.add_subparsers(dest="command", required=True)
    sc = sub.add_parser("score", help="score a directory of run records")
    sc.add_argument("runs_dir", type=Path)
    sc.add_argument("--check", type=Path, metavar="EXPECTED", help="exit 1 if the score differs from this file")
    sc.add_argument("--write", type=Path, metavar="EXPECTED", help="write the score to this file")
    run_cli.add_parser(sub)
    injection_cli.add_parser(sub)
    cases_cli.add_parser(sub)
    site_cli.add_parser(sub)
    ablation_cli.add_parser(sub)
    shadow_cli.add_parser(sub)
    write_rule_cli.add_parser(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if (code := shadow_cli.passthrough(list(sys.argv[1:] if argv is None else argv))) is not None:
        return code
    args = _parser().parse_args(argv)
    if args.command == "injection":
        return injection_cli.main(args)
    if args.command == "run":
        return run_cli.main(args)
    if args.command == "cases":
        return cases_cli.main(args)
    if args.command == "site":
        return site_cli.main(args)
    if args.command == "ablate":
        return ablation_cli.main(args)
    if args.command == "shadow":
        return shadow_cli.main(args)
    if args.command == "write-rule":
        return write_rule_cli.main(args)
    result = score(load_dir(args.runs_dir))
    print(to_json(result), end="")
    if args.write is not None:
        args.write.write_text(to_json(result), encoding="utf-8")
    if args.check is not None:
        expected = json.loads(args.check.read_text(encoding="utf-8"))
        lines = diff(expected, result)
        if lines:
            print(f"score differs from {args.check}:", file=sys.stderr)
            for line in lines:
                print(f"  {line}", file=sys.stderr)
            return 1
    return 0

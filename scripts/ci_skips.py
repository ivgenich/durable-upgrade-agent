"""CI check: no test was skipped for a reason CI does not expect.

A shard that lacks a service, a tool or an environment variable can turn a test into a silent skip. This script reads
a pytest JUnit report and fails on any skip whose reason is not in EXPECTED.

    uv run python -m scripts.ci_skips REPORT.xml [--none]

`--none` allows no skip at all. Exit 0: only expected skips. Exit 1: another skip, or no test in the report.
"""

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

EXPECTED = (
    "real cases are opt-in",  # DDRA_REAL_CASES=1: network and large images
    "DepBench dataset not downloaded",
)
# The LangGraph parity step installs langgraph and runs these two modules with --none. No other module may skip so.
LANGGRAPH = "could not import 'langgraph'"
LANGGRAPH_MODULES = {"test_langgraph_loop", "test_langgraph_bench_parity"}


def skips(report: str) -> tuple[int, list[tuple[str, str]]]:
    """How many tests the report holds, and the (test, reason) of each skipped one."""
    cases = list(ET.fromstring(report).iter("testcase"))  # noqa: S314 - written by our own pytest run
    found = []
    for case in cases:
        for skip in case.iter("skipped"):
            # A module skipped at import says "collection skipped" and gives the reason in the text.
            reason = f"{skip.get('message', '')} {skip.text or ''}".strip()
            found.append((f"{case.get('classname')}::{case.get('name')}", reason))
    return len(cases), found


def is_expected(test: str, reason: str) -> bool:
    if LANGGRAPH in reason:
        return not LANGGRAPH_MODULES.isdisjoint(test.replace(":", ".").split("."))
    return any(e in reason for e in EXPECTED)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--none", action="store_true")
    args = parser.parse_args(argv)
    total, found = skips(args.report.read_text(encoding="utf-8"))
    wrong = [(test, reason) for test, reason in found if args.none or not is_expected(test, reason)]
    print(f"{total} tests, {len(found)} skipped, {len(wrong)} for a reason CI does not expect")
    for test, reason in wrong:
        print(f"{test}: {reason}")
    return 1 if wrong or not total else 0


if __name__ == "__main__":
    sys.exit(main())

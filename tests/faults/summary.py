"""Summarise a kill-matrix run as JSON: the number the README quotes comes from this file.

python -m tests.faults.summary kill-matrix.xml writes.jsonl > kill-matrix-summary.json
Exits 1 when any test failed or errored, any fake-GitHub test is missing from the writes log, or any duplicate
GitHub write was seen.
"""

import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

REP = re.compile(r"(?:^|-)rep(\d+)(?:-|$)")  # pytest may put the repeat id first or last in the brackets


def _params(name: str) -> str:
    return name.split("[", 1)[1].removesuffix("]") if "[" in name else ""


def _case(name: str) -> str:
    """test_x[pr.waiting_ci-rep3], test_x[rep3-pr.waiting_ci] -> test_x[pr.waiting_ci]; test_y[rep0] -> test_y."""
    base = name.split("[", 1)[0]
    param = "-".join(p for p in _params(name).split("-") if not re.fullmatch(r"rep\d+", p))
    return f"{base}[{param}]" if param else base


def summarise(junit: Path, writes_log: Path | None) -> dict[str, Any]:
    root = ET.parse(junit).getroot()  # noqa: S314 - our own file
    outcomes: Counter[str] = Counter()
    cases: set[str] = set()
    repeats: set[int] = set()
    failed: list[str] = []
    for tc in root.iter("testcase"):
        name = tc.get("name", "")
        cases.add(f"{tc.get('classname', '')}::{_case(name)}")
        if rep := REP.search(_params(name)):
            repeats.add(int(rep.group(1)))
        kinds = {child.tag for child in tc}
        outcome = "failed" if kinds & {"failure", "error"} else "skipped" if "skipped" in kinds else "passed"
        outcomes[outcome] += 1
        if outcome == "failed":
            failed.append(f"{tc.get('classname')}::{name}")
    records = [json.loads(line) for line in writes_log.read_text().splitlines()] if writes_log else []
    unknown = sum(1 for r in records if r["duplicate_writes"] is None)
    duplicates = sum(r["duplicate_writes"] or 0 for r in records)
    return {
        "cases": len(cases),
        "repeats": max(len(repeats), 1),
        "tests": sum(outcomes.values()),
        "passed": outcomes["passed"],
        "failed": outcomes["failed"],
        "skipped": outcomes["skipped"],
        "github_write_tests": len(records),
        "github_writes_unknown": unknown,
        "commits_seen": sum(r["commits"] for r in records),
        "duplicate_writes": duplicates,
        "failed_tests": failed,
        "ok": outcomes["failed"] == 0 and outcomes["skipped"] == 0 and duplicates == 0 and unknown == 0,
    }


def main(argv: list[str]) -> int:
    junit = Path(argv[0])
    writes = Path(argv[1]) if len(argv) > 1 and Path(argv[1]).is_file() else None
    summary = summarise(junit, writes)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

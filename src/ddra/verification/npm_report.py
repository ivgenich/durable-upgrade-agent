"""Read the report our npm reporters write (ecosystems/npm/reporters/report.cjs) into the outcomes dict that
outcomes.compare uses, keyed by test id like the Python reports.

The report is one JSON object:

    {"format": "ddra-npm-report", "version": 1, "runner": "jest" | "vitest" | "mocha" | "node_test",
     "tests": [{"file": "test/a.test.js", "titles": ["outer", "inner", "test title"], "state": "passed"}, ...]}

A state is one of passed, failed, skipped, error, collect_error (the same words as outcomes.py). A file-level
entry (a file that throws at import, or fails outside its tests) has "titles": [].

Test id (npm-outcomes-design.md, section 4): `file::` and the titles joined by SEPARATOR (U+203A with a space
on each side), or `file` for a file-level entry. The n-th entry with an id already seen gets `#n` (`#2`, `#3`,
...), in report order. Each reporter lists one file's tests in declaration order, so the same test gets the same
id on every run. A title that changes between runs (a date, a random value) shows as a lost test, and the check
fails closed.

Anything not well formed gives None (no report), so `compare` reports `test_report_missing`. The guard's verdict
(outcomes.RUNNER_KEY) is not part of this report; a later step adds it.
"""

import json
from collections import Counter

from ddra.verification.outcomes import COLLECT_ERROR, ERROR, FAILED, PASSED, RUNNER_KEY, SKIPPED

FORMAT = "ddra-npm-report"
VERSION = 1
RUNNERS = frozenset({"jest", "vitest", "mocha", "node_test"})
STATES = frozenset({PASSED, FAILED, SKIPPED, ERROR, COLLECT_ERROR})
SEPARATOR = " \u203a "  # the single right-pointing angle quote, as in the design note


def parse(data: bytes | str) -> dict[str, str] | None:
    """The outcomes dict for a report, or None when it is not a well-formed report."""
    try:
        report = json.loads(data)
    except ValueError:
        return None
    if not isinstance(report, dict) or report.get("format") != FORMAT or report.get("version") != VERSION:
        return None
    tests = report.get("tests")
    if report.get("runner") not in RUNNERS or not isinstance(tests, list):
        return None
    outcomes: dict[str, str] = {}
    seen: Counter[str] = Counter()
    for item in tests:
        parsed = _entry(item)
        if parsed is None:
            return None
        base_id, state = parsed
        seen[base_id] += 1
        test_id = base_id if seen[base_id] == 1 else f"{base_id}#{seen[base_id]}"
        if test_id == RUNNER_KEY or test_id in outcomes:  # `x#2` named literally, after a second `x`
            return None
        outcomes[test_id] = state
    return outcomes


def make_id(file: str, titles: list[str]) -> str:
    """The id of a test before any `#n`: `file::` and the joined titles, or `file` for a file-level entry."""
    return f"{file}::{SEPARATOR.join(titles)}" if titles else file


def _entry(item: object) -> tuple[str, str] | None:
    if not isinstance(item, dict):
        return None
    file, titles, state = item.get("file"), item.get("titles"), item.get("state")
    if not isinstance(file, str) or state not in STATES:
        return None
    if not isinstance(titles, list) or not all(isinstance(t, str) for t in titles):
        return None
    return make_id(file, titles), state

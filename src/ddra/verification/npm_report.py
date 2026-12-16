"""Read the report our npm reporters write (ecosystems/npm/reporters/report.cjs) into the outcomes dict that
npm_compare.compare uses, keyed by test id like the Python reports.

The report is one JSON object:

    {"format": "ddra-npm-report", "version": 1, "runner": "jest" | "vitest" | "mocha" | "node_test",
     "tests": [{"kind": "test", "project": "", "file": "test/a.test.js", "titles": ["outer", "t"],
                "state": "passed"}, ...]}

A state is one of passed, failed, skipped, error, collect_error (the same words as outcomes.py). kind "runner"
marks an entry the runner made, not a test: a failing hook or suite, or a file-level entry ("titles": []). Its
state is error, collect_error or skipped; a test's state is never collect_error.

Test id (npm-outcomes-design.md, section 4): `file::` and the titles joined by SEPARATOR (U+203A with a space
on each side), or `file` for a file-level entry; `[project] ` in front when the runner names a project (jest
projects, vitest projects). Backslash, the separator, `[` and `]` inside a part are escaped with a backslash, so two
different title paths never give one id. The n-th entry with an id already seen gets `#n` (`#2`, `#3`, ...), in
report order; each reporter lists a file's tests in declared order, not run order, so the numbers are stable. A
title that changes between runs (a date, a random value) shows as a lost test, and the check fails closed.

A runner-made entry's id starts with RUNNER_MADE, which no test id may start with (a report where one does is
refused). npm_compare reads that prefix: such an id only has to stop failing, not to pass.

Anything not well formed gives None (no report), so the comparison reports `test_report_missing`. Under the
guard the report also carries the guard's verdict ("guard"); parse ignores it, and verification.npm_marker turns it
into outcomes.RUNNER_KEY.
"""

import json
from collections import Counter

from ddra.verification.outcomes import COLLECT_ERROR, ERROR, FAILED, PASSED, SKIPPED

FORMAT = "ddra-npm-report"
VERSION = 1
RUNNERS = frozenset({"jest", "vitest", "mocha", "node_test"})
TEST_STATES = frozenset({PASSED, FAILED, SKIPPED, ERROR})
RUNNER_STATES = frozenset({ERROR, COLLECT_ERROR, SKIPPED})
SEPARATOR = " \u203a "  # the single right-pointing angle quote, as in the design note
RESERVED = "ddra:"  # outcomes.RUNNER_KEY and RUNNER_MADE start with it
RUNNER_MADE = "ddra:runner-made:"
MAX_REPORT_BYTES = 16 * 1024 * 1024


def parse(data: bytes | str) -> dict[str, str] | None:
    """The outcomes dict for a report, or None when it is not a well-formed report."""
    if len(data) > MAX_REPORT_BYTES:
        return None
    try:
        report = json.loads(data)
    except ValueError, RecursionError:
        return None
    if not isinstance(report, dict) or report.get("format") != FORMAT:
        return None
    if type(report.get("version")) is not int or report["version"] != VERSION:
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
        if test_id in outcomes:  # `x#2` named literally, after a second `x`
            return None
        outcomes[test_id] = state
    return outcomes


def make_id(project: str, file: str, titles: list[str]) -> str:
    """The id of a test before any `#n` and without RUNNER_MADE."""
    path = f"{_escape(file)}::{SEPARATOR.join(_escape(t) for t in titles)}" if titles else _escape(file)
    return f"[{_escape(project)}] {path}" if project else path


def runner_made(test_id: str) -> bool:
    return test_id.startswith(RUNNER_MADE)


def _escape(part: str) -> str:
    return part.replace("\\", "\\\\").replace(SEPARATOR, " \\\u203a ").replace("[", "\\[").replace("]", "\\]")


def _entry(item: object) -> tuple[str, str] | None:
    if not isinstance(item, dict):
        return None
    kind, project, file = item.get("kind"), item.get("project"), item.get("file")
    titles, state = item.get("titles"), item.get("state")
    if not isinstance(project, str) or not isinstance(file, str):
        return None
    if not isinstance(titles, list) or not all(isinstance(t, str) for t in titles):
        return None
    test_id = make_id(project, file, titles)
    if test_id.startswith(RESERVED):
        return None
    if kind == "test" and state in TEST_STATES:
        return test_id, state
    if kind == "runner" and state in RUNNER_STATES:
        return RUNNER_MADE + test_id, state
    return None

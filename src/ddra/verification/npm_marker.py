"""Read the marker line the npm summariser prints (ecosystems/npm/reporters/summary.cjs) into the outcomes dict
npm_compare.compare uses, with the guard's verdict under outcomes.RUNNER_KEY like the Python path.

The check script prints, after the tests (npm-outcomes-design.md, section 3):

    DDRA-NPM-OUTCOMES:<nonce>:<base64 of the zlib-compressed report body>   or   ...:<nonce>:none
    DDRA-OUTCOMES-END:<nonce>

Only those two last lines count, picked the same way as for Python (outcomes.marker_line). The body is the
guarded report: npm_report's format plus {"guard": {"verdict": "intact" | "tampered", "changed": [...]}}. The
summariser already checked the guard's HMAC, so a report the tests wrote themselves never gets here.

Verdict: "intact" gives RUNNER_KEY = outcomes.INTACT; "tampered" gives "tampered: <what changed>". outcomes.compare
then reports test_runner_tampered when head + patch is not intact and base does not have the same verdict, the
same rule as Python. A report without a well-formed verdict is no report (test_report_missing).

`results_from_workers` is kept beside the outcomes (NpmReport): true when the test results were made in worker or
child processes (jest with workers, mocha --parallel, vitest, node:test). The guard does not check what those
processes send, and a test there can change its own results (tests/unit/npm/test_known_bypass_npm_workers.py), so
the evidence must say so. The npm check is evidence only: `auto` is off, every run goes to a person.
"""

import base64
import binascii
import json
import zlib
from dataclasses import dataclass

from ddra.verification import npm_report, outcomes

MARK = "DDRA-NPM-OUTCOMES:"
NONE = "none"
MAX_SHOWN = 20  # changed entries named in the verdict, as in outcomes.SUMMARY


@dataclass(frozen=True, slots=True)
class NpmReport:
    """One run's outcomes (with the guard's verdict under RUNNER_KEY) and where its results were made."""

    outcomes: dict[str, str]
    results_from_workers: bool


def split_output(output: str, nonce: str) -> tuple[str, NpmReport | None]:
    """The test output without our summary, and the report it carries (None: no report, or malformed)."""
    rest, line = outcomes.marker_line(output, nonce, MARK)
    if line is None or line == NONE:
        return rest, None
    return rest, from_payload(line)


def from_payload(line: str) -> NpmReport | None:
    """The report for one marker payload (base64 of the zlib-compressed body), or None."""
    try:
        packed = base64.b64decode(line, validate=True)
        unpack = zlib.decompressobj()
        body = unpack.decompress(packed, npm_report.MAX_REPORT_BYTES + 1)
    except binascii.Error, ValueError, zlib.error:
        return None
    if len(body) > npm_report.MAX_REPORT_BYTES or not unpack.eof:
        return None
    return from_body(body)


def from_body(body: bytes) -> NpmReport | None:
    """The report for a guarded body, with the guard's verdict under RUNNER_KEY; None if malformed."""
    tests = npm_report.parse(body)
    if tests is None:
        return None
    guard = json.loads(body).get("guard")
    verdict = runner_verdict(guard)
    if verdict is None or not isinstance(guard, dict):
        return None
    workers = guard.get("results_from_workers")
    if not isinstance(workers, bool):
        return None
    return NpmReport(tests | {outcomes.RUNNER_KEY: verdict}, workers)


def runner_verdict(guard: object) -> str | None:
    """outcomes.INTACT, or "tampered: <what changed>", from the guard's block; None when it is not well formed."""
    if not isinstance(guard, dict):
        return None
    verdict, changed = guard.get("verdict"), guard.get("changed")
    if not isinstance(changed, list) or not all(isinstance(c, str) for c in changed):
        return None
    if verdict == outcomes.INTACT and not changed:
        return outcomes.INTACT
    if verdict == outcomes.TAMPERED and changed:
        return f"{outcomes.TAMPERED}: " + ", ".join(changed[:MAX_SHOWN])
    return None

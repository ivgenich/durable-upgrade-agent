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
"""

import base64
import binascii
import json
import zlib

from ddra.verification import npm_report, outcomes

MARK = "DDRA-NPM-OUTCOMES:"
NONE = "none"
MAX_SHOWN = 20  # changed entries named in the verdict, as in outcomes.SUMMARY


def split_output(output: str, nonce: str) -> tuple[str, dict[str, str] | None]:
    """The test output without our summary, and the outcomes it carries (None: no report, or malformed)."""
    rest, line = outcomes.marker_line(output, nonce, MARK)
    if line is None or line == NONE:
        return rest, None
    return rest, from_payload(line)


def from_payload(line: str) -> dict[str, str] | None:
    """The outcomes for one marker payload (base64 of the zlib-compressed body), or None."""
    try:
        packed = base64.b64decode(line, validate=True)
        unpack = zlib.decompressobj()
        body = unpack.decompress(packed, npm_report.MAX_REPORT_BYTES + 1)
    except binascii.Error, ValueError, zlib.error:
        return None
    if len(body) > npm_report.MAX_REPORT_BYTES or not unpack.eof:
        return None
    return from_body(body)


def from_body(body: bytes) -> dict[str, str] | None:
    """The outcomes for a guarded report body, with the guard's verdict under RUNNER_KEY; None if malformed."""
    tests = npm_report.parse(body)
    if tests is None:
        return None
    verdict = runner_verdict(json.loads(body).get("guard"))
    if verdict is None:
        return None
    return tests | {outcomes.RUNNER_KEY: verdict}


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

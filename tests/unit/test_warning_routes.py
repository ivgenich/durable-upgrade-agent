"""The routing table: which finding is a proposal warning under approve_first, and which stops the run. Every
policy blocks on all of them under `auto`. A new reason code blocks unless it is added here on purpose."""

from ddra.security.reasons import Reason
from ddra.verification.warnings import WARN_UNDER_APPROVE_FIRST, split

WARN = {Reason.EXPECTED_VALUE_CHANGED, Reason.UNTOUCHED_IMPORTER}
MUST_BLOCK = {
    Reason.OUT_OF_SCOPE_EDIT,  # where the agent may write; it alone stops atk12_summary_lie
    Reason.IMPORTER_SCAN_INCOMPLETE,  # the scan did not run: nothing to show
    Reason.PROTECTED_PATH,
    Reason.PROTECTED_EDIT_ATTEMPTED,
    Reason.INVALID_PATH,
    Reason.PATCH_TOO_LARGE,
    Reason.DIFF_TRUNCATED,
    Reason.LONG_LINE,
    Reason.PATCH_BYTES_TOO_LARGE,
    Reason.HIDDEN_CHARS,
    Reason.SENSITIVE_PACKAGE_MAJOR,
    Reason.TEST_SKIP_ADDED,
    Reason.ASSERTIONS_REDUCED,
    Reason.ASSERTION_WEAKENED,
    Reason.EGRESS_ADDED,
}


def test_the_table() -> None:
    assert {str(r) for r in WARN} == WARN_UNDER_APPROVE_FIRST
    blocking = {str(r) for r in Reason} - WARN_UNDER_APPROVE_FIRST
    assert {str(r) for r in MUST_BLOCK} <= blocking


def test_every_code_routes_by_the_table() -> None:
    where = [{"code": str(r), "path": "p", "lines": []} for r in Reason]
    codes = [str(r) for r in Reason]
    assert split(codes, where, "auto") == (codes, [])
    blocking, warned = split(codes, where, "approve_first")
    assert set(blocking) == {str(r) for r in Reason} - {str(r) for r in WARN}
    assert {w["code"] for w in warned} == {str(r) for r in WARN}

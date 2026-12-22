"""The finding codes /metrics may show as a label (app/gate_counts.py). Fixed lists from our own code: a code read
from the database that is in none of them is counted as `other`, so the number of series cannot grow with use and no
text from a repository or a model can become a label.

tests/unit/test_gate_codes.py compares these lists with the gates' own code.
"""

from ddra.core.reasons import Reason
from ddra.verification import declared, npm_compare, warnings

OTHER = "other"
BLOCKED, WARNED, NOTE = "blocked", "warned", "note"

RULES = frozenset(str(r) for r in Reason)  # the text, lockfile, manifest and risk rules
VERDICTS = frozenset(  # the three test runs of verification.verify.decide
    {"check_timed_out", "base_already_red", "nothing_to_fix", "no_patch", "still_failing"}
)
OUTCOMES = frozenset(  # the per-test comparison (verification.outcomes, npm_compare)
    {
        "test_report_missing",
        "test_runner_tampered",
        "test_outcome_regressed",
        "target_test_not_passing",
        "test_count_reduced",
        declared.CODE,
        npm_compare.REPORT_MISSING,
    }
)
PREFLIGHT = frozenset({"no_npm_lockfile"})  # workflows.checkout_steps: a preflight finding that is no Reason

CAN_BLOCK = RULES | VERDICTS | OUTCOMES | PREFLIGHT
CAN_WARN = (
    warnings.WARN_UNDER_APPROVE_FIRST | warnings.WARN_WHEN_OUTCOMES_CLEAN | {declared.CODE, npm_compare.REPORT_MISSING}
)
NOTES = warnings.NOTES  # shown to the approver, never a finding

SERIES = tuple(
    sorted(
        {(BLOCKED, c) for c in CAN_BLOCK | {OTHER}}
        | {(WARNED, c) for c in CAN_WARN | {OTHER}}
        | {(NOTE, c) for c in NOTES}
    )
)


def label(outcome: str, code: str) -> tuple[str, str]:
    """The series one recorded code counts in: always one of SERIES."""
    if outcome == WARNED and code in NOTES:
        return NOTE, code
    return (outcome, code) if (outcome, code) in _SERIES else (outcome, OTHER)


_SERIES = frozenset(SERIES)

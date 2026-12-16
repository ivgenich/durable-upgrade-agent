"""Which push route a run takes: the configured policy, except that `auto` needs per-test outcome checks.

Under `auto` nothing is read by a person before the push, so the gates are the only control. The per-test outcome
check (verification/outcomes.py: every test that ran before the patch must still run and pass after it) catches a
skipped or weakened test whatever its spelling. Where that check is not available, the source checks are text rules
that reviews keep finding new spellings for, so a run there takes the `approve_first` route even when the policy is
`auto`: it posts the proposal and waits for a person to approve the patch hash.

Today that is every npm and yarn run (no per-test check yet: verification.npm_outcomes is off), a Python repo whose
tests run through its own script, and a run whose base check had no passing test (outcomes.after_base: the
comparison was clean with nothing checked).

`policy_step` records the route as a plain policy value (`approve_first` or `auto`), so code from before this rule,
if it were deployed again, would still follow a recorded `approve_first`. A run that recorded `auto` before this
rule and has not pushed yet replays `auto`.
"""

from ddra.verification import outcomes

AUTO = "auto"
APPROVE_FIRST = "approve_first"
REASON = "auto_needs_per_test_check"
NOTICE = (
    "DDRA_PUSH_POLICY is auto, but this repo's test results are not checked test by test, so ddra asks for "
    "approval before it pushes."
)


def reason(policy: str, test_outcomes: str | None) -> str | None:
    """REASON when the policy is `auto` but the run has no per-test check, else None."""
    if policy == AUTO and test_outcomes != outcomes.CHECKED:
        return REASON
    return None


def decide(policy: str, test_outcomes: str | None) -> str:
    """The route to record: the policy, or `approve_first` for `auto` without a per-test check."""
    return APPROVE_FIRST if reason(policy, test_outcomes) else policy

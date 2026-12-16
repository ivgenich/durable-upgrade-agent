"""Which push route a run takes: the configured policy, except that `auto` is turned off for now.

Under `auto` nothing is read by a person before the push, so the gates are the only control. For Python with pytest
or unittest the per-test outcome check (verification/outcomes.py) was meant to be that control, but a new test file
can forge it: an 8-line pytest test that edits the junit reporter makes a failing test show as passed and pytest
exit 0, and the source checks find nothing in it (tests/unit/test_known_bypass_pytest_report.py). The npm per-test
check (evidence only) was shown forgeable from test files too. So every run takes the `approve_first` route when
the policy is `auto`, whatever the ecosystem: it posts the proposal and waits for a person to approve the patch hash.

`reason` keeps its `test_outcomes` argument so a later rule can turn `auto` back on for some runs. The planned rule:
the deciding run uses pristine test files from the PR head plus a harness canary test, after more adversarial
review (docs/ROADMAP.md).

`policy_step` records the route as a plain policy value (`approve_first` or `auto`), so code from before this rule,
if it were deployed again, would still follow a recorded `approve_first`. A run that recorded `auto` before this
change and has not pushed yet replays `auto`: its recorded step output is followed, not this function.
"""

AUTO = "auto"
APPROVE_FIRST = "approve_first"
REASON = "auto_disabled_forgeable_checks"
NOTICE = (
    "DDRA_PUSH_POLICY is auto, but auto is turned off: a test file can forge the per-test results, so a person "
    "approves before ddra pushes."
)


def reason(policy: str, test_outcomes: str | None) -> str | None:
    """REASON when the policy is `auto` (for every run and ecosystem today), else None. `test_outcomes` is kept
    for a later rule that may turn `auto` back on for checked runs."""
    del test_outcomes  # no run qualifies for `auto` today
    if policy == AUTO:
        return REASON
    return None


def decide(policy: str, test_outcomes: str | None) -> str:
    """The route to record: `auto` only when the policy is exactly `auto` and `reason` gives none (no run today);
    `approve_first` for everything else, including a value that is neither, so an unexpected value fails closed."""
    return AUTO if policy == AUTO and reason(policy, test_outcomes) is None else APPROVE_FIRST

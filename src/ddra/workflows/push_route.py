"""Which push route a run takes: the configured policy, except that `auto` is turned off for now.

Under `auto` nothing is read by a person before the push, so the gates are the only control. For Python with pytest
or unittest the per-test outcome check (verification/outcomes.py) was meant to be that control, but a new test file
can forge it: an 8-line pytest test that edits the junit reporter makes a failing test show as passed and pytest
exit 0, and the source checks find nothing in it (tests/unit/test_known_bypass_pytest_report.py). The npm per-test
check (evidence only) was shown forgeable from test files too. So every run takes the `approve_first` route when
the policy is `auto`, whatever the ecosystem: it posts the proposal and waits for a person to approve the patch hash.

`reason` keeps its `test_outcomes` argument so a later rule can turn `auto` back on for some runs. The stronger rule
is built but off (verification/auto_rule.py): the deciding run uses the PR head's test files plus a harness canary.
Its result reaches this module as `rule` only when DDRA_AUTO_RULE=pristine_canary is set too (default `off`);
`rule` None (every default run) keeps `auto` off as before. It awaits more adversarial review and the owner's
decision (docs/THREAT_MODEL.md, "The auto rule (off)").

`policy_step` records the route as a plain policy value (`approve_first` or `auto`), so code from before this rule,
if it were deployed again, would still follow a recorded `approve_first`. A run that recorded `auto` before this
change and has not pushed yet replays `auto`: its recorded step output is followed, not this function.
"""

from ddra.verification import auto_rule

AUTO = "auto"
APPROVE_FIRST = "approve_first"
REASON = "auto_disabled_forgeable_checks"
NOTICE = (
    "DDRA_PUSH_POLICY is auto, but auto is turned off: a test file can forge the per-test results, so a person "
    "approves before ddra pushes."
)
RULE_NOTICE = (
    "DDRA_PUSH_POLICY is auto with DDRA_AUTO_RULE=pristine_canary, but this run did not pass that rule ({why}), so "
    "a person approves before ddra pushes."
)


def reason(policy: str, test_outcomes: str | None, rule: str | None = None) -> str | None:
    """Why `auto` is not followed, or None. Not `auto`: None. `rule` None (the rule did not run, the default):
    REASON, as for every run before the rule. `rule` is auto_rule.PASSED: None. Any other `rule`: that code."""
    del test_outcomes  # the rule reads it (auto_rule.precheck); kept so callers stay the same
    if policy != AUTO:
        return None
    if rule is None:
        return REASON
    return None if rule == auto_rule.PASSED else rule


def decide(policy: str, test_outcomes: str | None, rule: str | None = None) -> str:
    """The route to record: `auto` only when the policy is exactly `auto` and `reason` gives none (only a run that
    passed the off-by-default rule); `approve_first` for everything else, including a value that is neither, so an
    unexpected value fails closed."""
    return AUTO if policy == AUTO and reason(policy, test_outcomes, rule) is None else APPROVE_FIRST


def notice(why: str) -> str:
    """The proposal's sentence for a `reason` code."""
    return NOTICE if why == REASON else RULE_NOTICE.format(why=why)

"""Comparing npm reports (verification.npm_compare): runner-made entries only have to stop failing."""

from ddra.verification import outcomes
from ddra.verification.npm_compare import compare
from ddra.verification.npm_report import RUNNER_MADE

HOOK = RUNNER_MADE + 'a.js::d \u203a "before all" hook for "t"'
FILE = RUNNER_MADE + "b.js"


def test_a_runner_error_that_is_gone_is_fixed() -> None:
    base = {"a.js::d \u203a t": "passed", "b.js::u": "passed"}
    head = {HOOK: "error", FILE: "collect_error"}
    assert compare(base, head, base) == []
    assert "target_test_not_passing" in dict(outcomes.compare(base, head, base))  # the Python rule alone


def test_a_runner_error_that_stops_failing_is_fixed() -> None:
    base = {"a.js::t": "passed", FILE: "skipped"}
    assert compare(base, {"a.js::t": "passed", FILE: "error"}, base) == []


def test_a_runner_error_still_failing_blocks() -> None:
    base = {"a.js::t": "passed"}
    head = {"a.js::t": "passed", HOOK: "error"}
    patched = {"a.js::t": "passed", HOOK: "collect_error"}
    assert compare(base | {HOOK: "error"}, head, patched) == [
        ("target_test_not_passing", f"runner error on head, still failing on head + patch: {HOOK}")
    ]


def test_a_new_runner_error_on_head_and_patch_is_a_regression() -> None:
    base = {"a.js::t": "passed"}
    assert compare(base, base, base | {FILE: "error"}) == [
        ("test_outcome_regressed", f"runner error on head + patch, not on base: {FILE}")
    ]
    lost = compare(base, base, {"a.js::u": "passed", FILE: "error"})
    assert lost[0] == (
        "test_outcome_regressed",
        f"passed on base, not on head + patch: a.js::t; runner error on head + patch, not on base: {FILE}",
    )
    assert compare(base | {FILE: "error"}, base, base | {FILE: "error"}) == []  # already on base


def test_tests_keep_the_python_rules() -> None:
    base = {"a.js::t": "passed", "a.js::u": "passed"}
    head = {"a.js::t": "passed", "a.js::u": "failed"}
    patched = {"a.js::t": "failed", HOOK: "error"}
    reasons = dict(compare(base, head, patched))
    assert set(reasons) == {"test_outcome_regressed", "target_test_not_passing", "test_count_reduced"}
    assert HOOK not in reasons["target_test_not_passing"]


def test_runner_made_entries_are_not_counted_as_tests() -> None:
    base = {"a.js::t": "passed", HOOK: "error"}
    assert compare(base, base, {"a.js::t": "passed"}) == []  # one test on base, one on head + patch


def test_a_missing_report_on_head_or_head_plus_patch_is_its_own_warning_code() -> None:
    assert compare({}, None, {}) == [("npm_report_missing", "no test report of ours for head; base had one")]
    assert compare({}, {}, None) == [("npm_report_missing", "no test report of ours for head + patch; base had one")]


def test_no_report_on_base_falls_back_to_the_old_check() -> None:
    """Our reporter gives no report for this repo (outcomes.NO_BASE_REPORT): no per-test finding at all, as before
    the npm check. The base tree is not the agent's to change."""
    assert compare(None, {}, {}) == []
    assert compare(None, None, None) == []


def test_one_finding_per_reason() -> None:
    """A lost target and a runner error still there are one target_test_not_passing finding, not two."""
    head = {"a.js::t": "error", HOOK: "error"}
    problems = compare({}, head, {HOOK: "error"})
    assert [r for r, _ in problems].count("target_test_not_passing") == 1
    detail = dict(problems)["target_test_not_passing"]
    assert "a.js::t" in detail
    assert HOOK in detail

"""The routing table: which finding is a proposal warning under approve_first, and which stops the run. Every
policy blocks on all of them under `auto`. A new reason code blocks unless it is added here on purpose."""

import pytest

from ddra.security.reasons import Reason
from ddra.verification.outcomes import CHECKED, NO_BASE_TESTS, SCRIPT_RUNNER
from ddra.verification.warnings import WARN_UNDER_APPROVE_FIRST, WARN_WHEN_OUTCOMES_CLEAN, split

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


# Declared removals and the text rules that warn only next to a clean per-test check (npm-outcomes-design.md 5, 6)

CLEAN_ONLY = {Reason.TEST_SKIP_ADDED, Reason.TEST_FILE_DELETED, Reason.PROCESS_EXIT_ADDED}
# Section 6's "stay blocking" list: what a passing test cannot show. None of these may ever warn.
STAY_BLOCKING = {
    Reason.ASSERTION_WEAKENED,
    Reason.ASSERTIONS_REDUCED,
    Reason.TRIVIAL_ASSERTION_ADDED,
    Reason.EARLY_RETURN_ADDED,
    Reason.EMPTY_CATCH_ADDED,
    Reason.SUPPRESSION_ADDED,
    Reason.ANY_TYPE_ADDED,
    Reason.EGRESS_ADDED,
    Reason.PROTECTED_PATH,
    Reason.OUT_OF_SCOPE_EDIT,
    Reason.PATCH_TOO_LARGE,
    Reason.DIFF_TRUNCATED,
    Reason.LONG_LINE,
    Reason.PATCH_BYTES_TOO_LARGE,
    Reason.HIDDEN_CHARS,
    Reason.LOCKFILE_MALFORMED,
    Reason.LOCKFILE_UNSUPPORTED,
    Reason.NON_REGISTRY_RESOLVED,
    Reason.INSTALL_SCRIPT,
    Reason.MISSING_INTEGRITY,
    Reason.SCRIPTS_CHANGED,
    Reason.NPMRC_CHANGED,
    Reason.YARNRC_CHANGED,
    Reason.PROTECTED_EDIT_ATTEMPTED,
    Reason.SENSITIVE_PACKAGE_MAJOR,
}
OUTCOME_CODES = ["test_report_missing", "test_runner_tampered", "test_outcome_regressed", "target_test_not_passing",
                 "test_count_reduced", "test_removed_declared"]  # fmt: skip
EVERY = [str(r) for r in Reason]
WHERE = [{"code": c, "path": "p", "lines": []} for c in EVERY]


def test_the_conditional_table() -> None:
    assert {str(r) for r in CLEAN_ONLY} == WARN_WHEN_OUTCOMES_CLEAN
    assert not WARN_WHEN_OUTCOMES_CLEAN & WARN_UNDER_APPROVE_FIRST


def test_clean_per_test_check_turns_exactly_the_three_into_warnings() -> None:
    blocking, warned = split(EVERY, WHERE, "approve_first", CHECKED, [])
    assert set(blocking) == set(EVERY) - {str(r) for r in WARN | CLEAN_ONLY}
    assert {w["code"] for w in warned} == {str(r) for r in WARN | CLEAN_ONLY}
    assert {str(r) for r in STAY_BLOCKING} <= set(blocking)  # the stay-blocking list is unchanged


@pytest.mark.parametrize(
    ("status", "codes"),
    [
        (CHECKED, ["test_outcome_regressed"]),  # compare not clean
        (CHECKED, ["test_removed_declared"]),  # a declared removal is a finding too
        (CHECKED, None),  # no per-test comparison at all
        (SCRIPT_RUNNER, []),
        (NO_BASE_TESTS, []),
        (None, []),  # a round recorded before these routes
    ],
)
def test_otherwise_the_three_block_as_before(status: str | None, codes: list[str] | None) -> None:
    blocking, warned = split(EVERY, WHERE, "approve_first", status, codes)
    assert {str(r) for r in CLEAN_ONLY | STAY_BLOCKING} <= set(blocking)
    assert {w["code"] for w in warned} <= {str(r) for r in WARN} | {"test_removed_declared"}


@pytest.mark.parametrize("codes", [[], OUTCOME_CODES])
def test_auto_blocks_on_everything(codes: list[str]) -> None:
    assert split(EVERY, WHERE, "auto", CHECKED, codes) == ([*EVERY, *codes], [])


def test_a_declared_removal_warns_under_approve_first_and_every_other_outcome_code_blocks() -> None:
    shown = [{"code": "test_removed_declared", "path": "t::a", "lines": [], "reason": "r"}]
    blocking, warned = split([], shown, "approve_first", CHECKED, OUTCOME_CODES)
    assert blocking == OUTCOME_CODES[:-1]
    assert warned == shown
    assert split([], shown, "approve_first", CHECKED, ["test_removed_declared"]) == ([], shown)


def test_a_warned_code_with_no_place_still_shows_its_headline() -> None:
    assert split(["test_file_deleted"], [], "approve_first", CHECKED, []) == (
        [],
        [{"code": "test_file_deleted", "path": "", "lines": []}],
    )


def test_unknown_declarations_are_notes_never_findings() -> None:
    note = {"code": "declared_test_unknown", "path": "t::x", "lines": []}
    assert split([], [note], "approve_first", CHECKED, []) == ([], [note])
    assert split([], [note], "auto", CHECKED, []) == ([], [])


def test_a_patch_that_edits_only_tests_is_a_note_that_never_blocks() -> None:
    note = {"code": "patch_edits_only_tests", "path": "test/a.test.js", "lines": []}
    assert note["code"] not in EVERY  # not a gate finding: a new Reason would block by default
    assert split([], [note], "approve_first") == ([], [note])
    assert split([], [note], "auto") == ([], [])
    blocking, warned = split(["expected_value_changed", "any_type_added"], [note], "approve_first")
    assert blocking == ["any_type_added"]
    assert warned[-1] == note

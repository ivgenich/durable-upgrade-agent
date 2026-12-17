"""The evidence card: one state per check, built only from recorded step outputs, never repository text."""

from typing import Any

import pytest

from ddra.approval import evidence_card, proposal
from ddra.approval.evidence_card_text import NOTE, TITLE, lines
from ddra.verification.outcomes import (
    CHECKED,
    INTACT,
    NO_BASE_REPORT,
    NO_BASE_TESTS,
    NOTICES,
    SCRIPT_RUNNER,
    TAMPERED,
)

SHA = "ab" * 32
HEAD = "0123456789abcdef0123456789abcdef01234567"


def _run(exit_code: int, duration: float = 1.25, **extra: Any) -> dict[str, Any]:
    return {"exit_code": exit_code, "duration_s": duration, "timed_out": False, "install_failed": False} | extra


def _outcomes(passed: int, failed: int = 0, runner: str | None = INTACT) -> dict[str, str]:
    tests = {f"t{i}": "passed" for i in range(passed)} | {f"f{i}": "failed" for i in range(failed)}
    return tests | ({"ddra:runner": runner} if runner else {})


def _case(classification: str) -> dict[str, Any]:
    return {"source": {"version": "3.0.0", "line": 2, "breaking": False, "call": "slugify('<b>x</b>|y')"},
            "classification": classification, "reason": "r"}  # fmt: skip


EDGE_PASSED = {"state": "PASSED", "reason": "2 edge inputs", "notes_findings": {}, "cases": [_case("PASS")] * 2}


def _card(**over: Any) -> list[dict[str, str]]:
    args: dict[str, Any] = {
        "base": _run(0, outcomes=_outcomes(5)),
        "head": _run(1, outcomes=_outcomes(4, 1)),
        "patched": _run(0, 2.5, outcomes=_outcomes(5)),
        "gate_findings": [],
        "outcome_status": CHECKED,
        "outcome_codes": [],
        "warned": set(),
        "pr_head": HEAD,
        "edge": EDGE_PASSED,
    }
    return evidence_card.build(**(args | over))


def _by_check(card: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {r["check"]: r for r in card}


def test_a_clean_run_shows_every_repair_check_passed_and_publishing_not_run() -> None:
    card = _card()
    repair = [r for r in card if r["group"] == evidence_card.REPAIR]
    publishing = [r for r in card if r["group"] == evidence_card.PUBLISHING]
    assert {r["state"] for r in repair} == {"PASSED"}
    assert [r["state"] for r in publishing] == ["PASSED", "NOT RUN", "NOT RUN", "NOT RUN"]
    rows = _by_check(card)
    assert rows["Tests pass on the base branch"]["detail"] == "exit code 0, 1.2 s"
    assert rows["Tests fail on the PR head (something to fix)"]["detail"] == "exit code 1, 1.2 s"
    assert rows["Tests pass on the PR head with the patch"]["detail"] == "exit code 0, 2.5 s"


def test_test_counts_come_from_the_recorded_reports() -> None:
    card = _card(base=_run(0, outcomes=_outcomes(7)), patched=_run(0, outcomes=_outcomes(8, 1)))
    detail = _by_check(card)["Each test's result compared on base, head and head + patch"]["detail"]
    assert detail == "7 tests on base (7 passed), 9 on head + patch (8 passed)"  # the runner entry is not a test


def test_no_per_test_report_is_not_run_with_the_runs_own_notice() -> None:
    card = _card(outcome_status=SCRIPT_RUNNER, outcome_codes=None, patched=_run(0))
    rows = _by_check(card)
    per_test = rows["Each test's result compared on base, head and head + patch"]
    assert (per_test["state"], per_test["detail"]) == ("NOT RUN", NOTICES[SCRIPT_RUNNER])
    assert rows["Test runner unchanged on head + patch"]["state"] == "NOT RUN"


def test_a_partial_per_test_check_is_inconclusive() -> None:
    card = _card(outcome_status=NO_BASE_TESTS, base=_run(0, outcomes=_outcomes(0)))
    row = _by_check(card)["Each test's result compared on base, head and head + patch"]
    assert row["state"] == "INCONCLUSIVE"
    assert NOTICES[NO_BASE_TESTS] in row["detail"]


def test_findings_are_failed_and_marked_when_shown_as_a_warning() -> None:
    card = _card(
        gate_findings=["expected_value_changed", "expected_value_changed"],
        outcome_codes=["test_removed_declared"],
        warned={"expected_value_changed", "test_removed_declared"},
    )
    rows = _by_check(card)
    gates = rows["Patch integrity, scope and risk rules"]
    assert gates["state"] == "FAILED"
    assert gates["detail"] == "1 findings: `expected_value_changed` (warning above)"
    per_test = rows["Each test's result compared on base, head and head + patch"]
    assert (per_test["state"], per_test["detail"]) == ("FAILED", "`test_removed_declared` (warning above)")


def test_a_code_that_is_not_ours_is_left_out() -> None:
    card = _card(gate_findings=["ok_code", "x`|<img src=x>"])
    detail = _by_check(card)["Patch integrity, scope and risk rules"]["detail"]
    assert "img" not in detail
    assert "`ok_code`" in detail


def test_a_timeout_is_inconclusive_never_a_pass() -> None:
    card = _card(patched=_run(0, 600.0, timed_out=True))
    row = _by_check(card)["Tests pass on the PR head with the patch"]
    assert (row["state"], row["detail"]) == ("INCONCLUSIVE", "timed out after 600.0 s")


def test_a_failed_install_is_inconclusive_never_a_pass() -> None:
    card = _card(head=_run(2, 0.0, install_failed=True))
    row = _by_check(card)["Tests fail on the PR head (something to fix)"]
    assert (row["state"], row["detail"]) == ("INCONCLUSIVE", "tests did not run: install failed (exit code 2)")


@pytest.mark.parametrize("status", [NO_BASE_REPORT, CHECKED])
def test_no_base_report_means_the_per_test_check_did_not_run(status: str) -> None:
    """npm_compare returns no code when base has no report: nothing was compared, so it is not a pass."""
    card = _card(outcome_status=status, base=_run(0), outcome_codes=[])
    row = _by_check(card)["Each test's result compared on base, head and head + patch"]
    assert (row["state"], row["detail"]) == ("NOT RUN", NOTICES[NO_BASE_REPORT])


def test_a_changed_runner_never_shows_the_repos_file_names() -> None:
    changed = f"{TAMPERED}: conftest.py <b>evil</b>"
    card = _card(patched=_run(0, outcomes=_outcomes(5, runner=changed)))
    row = _by_check(card)["Test runner unchanged on head + patch"]
    assert row["state"] == "FAILED"
    assert "evil" not in row["detail"]
    same = _card(
        base=_run(0, outcomes=_outcomes(5, runner=changed)), patched=_run(0, outcomes=_outcomes(5, runner=changed))
    )
    assert _by_check(same)["Test runner unchanged on head + patch"]["state"] == "INCONCLUSIVE"


def test_a_runner_changed_differently_from_base_fails() -> None:
    """As outcomes.compare: only a patched verdict equal to base's is let through."""
    base = _run(0, outcomes=_outcomes(5, runner=f"{TAMPERED}: conftest.py"))
    patched = _run(0, outcomes=_outcomes(5, runner=f"{TAMPERED}: conftest.py, pytest.ini"))
    assert _by_check(_card(base=base, patched=patched))["Test runner unchanged on head + patch"]["state"] == "FAILED"


def test_the_head_row_names_the_head_read_before_the_proposal() -> None:
    """The workflow posts no proposal when the head moved, so the row has no FAILED branch to reach."""
    row = _by_check(_card(pr_head="f" * 40))["PR open and its head unchanged since the run started"]
    assert (row["state"], row["detail"]) == ("PASSED", f"head `{'f' * 12}`, read again before this comment")


def test_the_card_sits_above_the_diff_with_its_note() -> None:
    body = proposal.render("r1", SHA, "diff --git a/x b/x\n", card=_card())
    assert body.index("/ddra approve") < body.index(TITLE) < body.index("#### Patch")
    assert NOTE in body
    assert "| Repair verification | State | Detail |" in body
    assert "| Publishing safety | State | Detail |" in body
    assert "| Tests pass on the base branch | **PASSED** | exit code 0, 1.2 s |" in body.splitlines()


def test_no_card_no_section() -> None:
    assert TITLE not in proposal.render("r1", SHA, "d\n")
    assert lines([]) == []


def test_a_pipe_or_newline_cannot_break_the_table() -> None:
    [row] = [
        x
        for x in lines([{"group": "repair", "check": "a|b\nc", "state": "PASSED", "detail": "d"}])
        if x.startswith("| a")
    ]
    assert row == "| a\\|b c | **PASSED** | d |"


def test_no_confidence_figure_on_the_card() -> None:
    text = "\n".join(lines(_card()))
    assert "%" not in text
    assert "not a probability" in text


def _edge_row(edge: dict[str, Any] | None) -> dict[str, str]:
    return _by_check(_card(edge=edge))[evidence_card.EDGE_CHECK]


def test_the_edge_inputs_row_counts_the_recorded_cases_and_never_shows_a_call() -> None:
    passed = _edge_row(EDGE_PASSED)
    assert (passed["group"], passed["state"]) == (evidence_card.REPAIR, "PASSED")
    assert passed["detail"] == f"2 inputs: 2 PASS; {evidence_card.EDGE_CAVEAT}"
    mixed = [_case("FAIL"), _case("INCONCLUSIVE"), _case("PASS")]
    failed = _edge_row({**EDGE_PASSED, "state": "FAILED", "cases": mixed})
    assert failed["state"] == "FAILED"
    assert failed["detail"] == f"3 inputs: 1 FAIL, 1 INCONCLUSIVE, 1 PASS; {evidence_card.EDGE_CAVEAT}"
    assert "slugify" not in "\n".join(lines(_card(edge={**EDGE_PASSED, "state": "FAILED"})))


@pytest.mark.parametrize(
    ("edge", "state", "detail"),
    [
        (None, "NOT RUN", "not run for this run"),
        ({"state": "NOT RUN", "reason": "the package ships no release notes", "cases": []}, "NOT RUN",
         "the package ships no release notes"),
        ({"state": "INCONCLUSIVE", "reason": "the gate stopped with an error (SandboxInfraError)", "cases": []},
         "INCONCLUSIVE", "the gate stopped with an error (SandboxInfraError)"),
        ({"state": "maybe", "reason": "", "cases": []}, "INCONCLUSIVE", "no reason recorded"),
    ],
)  # fmt: skip
def test_the_edge_inputs_row_without_cases_gives_the_recorded_reason(
    edge: dict[str, Any] | None, state: str, detail: str
) -> None:
    row = _edge_row(edge)
    assert (row["state"], row["detail"]) == (state, detail)


def test_the_edge_inputs_row_says_when_other_bumps_were_not_checked() -> None:
    rows = _by_check(_card(other_bumps=2))
    assert "2 other bumped packages in this PR not checked" in rows[evidence_card.EDGE_CHECK]["detail"]
    assert "other bumped" not in _by_check(_card())[evidence_card.EDGE_CHECK]["detail"]

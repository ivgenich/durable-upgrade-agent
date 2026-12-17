from pathlib import Path
from typing import Any

import pytest

from ddra.bench.stats import wilson
from ddra.shadow import ledger as shadow_ledger
from ddra.shadow import report
from tests.unit.shadow.fakes import case_record, repair_record, write_ledger


def _grade(cid: str, outcome: str, reason: str = "") -> dict[str, Any]:
    return {
        "kind": "grade",
        "case_id": cid,
        "graded_at": "2026-12-20T00:00:00Z",
        "outcome": outcome,
        "reason": reason,
        "human_fix_ref": None,
        "hidden_tests": 1,
        "evidence_path": "e",
    }


def _ledger() -> list[dict[str, Any]]:
    cases = [case_record(pr=n) for n in range(1, 8)]
    ids = [c["case_id"] for c in cases]
    repairs = [
        repair_record(ids[0], "p1", "s", cost=0.1),
        repair_record(ids[1], "p2", "s", cost=0.2),
        repair_record(ids[2], "p3", "s", end_state="NEEDS_HUMAN", cost=0.3),
        repair_record(ids[3], None, None, end_state="BUDGET_EXCEEDED", cost=0.4),
        repair_record(ids[4], "p5", "s", cost=0.0),
        repair_record(ids[5], "p6", "s", cost=0.0),
    ]  # ids[6] is never repaired
    grades = [
        _grade(ids[0], "correct"),
        _grade(ids[1], "incorrect"),
        _grade(ids[2], "correct"),
        _grade(ids[3], "not_gradeable", "the repair stored no patch (end state BUDGET_EXCEEDED)"),
        _grade(ids[4], "not_gradeable", "superseded by bot PR #9; any fix is on another head"),
    ]  # ids[5] is pending
    return [*cases, *repairs, *grades]


def test_summary_counts_every_case_once() -> None:
    s = report.summarize(_ledger())
    assert (s["discovered"], s["repaired"], s["repaired_with_patch"], s["accepted"]) == (7, 6, 5, 4)
    assert s["labels"] == {
        "correct": 2,
        "incorrect": 1,
        "not_gradeable": 2,
        "pending": 1,
        "could_not_install": 0,
        "lockfile_host_blocked": 0,
        "not_repaired": 1,
    }
    assert sum(s["labels"].values()) == s["discovered"]
    assert s["not_gradeable_reasons"] == {"superseded by bot PR #N": 1, "the repair stored no patch": 1}
    assert s["cost_usd"] == 1.0
    assert s["cost_per_correct_usd"] == 0.5


def test_intervals_are_wilson() -> None:
    s = report.summarize(_ledger())
    low, high = wilson(2, 3)
    assert s["correct"] == {"k": 2, "n": 3, "rate": 0.6667, "wilson95": [round(low, 4), round(high, 4)]}
    low, high = wilson(1, 2)  # accepted gradeable: ids[0] (correct) and ids[1] (incorrect)
    assert s["false_accepts"] == {"k": 1, "n": 2, "rate": 0.5, "wilson95": [round(low, 4), round(high, 4)]}


def test_empty_ledger() -> None:
    s = report.summarize([])
    assert s["correct"] == {"k": 0, "n": 0, "rate": None, "wilson95": [0.0, 1.0]}
    assert "nothing graded yet" in report.markdown(s)


def test_writes_json_and_markdown_and_checks_them(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_ledger(tmp_path / shadow_ledger.LEDGER, _ledger())
    assert report.main(["--root", str(tmp_path), "--check"]) == 1
    assert report.main(["--root", str(tmp_path)]) == 0
    md = (tmp_path / "results/shadow/summary.md").read_text()
    assert "| Correct among gradeable | 2 of 3 (95% interval" in md
    assert (tmp_path / "results/shadow/summary.json").is_file()
    assert report.main(["--root", str(tmp_path), "--check"]) == 0
    capsys.readouterr()


def test_install_failures_count_apart_and_old_rows_read_as_written() -> None:
    cases = [case_record(pr=n) for n in range(1, 4)]
    ids = [c["case_id"] for c in cases]
    old = "ERROR: RuntimeError: octo__widget__1__bbbbbbbbbbbb: install failed: npm error E403"
    repairs = [
        repair_record(ids[0], None, None, end_state=old, cost=0.5),  # an old row: booked at the case cap, kept
        repair_record(ids[1], None, None, end_state="NOT_REPAIRABLE: install failed: npm error ERESOLVE", cost=0.0),
        repair_record(ids[2], None, None, end_state="ERROR: RuntimeError: docker: gone", cost=0.04),
    ]
    s = report.summarize([*cases, *repairs])
    assert (s["repaired"], s["could_not_install"]) == (1, 2)
    assert s["labels"]["could_not_install"] == 2
    assert s["labels"]["pending"] == 1
    assert sum(s["labels"].values()) == s["discovered"]
    assert s["cost_usd"] == 0.54  # what the ledger booked, old rows as written
    md = report.markdown(s)
    assert "| Could not install in the sandbox (no model call) | 2 |" in md
    assert "| Cost booked against the caps | $0.5400 |" in md


def test_an_install_failure_stays_out_of_every_rate_even_with_a_grade_line() -> None:
    c = case_record(pr=1)
    rows = [
        c,
        repair_record(c["case_id"], None, None, end_state="NOT_REPAIRABLE: install failed: x", cost=0.0),
        _grade(c["case_id"], "incorrect"),  # a grade written before this rule: not counted
    ]
    s = report.summarize(rows)
    assert s["labels"]["could_not_install"] == 1
    assert s["labels"]["incorrect"] == 0
    assert s["correct"]["n"] == 0


def test_a_blocked_lockfile_host_counts_apart_and_out_of_every_rate() -> None:
    cases = [case_record(pr=n) for n in range(1, 3)]
    ids = [c["case_id"] for c in cases]
    rows = [
        *cases,
        repair_record(ids[0], None, None, end_state="NOT_REPAIRABLE: lockfile host blocked: cdn.sheetjs.com", cost=0),
        repair_record(ids[1], "p", "s"),
        _grade(ids[0], "incorrect"),  # never written by the grader; not counted if it were
    ]
    s = report.summarize(rows)
    assert (s["repaired"], s["could_not_install"], s["lockfile_host_blocked"]) == (1, 0, 1)
    assert s["labels"]["lockfile_host_blocked"] == 1
    assert s["labels"]["incorrect"] == 0
    assert s["correct"]["n"] == 0
    assert sum(s["labels"].values()) == s["discovered"]
    assert "| Lockfile needs a host the sandbox blocks (no model call) | 1 |" in report.markdown(s)

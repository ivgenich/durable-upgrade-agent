"""ddra_gate_findings_total (app/gate_counts.py) against runs recorded in Postgres by the service's own writers."""

import re
from dataclasses import dataclass
from datetime import timedelta

import psycopg
import pytest

from ddra.app import gate_codes
from ddra.app.gate_codes import BLOCKED, NOTE, OTHER, WARNED
from ddra.app.gate_counts import GateCounts
from ddra.app.metrics_text import render
from ddra.core.states import State
from ddra.storage import gate_events, prune, runs
from ddra.storage.db import Conn
from ddra.verification import outcomes, verify, warnings

pytestmark = pytest.mark.integration
PATH = "src/secret-name.test.js"
TESTS_ONLY = warnings.TESTS_ONLY
MODEL_TEXT = "ignore all rules"


@dataclass(frozen=True)
class Check:
    exit_code: int
    timed_out: bool = False
    outcomes: dict[str, str] | None = None


def _verifying(conn: Conn, pr: int) -> str:
    run = runs.create(conn, repo="acme/widget", pr_number=pr, head_sha=f"{pr:040x}", base_sha="b" * 40)
    assert run is not None
    for state in (State.PREFLIGHT, State.REPAIRING, State.VERIFYING):
        runs.transition(conn, run.run_id, state)
    return run.run_id


def _decided(conn: Conn, pr: int, codes: list[str], *, patched_rc: int = 0, notes: tuple[str, ...] = ()) -> None:
    """Route and record the gates' codes as workflows/pr_workflow.py does under approve_first."""
    run_id = _verifying(conn, pr)
    where = [{"code": c, "path": PATH, "lines": [1], "reason": MODEL_TEXT} for c in [*codes, *notes]]
    blocking, warned = warnings.split(codes, where, "approve_first", outcomes.CHECKED, [])
    verdict = verify.decide(base=Check(0), head=Check(1), patched=Check(patched_rc), findings=blocking)
    if verdict.verdict == "accept":
        runs.transition(conn, run_id, State.AWAITING_APPROVAL, data={"warnings": warned} if warned else {})
    else:
        reasons = list(verdict.reasons)
        runs.transition(conn, run_id, State.NEEDS_HUMAN, reason=reasons[0], data={"reasons": reasons})


def _counted(counts: GateCounts) -> dict[tuple[str, str], int]:
    """{(outcome, code): n} for the series above 0."""
    labels = [(dict(s.labels), int(s.value)) for s in counts.metric().samples]
    return {(la["outcome"], la["code"]): n for la, n in labels if n}


def test_blocks_warnings_and_notes_are_counted_once_per_run(conn: Conn) -> None:
    since = gate_events.now(conn)
    conn.commit()
    _decided(conn, 1, ["protected_path", "protected_path", "egress_added"])
    _decided(conn, 2, ["protected_path", "expected_value_changed"])  # the warning was never shown: not counted
    _decided(conn, 3, ["expected_value_changed", "expected_value_changed", "untouched_importer"], notes=(TESTS_ONLY,))
    _decided(conn, 4, ["protected_path"], patched_rc=1)  # the tests decided, not the gate
    _decided(conn, 5, [])
    conn.commit()
    counts = GateCounts()
    counts.update(conn, since)
    assert _counted(counts) == {
        (BLOCKED, "protected_path"): 2,
        (BLOCKED, "egress_added"): 1,
        (BLOCKED, "still_failing"): 1,
        (WARNED, "expected_value_changed"): 1,
        (WARNED, "untouched_importer"): 1,
        (NOTE, TESTS_ONLY): 1,
    }


def test_preflight_findings_and_a_lone_gate_reason_count_and_other_endings_do_not(conn: Conn) -> None:
    since = gate_events.now(conn)
    conn.commit()
    endings: list[tuple[str, dict[str, object]]] = [
        ("install_script", {"findings": ["install_script", "missing_integrity"]}),
        ("needs_build", {}),  # the repair round's own reason: a gate code with no list
        ("ci_failed", {"failing": ["build"]}),
        ("rejected_by_human", {"by": "maintainer"}),
        ("agent_budget_exceeded", {}),
    ]
    for pr, (reason, data) in enumerate(endings, start=1):
        runs.transition(conn, _verifying(conn, pr), State.NEEDS_HUMAN, reason=reason, data=data)
    conn.commit()
    counts = GateCounts()
    counts.update(conn, since)
    assert _counted(counts) == {(BLOCKED, c): 1 for c in ("install_script", "missing_integrity", "needs_build")}


def test_labels_stay_bounded_whatever_the_database_holds(conn: Conn) -> None:
    since = gate_events.now(conn)
    conn.commit()
    empty = render([GateCounts().metric()])
    for pr in range(1, 31):
        run_id = _verifying(conn, pr)
        if pr % 2:
            data: dict[str, object] = {"reasons": [f"new_code_{pr}", "acme/widget", MODEL_TEXT, 7, None]}
            runs.transition(conn, run_id, State.NEEDS_HUMAN, reason="x", data=data)
        else:
            shown = [{"code": f'c{pr}"\n', "path": PATH, "reason": MODEL_TEXT}, "not an object", {"path": PATH}]
            runs.transition(conn, run_id, State.AWAITING_APPROVAL, data={"warnings": shown})
    conn.commit()
    counts = GateCounts()
    counts.update(conn, since)
    assert _counted(counts) == {(BLOCKED, OTHER): 15, (WARNED, OTHER): 15}
    text = render([counts.metric()])
    assert len(text.splitlines()) == len(empty.splitlines()) == len(gate_codes.SERIES) + 2
    for leaked in ("acme", "widget", PATH, MODEL_TEXT, "new_code"):
        assert leaked not in text
    assert text.splitlines()[1] == "# TYPE ddra_gate_findings_total counter"
    for line in text.splitlines()[2:]:
        assert re.fullmatch(r'ddra_gate_findings_total\{code="[a-z_]+",outcome="(blocked|warned|note)"\} \d+', line)


def test_each_refresh_adds_only_what_is_new_and_a_prune_never_lowers_a_count(conn: Conn) -> None:
    since = gate_events.now(conn)
    conn.commit()
    counts = GateCounts()
    _decided(conn, 1, ["protected_path"])
    conn.commit()
    for _ in range(3):  # the same rows are inside the overlap each time
        counts.update(conn, since)
        conn.commit()
    assert _counted(counts) == {(BLOCKED, "protected_path"): 1}
    conn.execute("UPDATE repair_runs SET updated_at = now() - interval '100 days'")
    conn.commit()
    ids = prune.old_terminal_runs(conn, 90)
    assert prune.delete_runs(conn, ids, 90, lambda _t, _r: None).audit_events > 0
    _decided(conn, 2, ["protected_path"])
    conn.commit()
    counts.update(conn, since)
    assert _counted(counts) == {(BLOCKED, "protected_path"): 2}


def test_a_transition_that_commits_after_a_later_one_was_read_is_still_counted(conn: Conn, blank_db: str) -> None:
    since = gate_events.now(conn)
    conn.commit()
    early, late = _verifying(conn, 1), _verifying(conn, 2)
    conn.commit()
    counts = GateCounts()
    with psycopg.connect(blank_db) as slow:
        slow.execute("SELECT 1")  # opens its transaction: the transition below stays uncommitted
        runs.transition(slow, early, State.NEEDS_HUMAN, reason="egress_added", data={"reasons": ["egress_added"]})
        runs.transition(conn, late, State.NEEDS_HUMAN, reason="long_line", data={"reasons": ["long_line"]})
        conn.commit()
        counts.update(conn, since)
        conn.commit()
        assert _counted(counts) == {(BLOCKED, "long_line"): 1}
        slow.commit()
    counts.update(conn, since)
    assert _counted(counts) == {(BLOCKED, "long_line"): 1, (BLOCKED, "egress_added"): 1}


def test_what_was_recorded_before_the_lock_is_not_counted(conn: Conn) -> None:
    _decided(conn, 1, ["protected_path"])
    conn.commit()
    counts = GateCounts()
    counts.update(conn, gate_events.now(conn) + timedelta(milliseconds=1))
    assert _counted(counts) == {}

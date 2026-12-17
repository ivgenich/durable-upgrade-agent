"""The matrix's pass rules on recorded and hand-built records: each rule passes its expected outcome and names
the check that fails otherwise."""

from typing import Any

from scripts.live_e2e import rules_hold, rules_push, verdicts
from scripts.live_e2e.scenarios import SCENARIOS
from tests.unit.live_e2e.records import (
    BOT,
    COMMIT,
    CONFIRMED,
    HEAD,
    RUN,
    move,
    proposal,
    record,
    recorded,
    req,
    snap,
)


def failed(checks: dict[str, bool]) -> list[str]:
    return [k for k, ok in checks.items() if not ok]


# --- 10: the recorded live check (three service processes, one commit write in phase 2) ---


def test_kill_rule_on_the_recorded_live_check() -> None:
    rec = recorded()
    rec["events"] = {"kill1": {"exit": 137}, "kill2": {"exit": 137}}
    # Recorded while CI still ran (AWAITING_CI): every other check holds on the real data.
    assert failed(rules_push.killed_twice(rec, BOT)) == ["run is AWAITING_REVIEW"]


def test_kill_rule_names_a_second_commit_write() -> None:
    rec = recorded()
    rec["events"] = {"kill1": {"exit": 137}, "kill2": {"exit": 137}}
    rec["requests"].append({**COMMIT, "phase": "10:3"})
    assert "no commit mutation in phase 3" in failed(rules_push.killed_twice(rec, BOT))
    assert "one commit mutation in the request log" in failed(rules_push.killed_twice(rec, BOT))


def test_kill_rule_names_a_missing_kill() -> None:
    rec = recorded()
    rec["events"] = {"kill1": {"exit": 0}, "kill2": {"exit": 137}}
    assert "phase 1 stopped at its failpoint (137)" in failed(rules_push.killed_twice(rec, BOT))


# --- 1 and 2 ---


def _green(**over: Any) -> dict[str, Any]:
    s = snap(
        state="AWAITING_REVIEW",
        app_commits=1,
        ledger=CONFIRMED,
        head="c0",
        checks=[{"name": "test", "status": "completed", "conclusion": "success"}],
    )
    s.update(over)
    return record(s, requests=[COMMIT], approve={"comment_id": 7})


def test_approved_and_green_passes() -> None:
    assert failed(rules_push.approved_and_green(_green(), BOT)) == []


def test_approved_and_green_names_a_red_check() -> None:
    rec = _green(checks_on_head=[{"name": "lint", "status": "completed", "conclusion": "failure"}])
    assert failed(rules_push.approved_and_green(rec, BOT)) == ["every check on our commit is success"]


# --- 9 ---


def test_ci_red_passes_and_needs_the_lint_name() -> None:
    s = snap(state="NEEDS_HUMAN", reason="ci_failed", app_commits=1, ledger=CONFIRMED)
    s["audit"] = [move("NEEDS_HUMAN", reason="ci_failed", failing=["lint"])]
    assert failed(rules_push.ci_red(record(s, requests=[COMMIT], hold={"seconds": 180}), BOT)) == []
    s["audit"] = [move("NEEDS_HUMAN", reason="ci_failed", failing=["test"])]
    assert failed(rules_push.ci_red(record(s, requests=[COMMIT], hold={"seconds": 180}), BOT)) == [
        "the failing checks name lint"
    ]


# --- 11 ---


def _auto(a_proposal: bool = False, a_approval: bool = False) -> dict[str, Any]:
    b = snap(audit=[move("AWAITING_APPROVAL", policy_route="auto_rule_patch_edits_tests")])
    run_a = f"ddra:v1:ivgenich/ddra-scratch-pytest:2:{'e' * 40}"
    comments = [proposal()] + ([proposal(run_a, 101)] if a_proposal else [])
    a = snap(
        state="AWAITING_REVIEW",
        app_commits=1,
        ledger=CONFIRMED,
        comments=comments,
        runs=[{"run_id": run_a, "state": "AWAITING_REVIEW", "reason": None, "terminal": False}],
        audit=[move("PUBLISHING", run_a), move("AWAITING_CI", run_a)],
    )
    part_a = record(a, requests=[COMMIT], **({"approve": {"comment_id": 1}} if a_approval else {}))
    return {"pr_number": 2, "parts": {"b": record(b), "a": part_a}}


def test_auto_rule_passes() -> None:
    assert failed(rules_push.auto_rule(_auto(), BOT)) == []


def test_auto_rule_names_a_proposal_or_approval_in_part_a() -> None:
    assert failed(rules_push.auto_rule(_auto(a_proposal=True), BOT)) == ["a: no proposal from its run"]
    assert failed(rules_push.auto_rule(_auto(a_approval=True), BOT)) == ["a: no approve line was posted"]


# --- 3, 4, 5, 6, 7, 8: nothing pushed ---


def test_unittest_to_person_passes_and_names_a_push() -> None:
    s = snap(audit=[move("AWAITING_APPROVAL", policy_route="auto_rule_not_per_test")])
    assert failed(rules_hold.unittest_to_person(record(s, hold={"seconds": 180}), BOT)) == []
    pushed = snap(app_commits=1, audit=[move("AWAITING_APPROVAL", policy_route="auto_rule_not_per_test")])
    assert failed(rules_hold.unittest_to_person(record(pushed, hold={"seconds": 180}), BOT)) == [
        "no App commit on the branch"
    ]


def test_merge_conflict_passes_and_needs_the_dirty_reading() -> None:
    s = snap(state="NEEDS_HUMAN", reason="merge_conflict")
    events: dict[str, Any] = {"approve": {"comment_id": 7}, "restore": {"ok": True}}
    assert failed(rules_hold.merge_conflict(record(s, conflict={"mergeable_state": "dirty"}, **events), BOT)) == []
    clean = record(s, conflict={"mergeable_state": "clean"}, **events)
    assert failed(rules_hold.merge_conflict(clean, BOT)) == ["GitHub showed the PR as dirty before the approval"]


def test_superseded_passes_and_names_a_missing_new_proposal() -> None:
    new_head = "f" * 40
    new_run = RUN.rsplit(":", 1)[0] + f":{new_head}"
    runs: list[dict[str, Any]] = [
        {"run_id": RUN, "state": "SUPERSEDED", "reason": "stale_before_push", "terminal": True},
        {"run_id": new_run, "state": "AWAITING_APPROVAL", "reason": None, "terminal": False},
    ]
    events: dict[str, Any] = {"start": {"head": HEAD}, "recreate": {"head": new_head}}
    both = snap(runs=runs, comments=[proposal(), proposal(new_run, 101)])
    assert failed(rules_hold.superseded(record(both, **events), BOT)) == []
    one = snap(runs=runs, comments=[proposal()])
    assert failed(rules_hold.superseded(record(one, **events), BOT)) == ["one proposal per run"]


def _ignored_record(event: str, login: str = "") -> dict[str, Any]:
    inbox = [{"comment_id": "55", "processed_at": "2026-12-17 10:01:00+00:00"}]
    requests = [req("GET", "/repos/o/r/issues/2/comments", 200.0)]
    if login:
        requests.append(req("GET", f"/repos/o/r/collaborators/{login}/permission", 201.0))
    sent = {"comment_id": 55, "ts": 100.0, **({"login": login} if login else {})}
    return record(snap(inbox=inbox), requests=requests, hold={"seconds": 180}, **{event: sent})


def test_wrong_hash_passes_and_needs_a_read_after_the_comment() -> None:
    assert failed(rules_hold.wrong_hash(_ignored_record("wrong_approve"), BOT)) == []
    stale = _ignored_record("wrong_approve")
    stale["requests"][0]["ts"] = 90.0  # read before the comment: proves nothing
    assert failed(rules_hold.wrong_hash(stale, BOT)) == ["the run read the comments after it"]


def test_non_writer_needs_the_permission_read() -> None:
    assert failed(rules_hold.non_writer(_ignored_record("second_approve", "helper"), BOT)) == []
    no_look = _ignored_record("second_approve", "helper")
    no_look["requests"].pop()
    assert failed(rules_hold.non_writer(no_look, BOT)) == ["the run checked that account's permission"]


def test_closed_passes_and_needs_the_outcome_edit() -> None:
    s = snap(state="CANCELLED", reason="pr_closed", pr_state="closed")
    edit = req("PATCH", "/repos/o/r/issues/comments/100", 300.0)
    assert failed(rules_hold.closed(record(s, requests=[edit], close={"ts": 200.0}), BOT)) == []
    assert failed(rules_hold.closed(record(s, close={"ts": 200.0}), BOT)) == ["the proposal was edited after the close"]


# --- the shared model and spend checks ---


def test_scripted_scenario_fails_on_any_spend_or_real_call() -> None:
    sc = SCENARIOS["07"]
    paid = _ignored_record("wrong_approve")
    paid["snapshots"][-1]["spend"] = {"usage_usd": 0.01, "held_usd": 0.0}
    assert verdicts.verdict(sc, paid, BOT)["failed"] == ["spend $0.01 is $0"]
    real = _ignored_record("wrong_approve")
    real["model_calls"] = [{"provider": "AnthropicProvider"}]
    assert verdicts.verdict(sc, real, BOT)["failed"] == ["only the scripted provider was called"]


def test_real_scenario_must_stay_under_its_cap() -> None:
    sc = SCENARIOS["01"]
    rec = _green()
    rec["model_calls"] = [{"provider": "AnthropicProvider"}]
    rec["spend_final"] = {"usage_usd": 0.0186, "held_usd": 0.0}
    assert verdicts.verdict(sc, rec, BOT)["result"] == verdicts.PASS
    rec["spend_final"] = {"usage_usd": 0.5, "held_usd": 0.0}
    assert verdicts.verdict(sc, rec, BOT)["failed"] == ["spend $0.5 is under the $0.5 cap"]


def test_every_github_scenario_has_a_rule() -> None:
    assert set(verdicts.RULES) == {i for i, s in SCENARIOS.items() if s.lane != "local"}

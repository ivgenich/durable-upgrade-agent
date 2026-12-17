"""The matrix's pass rules on recorded and hand-built records: each rule passes its expected outcome and names
the check that fails otherwise."""

from typing import Any

from scripts.live_e2e import rules_hold, rules_push, verdicts
from scripts.live_e2e.scenarios import SCENARIOS
from tests.unit.live_e2e.records import (
    BOT,
    COMMIT,
    CONFIRMED,
    EARLIER,
    HEAD,
    INSTANCE,
    RUN,
    move,
    outcome_edited,
    proposal,
    record,
    recorded,
    req,
    snap,
)


def failed(checks: dict[str, bool]) -> list[str]:
    return [k for k, ok in checks.items() if not ok]


# --- 10: the recorded live check (three service processes, one commit write in phase 2) ---


KILLS: dict[str, Any] = {
    "start": {"run_id": RUN, "instance_id": INSTANCE},
    "kill1": {"exit": 137},
    "kill2": {"exit": 137},
}


def test_kill_rule_on_the_recorded_live_check() -> None:
    rec = recorded()
    rec["events"] = dict(KILLS)
    # Recorded while CI still ran (AWAITING_CI): every other check holds on the real data.
    assert failed(rules_push.killed_twice(rec, BOT)) == ["run is AWAITING_REVIEW"]


def test_kill_rule_counts_only_this_runs_proposal() -> None:
    rec = recorded()
    rec["events"] = dict(KILLS)
    comments = rec["snapshots"][-1]["comments"]
    # Left on the PR by earlier scenarios: the same run id (fresh database, same head), other instances.
    comments += [proposal(RUN, 90, EARLIER), outcome_edited(RUN, 91, EARLIER)]
    assert failed(rules_push.killed_twice(rec, BOT)) == ["run is AWAITING_REVIEW"]
    comments.append(proposal(RUN, 92))  # a second proposal from this run
    assert "one proposal comment from this run" in failed(rules_push.killed_twice(rec, BOT))


def test_kill_rule_counts_an_outcome_edited_proposal() -> None:
    rec = recorded()
    rec["events"] = dict(KILLS)
    comments = rec["snapshots"][-1]["comments"]
    ours = [i for i, c in enumerate(comments) if (c.get("proposal") or {}).get("instance") == INSTANCE]
    assert len(ours) == 1
    comments[ours[0]] = outcome_edited(RUN, int(comments[ours[0]]["id"]))
    assert failed(rules_push.killed_twice(rec, BOT)) == ["run is AWAITING_REVIEW"]
    rec["events"].pop("start")  # no run id recorded: nothing can be counted as this run's
    assert "one proposal comment from this run" in failed(rules_push.killed_twice(rec, BOT))


def test_kill_rule_names_a_second_commit_write() -> None:
    rec = recorded()
    rec["events"] = dict(KILLS)
    rec["requests"].append({**COMMIT, "phase": "10:3"})
    assert "no commit mutation in phase 3" in failed(rules_push.killed_twice(rec, BOT))
    assert "one commit mutation in the request log" in failed(rules_push.killed_twice(rec, BOT))


def test_kill_rule_names_a_missing_kill() -> None:
    rec = recorded()
    rec["events"] = {**KILLS, "kill1": {"exit": 0}}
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
    instance_a = "a" * 32
    earlier = [proposal(), outcome_edited(run_a, 99, EARLIER)]  # part b's, and an earlier scenario's
    comments = earlier + ([outcome_edited(run_a, 101, instance_a)] if a_proposal else [])
    a = snap(
        state="AWAITING_REVIEW",
        app_commits=1,
        ledger=CONFIRMED,
        comments=comments,
        runs=[{"run_id": run_a, "state": "AWAITING_REVIEW", "reason": None, "terminal": False}],
        audit=[move("PUBLISHING", run_a), move("AWAITING_CI", run_a)],
    )
    events: dict[str, Any] = {
        "start": {"run_id": run_a, "instance_id": instance_a},
        **({"approve": {"comment_id": 1}} if a_approval else {}),
    }
    part_a = record(a, requests=[COMMIT], **events)
    return {"pr_number": 2, "parts": {"b": record(b), "a": part_a}}


def test_auto_rule_passes() -> None:
    assert failed(rules_push.auto_rule(_auto(), BOT)) == []


def test_auto_rule_names_a_proposal_or_approval_in_part_a() -> None:
    assert failed(rules_push.auto_rule(_auto(a_proposal=True), BOT)) == ["a: no proposal from its run"]
    assert failed(rules_push.auto_rule(_auto(a_approval=True), BOT)) == ["a: no approve line was posted"]


# --- 3, 4, 5, 6, 7, 8: nothing pushed ---


NO_CANARY = "auto_rule_no_canary_for_runner"
STARTED: dict[str, Any] = {"start": {"run_id": RUN, "instance_id": INSTANCE}, "hold": {"seconds": 180}}


def test_unittest_to_person_passes_and_names_a_push() -> None:
    s = snap(audit=[move("AWAITING_APPROVAL", policy_route=NO_CANARY)])
    assert failed(rules_hold.unittest_to_person(record(s, **STARTED), BOT)) == []
    pushed = snap(app_commits=1, audit=[move("AWAITING_APPROVAL", policy_route=NO_CANARY)])
    assert failed(rules_hold.unittest_to_person(record(pushed, **STARTED), BOT)) == [
        "no App commit on the branch from this scenario"
    ]


def test_unittest_to_person_needs_the_no_canary_route() -> None:
    s = snap(audit=[move("AWAITING_APPROVAL", policy_route="auto_rule_not_per_test")])
    assert failed(rules_hold.unittest_to_person(record(s, **STARTED), BOT)) == [f"policy_route is {NO_CANARY}"]


def test_unittest_to_person_ignores_leftover_proposals() -> None:
    leftovers = [proposal(RUN, 90, EARLIER), outcome_edited(RUN, 91, EARLIER), proposal()]
    s = snap(comments=leftovers, audit=[move("AWAITING_APPROVAL", policy_route=NO_CANARY)])
    assert failed(rules_hold.unittest_to_person(record(s, **STARTED), BOT)) == []
    none_ours = snap(comments=leftovers[:2], audit=[move("AWAITING_APPROVAL", policy_route=NO_CANARY)])
    assert failed(rules_hold.unittest_to_person(record(none_ours, **STARTED), BOT)) == [
        "one proposal comment from this run"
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
    new_instance = "c" * 32
    events: dict[str, Any] = {
        "start": {"head": HEAD, "run_id": RUN, "instance_id": INSTANCE},
        "recreate": {"head": new_head, "run_id": new_run, "instance_id": new_instance},
    }
    # By capture time the old run has put its outcome on top of its proposal: it still counts as that run's.
    both = snap(
        runs=runs, comments=[proposal(RUN, 90, EARLIER), outcome_edited(), proposal(new_run, 101, new_instance)]
    )
    assert failed(rules_hold.superseded(record(both, **events), BOT)) == []
    one = snap(runs=runs, comments=[outcome_edited(), proposal(new_run, 90, EARLIER)])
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


def test_closed_passes_and_needs_the_outcome_edit_of_its_own_proposal() -> None:
    s = snap(
        state="CANCELLED",
        reason="pr_closed",
        pr_state="closed",
        comments=[proposal(RUN, 90, EARLIER), outcome_edited()],
    )
    ev: dict[str, Any] = {"start": {"run_id": RUN, "instance_id": INSTANCE}, "close": {"ts": 200.0}}
    edit = req("PATCH", "/repos/o/r/issues/comments/100", 300.0)
    assert failed(rules_hold.closed(record(s, requests=[edit], **ev), BOT)) == []
    missing = ["this run's proposal was edited after the close"]
    assert failed(rules_hold.closed(record(s, **ev), BOT)) == missing
    other = req("PATCH", "/repos/o/r/issues/comments/90", 300.0)  # an earlier run's comment, not ours
    assert failed(rules_hold.closed(record(s, requests=[other], **ev), BOT)) == missing
    early = req("PATCH", "/repos/o/r/issues/comments/100", 150.0)  # before the close
    assert failed(rules_hold.closed(record(s, requests=[early], **ev), BOT)) == missing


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

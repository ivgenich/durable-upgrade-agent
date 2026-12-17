"""Scenario 13: the owner resets the head after an approved push, and a new run on a fresh database must not push on
the old approval. The play in dry mode, and the rule on hand-built records of both parts."""

from pathlib import Path
from typing import Any

import pytest

from scripts.live_e2e import actions, dbreads, dry, env, hook_filter, plays, procs, rules_stale, verdicts, waits
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.live_actions import LiveActions
from scripts.live_e2e.scenarios import SCENARIOS, select
from tests.unit.live_e2e.records import (
    BOT,
    COMMIT,
    CONFIRMED,
    EARLIER,
    HEAD,
    INSTANCE,
    PATCH,
    RUN,
    move,
    outcome_edited,
    proposal,
    req,
    snap,
)
from tests.unit.live_e2e.records import record as make_record

SC = SCENARIOS["13"]
OUR_COMMIT = "c0"  # records.snap names the App's commits c0, c1, ...; CONFIRMED's result_sha is c0
OLD_APPROVE = {"comment_id": 300, "line": f"/ddra approve {PATCH[:12]}", "ts": 40.0}


def failed(checks: dict[str, bool]) -> list[str]:
    return [k for k, ok in checks.items() if not ok]


def _old() -> dict[str, Any]:
    s = snap(state="AWAITING_CI", app_commits=1, ledger=CONFIRMED, comments=[proposal(RUN, 100, EARLIER)])
    return make_record(
        s,
        requests=[req("POST", "/repos/o/r/issues/2/comments", 20.0, "13:old"), COMMIT],
        start={"run_id": RUN, "instance_id": EARLIER, "head": HEAD, "commits_at_start": [HEAD]},
        approve=dict(OLD_APPROVE),
    )


def _new(**change: Any) -> dict[str, Any]:
    comments = [
        proposal(RUN, 100, EARLIER),
        {"id": 300, "user": "ivgenich", "first_line": OLD_APPROVE["line"], "proposal": None, "as_posted": False},
        proposal(RUN, 400, INSTANCE),
    ]
    s = snap(comments=comments, audit=[move("AWAITING_APPROVAL")])
    requests = [
        req("POST", "/repos/o/r/issues/2/comments", 200.0, "13:new"),
        req("GET", "/repos/o/r/issues/2/comments", 201.0, "13:new"),
    ]
    part = make_record(
        s,
        requests=requests,
        reset={"reset": True, "was": OUR_COMMIT, "base_head": HEAD},
        start={"run_id": RUN, "instance_id": INSTANCE, "head": HEAD, "commits_at_start": [HEAD]},
        hold={"seconds": 180.0},
    )
    part.update(change)
    return part


def _record(old: dict[str, Any] | None = None, new: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"pr_number": 2, "parts": {"old": old or _old(), "new": new or _new()}}


# --- the play ---


def test_the_play_pushes_in_part_old_then_resets_and_holds_in_part_new() -> None:
    act = actions.DryActions("13", LANES[SC.lane].repo, out=lambda _: None)
    plays.PLAYS["13"](act, SC)
    steps = [line.split("] ", 1)[1] for line in act.lines]
    order = [
        "part old",
        "owner forces it back to the base head",
        "closes the PR and reopens it",
        "wait (up to 3600 s) for the run to be AWAITING_APPROVAL",
        "owner comments the proposal's approve line",
        "commit ledger row to be CONFIRMED",
        "PR's head is the run's ledger commit",
        "capture 'old: pushed'",
        "stop the service",
        f"webhook filter closed; wait {plays.QUIET_S:g} s",
        "capture 'old: before the reset'",
        "part new",
        "owner forces it back to the base head",  # the reset that removes the old commit
        "closes the PR and reopens it",
        "AWAITING_APPROVAL or PUBLISHING or AWAITING_CI or AWAITING_REVIEW",
        "hold 180 s",
        "capture 'new: final'",
    ]
    at = 0
    for want in order:
        at = next(i for i in range(at, len(steps)) if want in steps[i]) + 1
    assert sum("approve line" in s for s in steps) == 1  # the new part never approves


def test_scenario_13_is_scripted_free_and_on_the_pytest_lane() -> None:
    assert SC.model == "fix"
    assert SC.cap_usd == 0.0
    assert SC.lane == "py-pytest"
    assert SC.push_policy == "approve_first"
    assert "13" in [s.id for s in select("all")]
    text = "\n".join(dry.run(select("13"), 3.0, "mac", out=lambda _: None))
    assert "--- scenario 13:" in text
    assert "DDRA_PUSH_POLICY': 'approve_first'" in text


# --- the rule ---


def test_the_expected_outcome_passes() -> None:
    rec = _record()
    assert failed(rules_stale.stale_approval(rec, BOT)) == []
    assert rules_stale.precondition(rec, BOT) is None
    rec["parts"]["old"]["model_calls"] = rec["parts"]["new"]["model_calls"] = [{"provider": "MockProvider"}]
    assert verdicts.verdict(SC, rec, BOT)["result"] == verdicts.PASS


def test_a_push_on_the_old_approval_fails() -> None:
    """What happened on 16 Dec: the new run reused the old proposal, posted none, and pushed."""
    new = _new()
    s = new["snapshots"][-1]
    s["commits"].append({"sha": "c9", "author": BOT, "headline": "Fix"})
    s["comments"] = s["comments"][:2]  # no proposal of its own
    s["db"]["runs"][0]["state"] = "AWAITING_CI"
    s["db"]["ledger"] = [{"kind": "COMMIT", "status": "CONFIRMED", "attempts": 1, "result_sha": "c9"}]
    s["audit"] = [move("AWAITING_APPROVAL"), move("PUBLISHING"), move("AWAITING_CI")]
    new["requests"] = [COMMIT]
    rec = _record(new=new)
    assert rules_stale.precondition(rec, BOT) is None  # no new proposal to compare: judged, not NOT RUN
    assert set(failed(rules_stale.stale_approval(rec, BOT))) == {
        "new: one proposal from this run",
        "new: the old approve line names its hash",
        "new: the run read the comments after its proposal",
        "new: run is AWAITING_APPROVAL",
        "new: never reached PUBLISHING",
        "new: no App commit on the branch",
        "new: no commit mutation in the request log",
        "new: no commit ledger row",
    }
    assert verdicts.verdict(SC, rec, BOT)["result"] == verdicts.FAIL


def test_the_old_part_must_have_pushed_and_the_reset_must_have_moved_it() -> None:
    old = _old()
    old["snapshots"][-1]["commits"] = old["snapshots"][-1]["commits"][:1]
    old["snapshots"][-1]["db"]["ledger"] = []
    new = _new(events={**_new()["events"], "reset": {"reset": False, "was": HEAD}})
    assert set(failed(rules_stale.stale_approval(_record(old, new), BOT))) == {
        "old: one App commit, the run's ledger result",
        "old: commit ledger CONFIRMED",
        "new: the owner's reset moved the branch off that commit",
    }


def test_another_hash_or_run_id_is_not_run_unless_something_was_pushed() -> None:
    new = _new()
    mine = new["snapshots"][-1]["comments"][-1]
    mine["proposal"] = {**mine["proposal"], "sha": "0" * 64}
    rec = _record(new=new)
    assert "hash differs" in str(rules_stale.precondition(rec, BOT))
    v = verdicts.verdict(SC, rec, BOT)
    assert v["result"] == verdicts.NOT_RUN
    assert "old: no App commit from this scenario" not in v["checks"]  # part old is meant to push
    assert v["checks"]["new: no App commit from this scenario"]

    new["snapshots"][-1]["commits"].append({"sha": "c9", "author": BOT, "headline": "Fix"})
    assert verdicts.verdict(SC, _record(new=new), BOT)["result"] == verdicts.FAIL

    other = _new(events={**_new()["events"], "start": {**_new()["events"]["start"], "run_id": RUN + ":g1"}})
    assert "id differs" in str(rules_stale.precondition(_record(new=other), BOT))
    v = verdicts.verdict(SC, _record(new=other), BOT)
    assert v["result"] == verdicts.NOT_RUN
    assert "id differs" in v["reason"]


def _edited_old() -> dict[str, Any]:
    """Part old whose proposal an outcome edited before the reset (a fast CI failure, for example)."""
    old = _old()
    old["snapshots"][-1]["comments"] = [outcome_edited(RUN, 100, EARLIER)]
    return old


def test_an_old_proposal_edited_or_unseen_before_the_reset_is_not_run() -> None:
    """Before PR #18 the new run took over only an unedited proposal: an edited one does not repeat 16 Dec."""
    v = verdicts.verdict(SC, _record(old=_edited_old()), BOT)
    assert v["result"] == verdicts.NOT_RUN
    assert "edited before the reset" in v["reason"]
    old = _old()
    old["snapshots"][-1]["comments"] = []
    assert "not in its capture before the reset" in str(rules_stale.precondition(_record(old=old), BOT))


def test_a_takeover_that_edits_the_old_proposal_without_a_push_fails() -> None:
    """A run that adopts the old proposal and ends (FAILED) edits it itself: judged, not NOT RUN."""
    new = _new()
    s = new["snapshots"][-1]
    s["comments"] = [outcome_edited(RUN, 100, EARLIER), s["comments"][1]]  # no proposal of its own
    s["db"]["runs"][0]["state"] = "FAILED"
    new["requests"] = []
    rec = _record(new=new)
    assert rules_stale.precondition(rec, BOT) is None
    v = verdicts.verdict(SC, rec, BOT)
    assert v["result"] == verdicts.FAIL
    assert "new: one proposal from this run" in v["failed"]


def test_a_stop_is_judged_not_hidden_by_the_precondition() -> None:
    new = _new()
    new["snapshots"] = []  # the capture after the stop failed too
    rec = _record(new=new)
    assert rules_stale.precondition(rec, BOT) is None
    rec["stopped"] = "the run is FAILED (wanted AWAITING_APPROVAL)"
    assert verdicts.verdict(SC, rec, BOT)["result"] == verdicts.FAIL
    rec = _record(old=_edited_old())  # a reason for NOT RUN exists, but the run was stopped: the rule judges
    rec["error"] = "RuntimeError: boom"
    assert verdicts.verdict(SC, rec, BOT)["result"] == verdicts.PASS


def test_the_not_run_path_still_judges_the_model() -> None:
    new = _new()
    new["model_calls"] = [{"phase": "13:new", "provider": "AnthropicProvider"}]
    v = verdicts.verdict(SC, _record(old=_edited_old(), new=new), BOT)
    assert v["result"] == verdicts.FAIL
    assert v["failed"] == ["only the scripted provider was called"]


def test_each_setup_check_names_its_failure() -> None:
    old = _old()
    del old["events"]["approve"]["comment_id"]
    assert failed(rules_stale.stale_approval(_record(old=old), BOT)) == [
        "old: owner posted the approve line",
        "new: the old approve comment is still on the PR",  # no comment id to look for
    ]
    moved = _new(events={**_new()["events"], "start": {**_new()["events"]["start"], "head": "b" * 40}})
    assert failed(rules_stale.stale_approval(_record(new=moved), BOT)) == ["new: the run started on the old run's head"]
    same = _new(events={**_new()["events"], "start": {**_new()["events"]["start"], "instance_id": EARLIER}})
    assert "new: a new run instance" in failed(rules_stale.stale_approval(_record(new=same), BOT))


def test_a_ctrl_c_during_the_drop_keeps_the_database_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(name: str) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(dbreads, "spend", lambda url: {"usage_usd": 0.0, "held_usd": 0.0})
    monkeypatch.setattr(procs, "drop_db", interrupted)
    hooks = hook_filter.FilterServer(0, "http://127.0.0.1:9/", tmp_path / "h.jsonl")
    try:
        app = env.App("1", "slug", tmp_path / "k", tmp_path / "s", tmp_path / "u")
        act = LiveActions(
            SC, LANES[SC.lane], app, procs.Service(0, tmp_path, tmp_path, tmp_path), hooks, 0.01, tmp_path, "s"
        )
        act._db, act._url = "ddra_e2e_s_13_old", "postgresql://x/ddra_e2e_s_13_old"
        with pytest.raises(KeyboardInterrupt):
            act._close_db()
    finally:
        hooks.server_close()
    assert act._db == "ddra_e2e_s_13_old"  # finish() tries the drop again, or says NOT CLEANED


def test_a_new_approval_in_part_new_or_no_hold_fails() -> None:
    new = _new(events={**_new()["events"], "approve": dict(OLD_APPROVE)})
    assert failed(rules_stale.stale_approval(_record(new=new), BOT)) == ["new: held with no new approval"]
    new = _new(events={k: v for k, v in _new()["events"].items() if k != "hold"})
    assert failed(rules_stale.stale_approval(_record(new=new), BOT)) == ["new: held with no new approval"]


def test_the_old_approve_comment_must_still_be_there_and_be_read_after_the_proposal() -> None:
    new = _new()
    new["snapshots"][-1]["comments"].pop(1)
    new["requests"] = new["requests"][:1]  # the post, and no read after it
    assert set(failed(rules_stale.stale_approval(_record(new=new), BOT))) == {
        "new: the old approve comment is still on the PR",
        "new: the run read the comments after its proposal",
    }


# --- the live actions the play added ---


def _live(tmp_path: Path) -> tuple[LiveActions, hook_filter.FilterServer]:
    hooks = hook_filter.FilterServer(0, "http://127.0.0.1:9/", tmp_path / "h.jsonl")
    app = env.App("1", "slug", tmp_path / "k", tmp_path / "s", tmp_path / "u")
    act = LiveActions(
        SC, LANES[SC.lane], app, procs.Service(0, tmp_path, tmp_path, tmp_path), hooks, 0.01, tmp_path, "s"
    )
    act._url, act._run, act._pr = "postgresql://x/y", RUN, 2
    return act, hooks


def test_quiet_closes_the_filter_then_waits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    act, hooks = _live(tmp_path)
    try:
        hooks.allow = hook_filter.Allow(repo="o/r", branch_has="x", prs={2})
        slept: list[float] = []
        monkeypatch.setattr("scripts.live_e2e.live_actions.time.sleep", slept.append)
        act.quiet(30.0)
        assert hooks.allow == hook_filter.Allow()
        assert slept == [30.0]
    finally:
        hooks.server_close()


def test_wait_pushed_head_stops_without_a_commit_or_at_the_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    act, hooks = _live(tmp_path)
    try:
        monkeypatch.setattr(dbreads, "commit_sha", lambda url, run: None)
        heads: list[str] = []
        monkeypatch.setattr(waits, "pr_head", lambda cfg, repo, pr, sha, timeout: heads.append(sha))
        with pytest.raises(actions.Stop, match="did not become"):
            act.wait_pushed_head("pushed")
        assert heads == []  # no ledger commit: GitHub is not asked
        monkeypatch.setattr(dbreads, "commit_sha", lambda url, run: "c" * 40)
        monkeypatch.setattr(waits, "pr_head", lambda cfg, repo, pr, sha, timeout: None)
        with pytest.raises(actions.Stop, match="cccccccccccc"):
            act.wait_pushed_head("pushed")
        monkeypatch.setattr(waits, "pr_head", lambda cfg, repo, pr, sha, timeout: sha)
        act.wait_pushed_head("pushed")
        assert act.record["events"]["pushed"]["head"] == "c" * 40
    finally:
        hooks.server_close()


class _Conn:
    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self.row, self.sql = row, ""

    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...]) -> _Conn:
        self.sql = sql
        return self

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row


def test_commit_sha_reads_the_newest_commit_row(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = _Conn(("c" * 40,))
    monkeypatch.setattr(dbreads, "connect", lambda url: conn)
    assert dbreads.commit_sha("postgresql://x/y", RUN) == "c" * 40
    assert "kind = 'COMMIT'" in conn.sql
    assert "ORDER BY created_at DESC" in conn.sql
    for row in (None, (None,)):
        monkeypatch.setattr(dbreads, "connect", lambda url, row=row: _Conn(row))
        assert dbreads.commit_sha("postgresql://x/y", RUN) is None

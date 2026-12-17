"""Run 2's trigger and counting, without the network: a run starts by close and reopen; a scenario whose trigger
never happened is NOT RUN, not FAIL; this scenario's proposal is told from earlier ones by the run instance."""

from pathlib import Path
from typing import Any

import pytest

from ddra.approval import outcome, proposal
from scripts.live_e2e import (
    actions,
    dbreads,
    dry,
    hook_filter,
    lane_base,
    matrix,
    ours,
    owner,
    plays,
    record,
    triggers,
    verdicts,
    waits,
)
from scripts.live_e2e.actions import NotRun, Stop
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.live_actions import LiveActions
from scripts.live_e2e.scenarios import SCENARIOS, select
from tests.unit.live_e2e.records import BOT, EARLIER, PATCH, RUN

THIS = "f" * 32  # this scenario's run instance; EARLIER is an earlier scenario's, with the same run id

# --- which comments are this run's ---


def _raw(cid: int, instance: str, edited: bool = False, user: str = BOT) -> dict[str, Any]:
    body = proposal.marker(RUN, PATCH, instance) + "\n\n### ddra proposal\n\n/ddra approve 7afa8837053b\n"
    if edited:
        body = outcome.render(RUN, "CANCELLED", "pr_closed") + "\n\n---\n\n" + body
    return {"id": cid, "user": {"login": user}, "created_at": "2026-12-17T10:00:00Z", "body": body}


def test_view_keeps_the_marker_of_an_outcome_edited_proposal() -> None:
    posted, edited = ours.view(_raw(1, THIS)), ours.view(_raw(2, THIS, edited=True))
    assert posted["proposal"] == {"run": RUN, "sha": PATCH, "instance": THIS}
    assert posted["as_posted"]
    assert edited["first_line"].startswith("<!-- ddra:outcome ")
    assert edited["proposal"] == posted["proposal"]
    assert not edited["as_posted"]
    assert ours.view({"id": 3, "user": {"login": "ivgenich"}, "body": "/ddra approve 7afa8837053b"})["proposal"] is None


def test_same_run_id_other_instance_is_not_ours() -> None:
    comments = [ours.view(c) for c in (_raw(1, EARLIER), _raw(2, EARLIER, edited=True), _raw(3, THIS))]
    assert [c["id"] for c in ours.proposals(comments, BOT, THIS)] == [3]
    assert [c["id"] for c in ours.proposals(comments, BOT, EARLIER)] == [1, 2]
    assert ours.proposals(comments, BOT, None) == []
    assert ours.proposals([ours.view(_raw(4, THIS, user="someone"))], BOT, THIS) == []


def _fake_github(monkeypatch: pytest.MonkeyPatch, raw: list[dict[str, Any]]) -> None:
    monkeypatch.setattr("scripts.live_e2e.waits.reads.client", lambda cfg, repo: object())
    monkeypatch.setattr(waits, "list_all", lambda gh, path: iter(raw))  # one pass, like the real list_all
    monkeypatch.setattr(waits, "poll", lambda step, **_: step())


def test_the_approve_line_comes_from_this_instance_only(monkeypatch: pytest.MonkeyPatch) -> None:
    earlier = _raw(1, EARLIER)
    earlier["body"] = earlier["body"].replace("7afa8837053b", "0123456789ab")
    _fake_github(monkeypatch, [earlier, _raw(2, THIS)])
    assert waits.approve_line(None, "o/r", 1, BOT, THIS, timeout=1) == "/ddra approve 7afa8837053b"  # type: ignore[arg-type]
    _fake_github(monkeypatch, [earlier])  # only an earlier scenario's proposal: never used
    assert waits.approve_line(None, "o/r", 1, BOT, THIS, timeout=1) is None  # type: ignore[arg-type]
    _fake_github(monkeypatch, [_raw(2, THIS, edited=True)])  # this run's, but closed by its outcome
    assert waits.approve_line(None, "o/r", 1, BOT, THIS, timeout=1) is None  # type: ignore[arg-type]


def test_the_proposal_id_is_this_instances(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_github(monkeypatch, [_raw(1, EARLIER, edited=True), _raw(7, THIS, edited=True)])
    assert waits.proposal_id(None, "o/r", 1, BOT, THIS, timeout=1) == 7  # type: ignore[arg-type]


# --- the trigger ---


def test_every_scenario_starts_by_close_and_reopen_and_only_5_asks_dependabot() -> None:
    for sc in select("all"):
        if sc.lane == "local":
            continue
        act = actions.DryActions(sc.id, LANES[sc.lane].repo, out=lambda _: None)
        plays.PLAYS[sc.id](act, sc)
        text = "\n".join(act.lines)
        parts = 2 if sc.id in ("11", "13") else 1
        assert text.count("closes the PR and reopens it") == parts, sc.id
        assert ("@dependabot recreate" in text) == (sc.id == "05"), sc.id


BASE_HEAD = "a" * 40
DEPENDABOT = [{"sha": BASE_HEAD, "author": "dependabot[bot]", "headline": "Bump click"}]


class _Owner:
    def __init__(self, reopen_fails: bool = False, interrupt: bool = False, reset_fails: bool = False) -> None:
        self.calls: list[str] = []
        self.reopen_fails, self.interrupt, self.reset_fails = reopen_fails, interrupt, reset_fails

    def set_state(self, repo: str, pr: int, state: str) -> None:
        self.calls.append(state)
        if state == "open" and self.interrupt and self.calls.count("open") == 1:
            raise KeyboardInterrupt
        if state == "open" and self.reopen_fails:
            raise RuntimeError("gh api: exit 1: HTTP 422: the head branch was deleted")

    def reset_ref(self, repo: str, branch: str, sha: str) -> None:
        self.calls.append(f"reset {branch} {sha[:6]}")
        if self.reset_fails:
            raise RuntimeError("gh api: exit 1: HTTP 422")

    def comment(self, repo: str, pr: int, body: str) -> dict[str, Any]:
        self.calls.append(body)
        return {"comment_id": 5, "created_at": "x", "login": "ivgenich"}


def _act(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner: _Owner, sid: str = "07") -> LiveActions:
    from scripts.live_e2e import env, procs

    sc = SCENARIOS[sid]
    hooks = hook_filter.FilterServer(0, "http://127.0.0.1:9/", tmp_path / "h.jsonl")
    hooks.server_close()
    app = env.App("1", "slug", tmp_path / "k", tmp_path / "s", tmp_path / "u")
    base = lane_base.Base(LANES[sc.lane].repo, 1, "dependabot/pip/config/click-8.5.1", BASE_HEAD)
    act = LiveActions(
        sc, LANES[sc.lane], app, procs.Service(0, tmp_path, tmp_path, tmp_path), hooks, 0.01, tmp_path, "s",
        base=base,
    )  # fmt: skip
    act.owner = owner  # type: ignore[assignment]
    act._url, act._pr = "postgresql://x/y", 1
    monkeypatch.setattr(waits, "head", lambda cfg, repo, pr: BASE_HEAD)
    monkeypatch.setattr(waits, "commits", lambda cfg, repo, pr: list(DEPENDABOT))
    monkeypatch.setattr(waits, "runs_now", lambda url, repo, pr: False)
    monkeypatch.setattr(waits, "pr_state", lambda cfg, repo, pr, wanted, timeout: "open")
    monkeypatch.setattr(waits, "pr_head", lambda cfg, repo, pr, wanted, timeout: wanted)
    monkeypatch.setattr(triggers, "RESET_QUIET_S", 0.0)
    return act


# --- the lane branch is reset to its base before each scenario ---


def test_reset_lane_forces_a_moved_branch_back_with_the_filter_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = _Owner()
    act = _act(tmp_path, monkeypatch, owner)
    seen: list[str] = []

    def moved(cfg: object, repo: str, pr: int) -> str:
        seen.append(act.hooks.allow.repo)
        return "b" * 40

    monkeypatch.setattr(waits, "head", moved)
    act.reset_lane()
    assert owner.calls == ["reset dependabot/pip/config/click-8.5.1 aaaaaa"]
    assert seen == [""]  # the filter was closed while the branch moved
    assert act.hooks.allow.repo == LANES["py-pytest"].repo
    assert act.hooks.allow.prs == {1}
    assert act.record["events"]["reset"]["reset"] is True


def test_reset_lane_leaves_a_branch_at_its_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _Owner()
    act = _act(tmp_path, monkeypatch, owner)
    act.reset_lane()
    assert owner.calls == []
    assert act.record["events"]["reset"]["reset"] is False


def test_a_failed_reset_is_loud_and_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    act = _act(tmp_path, monkeypatch, _Owner(reset_fails=True))
    monkeypatch.setattr(waits, "head", lambda cfg, repo, pr: "b" * 40)
    with pytest.raises(NotRun, match="could not be reset"):
        act.reset_lane()
    err = capsys.readouterr().err
    assert "NOT CLEANED" in err
    assert "git/refs/heads/dependabot/pip/config/click-8.5.1 -f sha=" + BASE_HEAD + " -F force=true" in err
    assert act.hooks.allow.repo == ""
    act.base = None
    with pytest.raises(NotRun):
        act.reset_lane()


def test_the_reset_command_touches_only_dependabot_branches() -> None:
    with pytest.raises(ValueError, match="Dependabot branch"):
        owner.reset_ref_argv("o/r", "main", BASE_HEAD)


# --- close and reopen ---


def test_retrigger_closes_then_reopens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _Owner()
    act = _act(tmp_path, monkeypatch, owner)
    assert act.retrigger("start") == BASE_HEAD
    assert owner.calls == ["closed", "open"]
    start = act.record["events"]["start"]
    assert start["state"] == "open"
    assert start["commits_at_start"] == [BASE_HEAD]


@pytest.mark.parametrize(
    ("commits", "head"),
    [
        ([*DEPENDABOT, {"sha": "c1", "author": BOT, "headline": "Fix"}], BASE_HEAD),  # an earlier scenario's push
        (DEPENDABOT, "b" * 40),  # not the base head
    ],
)
def test_retrigger_needs_the_dependabot_only_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commits: list[dict[str, str]], head: str
) -> None:
    owner = _Owner()
    act = _act(tmp_path, monkeypatch, owner)
    monkeypatch.setattr(waits, "commits", lambda cfg, repo, pr: commits)
    monkeypatch.setattr(waits, "head", lambda cfg, repo, pr: head)
    with pytest.raises(NotRun, match="base head"):
        act.retrigger("start")
    assert owner.calls == []  # nothing was closed


def test_a_failed_reopen_is_tried_again_loud_and_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    owner = _Owner(reopen_fails=True)
    act = _act(tmp_path, monkeypatch, owner)
    with pytest.raises(NotRun, match="reopen failed"):
        act.retrigger("start")
    assert owner.calls == ["closed", "open", "open"]  # the reopen was tried once more
    assert "NOT CLEANED: ivgenich/ddra-scratch-pytest#1 may still be closed" in capsys.readouterr().err
    act2 = _act(tmp_path, monkeypatch, _Owner())
    monkeypatch.setattr(waits, "pr_state", lambda cfg, repo, pr, wanted, timeout: "closed")
    with pytest.raises(NotRun, match="open again"):
        act2.retrigger("start")
    assert act2.record["not_cleaned"]


def test_ctrl_c_between_close_and_reopen_still_reopens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _Owner(interrupt=True)
    act = _act(tmp_path, monkeypatch, owner)
    with pytest.raises(KeyboardInterrupt):
        act.retrigger("start")
    assert owner.calls == ["closed", "open", "open"]
    assert "not_cleaned" not in act.record  # the second reopen worked


def test_a_stray_run_before_the_trigger_is_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _Owner()
    act = _act(tmp_path, monkeypatch, owner)
    monkeypatch.setattr(waits, "runs_now", lambda url, repo, pr: True)
    with pytest.raises(NotRun, match="stray"):
        act.retrigger("start")
    assert owner.calls == []


# --- no run: NOT RUN only when the delivery never reached the service ---


def test_no_run_is_not_run_only_without_the_delivery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    act = _act(tmp_path, monkeypatch, _Owner(), sid="05")
    act._rec["events"]["start"] = {"head": BASE_HEAD, "closed_ts": 100.0}
    monkeypatch.setattr(waits, "run_for_head", lambda *a, **k: None)
    monkeypatch.setattr(dbreads, "deliveries", lambda *a, **k: 0)
    with pytest.raises(NotRun, match="never reached the service"):
        act.wait_run("start")
    monkeypatch.setattr(dbreads, "deliveries", lambda *a, **k: 1)
    with pytest.raises(Stop, match="reached the service") as stopped:
        act.wait_run("start")
    assert not isinstance(stopped.value, NotRun)  # ddra's failure: FAIL


def test_no_run_after_dependabots_new_head_is_a_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    act = _act(tmp_path, monkeypatch, _Owner(), sid="05")
    monkeypatch.setattr(waits, "fresh_head", lambda *a, **k: None)
    with pytest.raises(NotRun, match="Dependabot did not act"):
        act.recreate("recreate")
    act._rec["events"]["recreate"] = {"head": "c" * 40}
    monkeypatch.setattr(waits, "run_for_head", lambda *a, **k: None)
    with pytest.raises(Stop, match="no run started") as stopped:
        act.wait_run("recreate")
    assert not isinstance(stopped.value, NotRun)


def test_a_run_without_instance_id_is_a_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    act = _act(tmp_path, monkeypatch, _Owner())
    act._rec["events"]["start"] = {"head": BASE_HEAD}
    monkeypatch.setattr(waits, "run_for_head", lambda *a, **k: {"run_id": RUN})
    monkeypatch.setattr(dbreads, "instance", lambda url, run: None)
    with pytest.raises(Stop, match="no instance id") as stopped:
        act.wait_run("start")
    assert not isinstance(stopped.value, NotRun)


# --- NOT RUN is never FAIL ---


def test_not_run_is_its_own_result_and_stays_off_the_cases() -> None:
    rec = {"not_run": "Dependabot did not act on `@dependabot recreate` within 30 minutes", "pr": "https://x/pull/1"}
    v = verdicts.verdict(SCENARIOS["05"], rec, BOT)
    assert v["result"] == "NOT RUN"
    assert "Dependabot did not act" in v["reason"]
    entry = {"id": "05", "title": "t", "expected": "e", "skipped": False, "record": rec, "verdict": v}
    doc = record.document({}, [entry], BOT)
    assert doc["cases"] == []
    assert doc["not_tested_live"] == [f"e2e s05: NOT RUN, {rec['not_run']}"]


def test_the_driver_records_not_run_and_closes_the_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    act = _act(tmp_path, monkeypatch, _Owner(), sid="05")
    act.hooks.allow = hook_filter.Allow(repo="ivgenich/ddra-scratch-pytest", branch_has="x", prs={1})

    def play(a: Any, sc: Any) -> None:
        raise NotRun("Dependabot did not act on `@dependabot recreate` within 30 minutes")

    monkeypatch.setitem(plays.PLAYS, "05", play)
    monkeypatch.setattr(LiveActions, "begin", lambda self: None)
    monkeypatch.setattr(LiveActions, "capture", lambda self, label: None)
    monkeypatch.setattr(LiveActions, "finish", lambda self, r, m: None)
    monkeypatch.setattr(matrix, "QUIET_S", 0.0)
    matrix._github(SCENARIOS["05"], act, matrix.Paths(tmp_path, "s"))
    assert act.record["not_run"].startswith("Dependabot did not act")
    assert "stopped" not in act.record
    assert act.hooks.allow.repo == ""  # closed before any cleanup (scenario 8's reopen) can send a webhook
    assert verdicts.verdict(SCENARIOS["05"], act.record, BOT)["result"] == "NOT RUN"


def test_the_dry_run_shows_the_new_trigger() -> None:
    text = "\n".join(dry.run(select("1,5"), 3.0, "mac", out=lambda _: None))
    assert "closes the PR and reopens it" in text
    assert text.count("@dependabot recreate") == 1

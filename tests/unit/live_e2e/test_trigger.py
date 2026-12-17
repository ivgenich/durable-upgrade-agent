"""Run 2's trigger and counting, without the network: a run starts by close and reopen; a scenario whose trigger
never happened is NOT RUN, not FAIL; this scenario's proposal is told from earlier ones by the run instance."""

from pathlib import Path
from typing import Any

import pytest

from ddra.approval import outcome, proposal
from scripts.live_e2e import actions, dry, hook_filter, matrix, ours, plays, record, verdicts, waits
from scripts.live_e2e.actions import NotRun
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
    monkeypatch.setattr(waits, "list_all", lambda gh, path: raw)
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
        parts = 2 if sc.id == "11" else 1
        assert text.count("closes the PR and reopens it") == parts, sc.id
        assert ("@dependabot recreate" in text) == (sc.id == "05"), sc.id


class _Owner:
    def __init__(self, reopen_fails: bool = False) -> None:
        self.calls: list[str] = []
        self.reopen_fails = reopen_fails

    def set_state(self, repo: str, pr: int, state: str) -> None:
        self.calls.append(state)
        if state == "open" and self.reopen_fails:
            raise RuntimeError("gh api: exit 1: HTTP 422: the head branch was deleted")

    def comment(self, repo: str, pr: int, body: str) -> dict[str, Any]:
        self.calls.append(body)
        return {"comment_id": 5, "created_at": "x", "login": "ivgenich"}


def _act(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner: _Owner, sid: str = "07") -> LiveActions:
    from scripts.live_e2e import env, procs

    sc = SCENARIOS[sid]
    hooks = hook_filter.FilterServer(0, "http://127.0.0.1:9/", tmp_path / "h.jsonl")
    hooks.server_close()
    app = env.App("1", "slug", tmp_path / "k", tmp_path / "s", tmp_path / "u")
    act = LiveActions(
        sc, LANES[sc.lane], app, procs.Service(0, tmp_path, tmp_path, tmp_path), hooks, 0.01, tmp_path, "s"
    )
    act.owner = owner  # type: ignore[assignment]
    act._url, act._pr = "postgresql://x/y", 1
    monkeypatch.setattr(waits, "head", lambda cfg, repo, pr: "a" * 40)
    monkeypatch.setattr(waits, "runs_now", lambda url, repo, pr: False)
    monkeypatch.setattr(waits, "pr_state", lambda cfg, repo, pr, wanted, timeout: "open")
    return act


def test_retrigger_closes_then_reopens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _Owner()
    act = _act(tmp_path, monkeypatch, owner)
    assert act.retrigger("start") == "a" * 40
    assert owner.calls == ["closed", "open"]
    assert act.record["events"]["start"]["state"] == "open"


def test_a_failed_reopen_is_loud_and_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    act = _act(tmp_path, monkeypatch, _Owner(reopen_fails=True))
    with pytest.raises(NotRun, match="could not be reopened"):
        act.retrigger("start")
    assert "NOT CLEANED: ivgenich/ddra-scratch-pytest#1 may still be closed" in capsys.readouterr().err
    assert act.record["not_cleaned"]
    monkeypatch.setattr(waits, "pr_state", lambda cfg, repo, pr, wanted, timeout: "closed")
    act2 = _act(tmp_path, monkeypatch, _Owner())
    monkeypatch.setattr(waits, "pr_state", lambda cfg, repo, pr, wanted, timeout: "closed")
    with pytest.raises(NotRun, match="open again"):
        act2.retrigger("start")


def test_a_stray_run_before_the_trigger_is_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _Owner()
    act = _act(tmp_path, monkeypatch, owner)
    monkeypatch.setattr(waits, "runs_now", lambda url, repo, pr: True)
    with pytest.raises(NotRun, match="stray"):
        act.retrigger("start")
    assert owner.calls == []  # nothing was closed


def test_no_run_and_no_dependabot_action_are_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    act = _act(tmp_path, monkeypatch, _Owner(), sid="05")
    act._rec["events"]["start"] = {"head": "a" * 40}
    monkeypatch.setattr(waits, "run_for_head", lambda *a, **k: None)
    with pytest.raises(NotRun, match="no run started"):
        act.wait_run("start")
    monkeypatch.setattr(waits, "fresh_head", lambda *a, **k: None)
    with pytest.raises(NotRun, match="Dependabot did not act"):
        act.recreate("recreate")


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

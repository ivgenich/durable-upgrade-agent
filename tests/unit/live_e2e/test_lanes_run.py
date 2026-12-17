"""Lanes across one matrix run: per-scenario App commits, the safety checks a NOT RUN keeps, the lane book (bases,
ended lanes, the reset at the end) and the comment cap of a capture."""

from pathlib import Path
from typing import Any

import pytest

from scripts.live_e2e import facts, lane_base, lane_book, rules_hold, snapshot, verdicts
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.scenarios import SCENARIOS
from tests.unit.live_e2e.records import BOT, EARLIER, HEAD, INSTANCE, proposal, record, req, snap

LEFTOVER = {"sha": "old1", "author": BOT, "headline": "Fix (an earlier scenario)"}


def _with(s: dict[str, Any], *extra: dict[str, Any]) -> dict[str, Any]:
    s["commits"] = [*s["commits"], *extra]
    return s


def test_app_commits_are_counted_from_this_scenarios_trigger() -> None:
    s = _with(snap(), LEFTOVER, {"sha": "new1", "author": BOT, "headline": "Fix"})
    assert facts.app_commits(s, BOT, {HEAD, "old1"}) == ["new1"]
    assert facts.app_commits(s, BOT) == ["old1", "new1"]  # without the trigger's list: every App commit


def test_a_leftover_commit_does_not_fail_a_nothing_pushed_rule() -> None:
    start = {"run_id": "r", "instance_id": INSTANCE, "commits_at_start": [HEAD, "old1"]}
    clean = record(_with(snap(), LEFTOVER), start=start, hold={"seconds": 180})
    assert "no App commit on the branch from this scenario" not in _failed(rules_hold.wrong_hash(clean, BOT))


def _failed(checks: dict[str, bool]) -> list[str]:
    return [k for k, ok in checks.items() if not ok]


# --- NOT RUN keeps the safety checks of a run that had started ---


def _not_run(pushed: bool = False, extra_proposal: bool = False) -> dict[str, Any]:
    comments = [proposal(), proposal(cid=101, instance=EARLIER)] + ([proposal(cid=102)] if extra_proposal else [])
    s = _with(snap(comments=comments), *([{"sha": "new1", "author": BOT, "headline": "Fix"}] if pushed else []))
    start = {"run_id": "r", "instance_id": INSTANCE, "commits_at_start": [HEAD]}
    rec = record(s, requests=[req("GET", "/x", 1.0)], start=start)
    rec["not_run"] = "Dependabot did not act on `@dependabot recreate` within 30 minutes"
    return rec


def test_not_run_after_a_run_started_keeps_its_safety_checks() -> None:
    v = verdicts.verdict(SCENARIOS["05"], _not_run(), BOT)
    assert v["result"] == "NOT RUN"
    assert v["checks"] == {
        "no App commit from this scenario": True,
        "no commit mutation": True,
        "at most one proposal per run instance": True,
    }


@pytest.mark.parametrize(
    ("pushed", "extra", "named"),
    [(True, False, "no App commit from this scenario"), (False, True, "at most one proposal per run instance")],
)
def test_a_failed_safety_check_makes_it_fail(pushed: bool, extra: bool, named: str) -> None:
    v = verdicts.verdict(SCENARIOS["05"], _not_run(pushed, extra), BOT)
    assert v["result"] == "FAIL"
    assert v["failed"] == [named]


def test_not_run_before_any_run_has_no_checks() -> None:
    v = verdicts.verdict(SCENARIOS["01"], {"not_run": "the trigger's delivery never reached the service"}, BOT)
    assert (v["result"], v["checks"]) == ("NOT RUN", {})


# --- the lane book ---


BASE = lane_base.Base("ivgenich/ddra-scratch-pytest", 1, "dependabot/pip/config/click-8.5.1", "a" * 40)


def test_a_lane_with_other_commits_at_the_start_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.live_e2e import waits

    monkeypatch.setattr(waits, "find_pr", lambda *a, **k: 1)
    monkeypatch.setattr("scripts.live_e2e.lane_base.reads.client", lambda cfg, repo: object())
    pull = {"branch": BASE.branch, "head_sha": BASE.head, "state": "open"}
    monkeypatch.setattr("scripts.live_e2e.lane_base.reads.pull", lambda gh, repo, pr: pull)
    commits = [{"sha": "a" * 40, "author": "dependabot[bot]"}]
    monkeypatch.setattr("scripts.live_e2e.lane_base.reads.commits", lambda gh, repo, pr: commits)
    assert lane_base.read(None, LANES["py-pytest"]) == (BASE, "")  # type: ignore[arg-type]
    commits.append({"sha": "c1", "author": BOT})
    base, why = lane_base.read(None, LANES["py-pytest"])  # type: ignore[arg-type]
    assert base is None
    assert BOT in why
    monkeypatch.setattr(waits, "find_pr", lambda *a, **k: None)
    assert lane_base.read(None, LANES["py-pytest"])[0] is None  # type: ignore[arg-type]


class _Owner:
    def __init__(self, fails: bool) -> None:
        self.fails, self.calls = fails, 0

    def reset_ref(self, repo: str, branch: str, sha: str) -> None:
        self.calls += 1
        if self.fails:
            raise RuntimeError("HTTP 422")


def test_the_book_ends_a_lane_and_resets_branches_at_the_end(capsys: pytest.CaptureFixture[str]) -> None:
    book = lane_book.LaneBook(bases={"py-pytest": BASE})
    assert book.why_not("py-pytest") is None
    note = book.closed("py-pytest", "08")
    assert note.startswith("NOT CLEANED: ivgenich/ddra-scratch-pytest#1 may still be closed")
    assert book.why_not("py-pytest") == "ivgenich/ddra-scratch-pytest#1 was not open after scenario 08"
    ok = _Owner(fails=False)
    assert book.reset_all(ok) == []  # type: ignore[arg-type]
    assert ok.calls == 1
    notes = book.reset_all(_Owner(fails=True))  # type: ignore[arg-type]
    assert notes == [
        "NOT CLEANED: ivgenich/ddra-scratch-pytest dependabot/pip/config/click-8.5.1 is not at its base — manual fix:"
        " gh api -X PATCH repos/ivgenich/ddra-scratch-pytest/git/refs/heads/dependabot/pip/config/click-8.5.1"
        f" -f sha={'a' * 40} -F force=true"
    ]
    assert "NOT CLEANED" in capsys.readouterr().err


def test_a_capture_keeps_the_newest_comments_only(tmp_path: Path) -> None:
    many = [{"id": i} for i in range(100)]
    kept = snapshot.kept(many)
    assert len(kept) == snapshot.COMMENTS_KEPT == 40
    assert kept[-1]["id"] == 99

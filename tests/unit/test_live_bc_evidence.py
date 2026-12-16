"""The live check (b)/(c) verdict: the installation's permission at the approval, the order of the approval's
webhook, poll copy and state change, the activity read before the write, the model log, and the status retries."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ddra.agent.mock_provider import MockProvider, final_turn
from ddra.github.errors import RateLimitedError, UnclearResponseError
from scripts.live_bc import evidence
from scripts.live_bc.reqlog import _hook
from scripts.live_bc.service import LoggedProvider

BOT = "app[bot]"
READ = {"issues": "read", "contents": "write"}


def _data(
    *, installed_at_approval: str = "read", hook_at: str = "20:28:38", poll_at: str = "20:28:51"
) -> dict[str, Any]:
    """Shaped like results/live/live-checks-bc-*.json: the approval is posted at 20:28:34, the run moves at 20:28:41."""
    inbox = [
        {
            "delivery_id": "d-1",
            "event": "issue_comment",
            "comment_id": "9",
            "received_at": f"2026-12-16 {hook_at}+00:00",
        },
        {
            "delivery_id": "poll:issue_comment:9:x",
            "event": "issue_comment",
            "comment_id": "9",
            "received_at": f"2026-12-16 {poll_at}+00:00",
        },
    ]
    last = {
        "at": "2026-12-16T20:29:12+00:00",
        "installation_permissions": READ,
        "comments": [
            {"id": 8, "user": BOT, "created_at": "2026-12-16T19:29:35Z", "first_line": "<!-- ddra:proposal -->"},
            {
                "id": 9,
                "user": "owner",
                "created_at": "2026-12-16T20:28:34Z",
                "first_line": "/ddra approve 7afa8837053b",
            },
        ],
        "commits": [{"author": "dependabot[bot]"}, {"author": BOT}],
        "db": {
            "inbox": inbox,
            "audit": [
                {"kind": "transition", "at": "2026-12-16 19:29:34+00:00"},
                {"kind": "evidence", "at": "2026-12-16 20:28:36+00:00"},
                {"kind": "transition", "at": "2026-12-16 20:28:41+00:00"},
            ],
            "ledger": [{"kind": "COMMIT", "status": "CONFIRMED", "attempts": 2}],
        },
    }
    phase1 = {"at": "2026-12-16T20:28:44+00:00", "installation_permissions": {"issues": installed_at_approval}}
    preflight = {"at": "2026-12-16T19:27:50+00:00", "installation_permissions": READ}
    return {"preflight": preflight, "snapshots": [phase1, last]}


def test_b_passes_when_the_webhook_comes_before_the_poll_copy_and_the_state_change() -> None:
    b = evidence.check_b(_data(), BOT)
    assert b["installation_issues_at_approval"] == {"before": "read", "after": "read"}
    assert b["approval_comment_id"] == 9
    assert b["run_state_change_after_approval_at"] == "2026-12-16T20:28:41+00:00"
    assert b["pass"]


def test_b_uses_the_installation_permission_at_the_approval() -> None:
    b = evidence.check_b(_data(installed_at_approval="write"), BOT)
    assert b["installation_issues_at_approval"] == {"before": "read", "after": "write"}
    assert not b["pass"]
    no_preflight = _data()
    del no_preflight["preflight"]
    assert evidence.check_b(no_preflight, BOT)["installation_issues_at_approval"]["before"] is None
    assert not evidence.check_b(no_preflight, BOT)["pass"]


def test_b_fails_when_the_poll_copy_arrives_before_the_webhook() -> None:
    b = evidence.check_b(_data(hook_at="20:28:55", poll_at="20:28:39"), BOT)
    assert not b["webhook_before_poll_copy"]
    assert not b["pass"]


def test_b_fails_when_the_run_moved_before_the_webhook() -> None:
    b = evidence.check_b(_data(hook_at="20:28:42", poll_at="20:28:51"), BOT)
    assert b["webhook_before_poll_copy"]
    assert not b["webhook_before_state_change"]
    assert not b["pass"]


def test_b_fails_without_a_webhook_copy_of_the_approval() -> None:
    data = _data()
    data["snapshots"][-1]["db"]["inbox"] = [
        i for i in data["snapshots"][-1]["db"]["inbox"] if i["delivery_id"] != "d-1"
    ]
    b = evidence.check_b(data, BOT)
    assert b["approval_webhook_deliveries"] == 0
    assert not b["pass"]


def _req(ts: float, phase: str, path: str, mutation: str | None = None) -> dict[str, Any]:
    return {"ts": ts, "phase": phase, "method": "POST" if mutation else "GET", "path": path, "mutation": mutation}


ACTIVITY = "/repos/o/r/activity"


def test_c_needs_the_activity_read_before_the_write() -> None:
    good = [_req(1.0, "2", ACTIVITY), _req(2.0, "2", "/graphql", "createCommitOnBranch")]
    c = evidence.check_c(_data(), good, BOT)
    assert c["phase2_activity_read_before_write"]
    assert c["pass"]
    late = [_req(1.0, "2", "/graphql", "createCommitOnBranch"), _req(2.0, "2", ACTIVITY)]
    c = evidence.check_c(_data(), late, BOT)
    assert c["phase2_activity_reads"] == 1
    assert not c["phase2_activity_read_before_write"]
    assert not c["pass"]


def test_the_model_log_names_the_provider_class_and_counts_calls(tmp_path: Path, monkeypatch: Any) -> None:
    log = tmp_path / "model.jsonl"
    monkeypatch.setenv("DDRA_BC_PHASE", "1")
    provider = LoggedProvider(MockProvider([final_turn("a"), final_turn("b")]), log)
    provider.complete(system="", tools=[], messages=[])
    monkeypatch.setenv("DDRA_BC_PHASE", "2")
    provider.complete(system="", tools=[], messages=[{"role": "assistant", "content": []}])
    found = evidence.model_calls(log)
    assert found["provider_classes"] == ["MockProvider"]
    assert found["calls"] == 2
    assert found["calls_by_phase"] == {"1": 1, "2": 1}
    assert evidence.model_calls(tmp_path / "missing.jsonl")["calls"] == 0


def test_poll_retries_unclear_answers_and_rate_limits(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setattr("scripts.live_bc.evidence.time.sleep", lambda s: None)
    answers: list[Any] = [UnclearResponseError("timeout"), RateLimitedError(1.0), None, 7]

    def step() -> int | None:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]

    assert evidence.poll(step, timeout=60, interval=0, waiting="nothing yet") == 7
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 3
    for line in lines:  # each line starts with a UTC timestamp
        assert datetime.fromisoformat(line.split(" ")[0]).utcoffset() == timedelta(0)
    assert "unclear GitHub answer" in lines[0]
    assert "rate limited" in lines[1]
    assert lines[2].endswith("nothing yet")


def test_poll_gives_up_at_the_timeout(monkeypatch: Any) -> None:
    monkeypatch.setattr("scripts.live_bc.evidence.time.sleep", lambda s: None)
    assert evidence.poll(lambda: None, timeout=0, interval=0, waiting="x") is None


def test_the_request_log_takes_a_named_phase(tmp_path: Path, monkeypatch: Any) -> None:
    log = tmp_path / "req.jsonl"
    monkeypatch.setenv("DDRA_BC_PHASE", "1")
    response = httpx.Response(200, request=httpx.Request("GET", "https://api.github.com/repos/o/r/issues/2/comments"))
    _hook(log, "approve-line")(response)
    _hook(log)(response)
    phases = [json.loads(line)["phase"] for line in log.read_text().splitlines()]
    assert phases == ["approve-line", "1"]


@pytest.mark.parametrize("text", ["2026-12-16T20:28:34Z", "2026-12-16 20:28:38.348952+00:00"])
def test_both_time_formats_are_read(text: str) -> None:
    assert evidence._when(text).tzinfo is not None

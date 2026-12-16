"""The whole-PR run with an approval that lands while the service is down, after the deadline (steps stubbed, the
decision read from the fake GitHub, the real wait loop). On restart the run must end approval_timeout and not push;
an approval in time still reaches the push."""

import base64
from collections.abc import Iterator
from typing import Any

import pytest
from dbos import DBOS

from ddra.approval.decision import find_decision
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from ddra.workflows import waits
from tests.unit.approval.conftest import BASE, BOT, World
from tests.unit.approval.conftest import world as world  # the fake GitHub with writers (fixture)
from tests.unit.test_handover_wiring import ROUND, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

REPO = "acme/widget"


@pytest.fixture
def flow(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]], world: World) -> dict[str, Any]:
    """Gates pass; the proposal and the decision go to the fake; the clock and recv are scripted per test."""
    sha = ROUND["patch_sha256"]
    state: dict[str, Any] = {"published": 0}
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": [], "where": []})
    monkeypatch.setattr(wf, "repair_round", lambda spec: {**ROUND, "patch": {"src/a.js": _b64(BASE["src/a.js"])}})

    def post(*_a: Any, **_k: Any) -> int:
        body = f"<!-- ddra:proposal run=r sha={sha} -->\nproposed repair (not pushed yet)\n"
        return world.fake.add_comment(1, body, user=BOT).id

    def decision(
        repo: str, pr: int, cid: int, patch_sha: str, head: str, last_wins: bool = False, deadline_s: Any = None
    ) -> dict[str, Any]:
        extra = {"deadline_s": deadline_s} if deadline_s is not None else {}  # what the workflow passed, as it is
        d = find_decision(world.gh, REPO, 1, proposal_comment_id=cid, patch_sha256=patch_sha,
                          expected_head=world.head, last_wins=last_wins, **extra)  # fmt: skip
        return {"kind": d.kind, "by": d.by, "reason": d.reason}

    def publish(*_a: Any) -> dict[str, Any]:
        state["published"] += 1
        return {"status": "REJECTED", "reason": "test stops here"}

    monkeypatch.setattr(s, "post_proposal_step", post)
    monkeypatch.setattr(s, "decision_step", decision)
    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(wf, "_superseded", lambda run_id, *a: {"state": "SUPERSEDED", "reason": a[-1]})
    state["sha"] = sha
    return state


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def _script(monkeypatch: pytest.MonkeyPatch, world: World, sha: str, *, down_s: float) -> None:
    """The opening wait: the service is down for `down_s`; meanwhile alice approves (dated by GitHub's clock)."""
    clock: Iterator[float] = iter([0.0, 1.0, down_s, down_s + 1])
    monkeypatch.setattr(waits, "now_step", lambda: next(clock))

    def recv(topic: str, timeout_seconds: float) -> None:
        world.fake.state.advance(down_s)
        world.fake.add_comment(1, f"/ddra approve {sha[:12]}", user="alice")

    monkeypatch.setattr(DBOS, "recv", recv)


def test_an_approval_after_the_deadline_ends_approval_timeout_without_a_push(
    monkeypatch: pytest.MonkeyPatch, flow: dict[str, Any], world: World
) -> None:
    _script(monkeypatch, world, flow["sha"], down_s=wf.APPROVAL_DEADLINE_S * 3)
    result = _run()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "approval_timeout")
    assert flow["published"] == 0


def test_an_approval_in_time_still_reaches_the_push(
    monkeypatch: pytest.MonkeyPatch, flow: dict[str, Any], world: World
) -> None:
    _script(monkeypatch, world, flow["sha"], down_s=3600.0)
    result = _run()
    assert result["reason"] == "branch_moved"  # the stubbed publish answered REJECTED: the push was tried
    assert flow["published"] == 1

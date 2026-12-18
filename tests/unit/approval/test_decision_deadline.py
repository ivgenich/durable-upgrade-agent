"""An approval counts only if GitHub dated it at or before the deadline (the proposal's created_at + deadline_s).

A run whose service was down past the deadline must not push on restart because an approval landed late.
"""

from datetime import datetime

from ddra.approval.decision import Decision, find_decision
from tests.unit.approval.conftest import PATCH_SHA, REPO, World

WEEK = 7 * 24 * 3600.0


def decide(world: World, pid: int, deadline_s: float | None, *, last_wins: bool = False) -> Decision:
    return find_decision(
        world.gh,
        REPO,
        1,
        proposal_comment_id=pid,
        patch_sha256=PATCH_SHA,
        expected_head=world.head,
        last_wins=last_wins,
        deadline_s=deadline_s,
    )


def _gap(world: World, pid: int, cid: int) -> float:
    by_id = {c.id: c.created_at for c in world.fake.repo(REPO).comments[1]}
    return (datetime.fromisoformat(by_id[cid]) - datetime.fromisoformat(by_id[pid])).total_seconds()


def test_an_approval_in_time_counts(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="alice")
    assert decide(world, pid, WEEK).kind == "approved"


def test_an_approval_after_the_deadline_does_not_count(world: World) -> None:
    pid = world.propose()
    world.fake.state.advance(WEEK + 3600)  # the service was down; the week passed
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="alice")
    decision = decide(world, pid, WEEK)
    assert decision.kind == "pending"
    assert "after the approval deadline" in decision.ignored[0]


def test_the_deadline_second_itself_still_counts(world: World) -> None:
    pid = world.propose()
    cid = world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="alice").id
    gap = _gap(world, pid, cid)
    assert decide(world, pid, gap).kind == "approved"
    assert decide(world, pid, gap - 1).kind == "pending"


def test_the_recheck_keeps_the_approval_in_time_and_ignores_a_late_one(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="alice")
    world.fake.state.advance(WEEK + 3600)
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:16]}", user="mona")
    decision = decide(world, pid, WEEK, last_wins=True)
    assert (decision.kind, decision.by) == ("approved", "alice")


def test_a_late_reject_still_stops_the_run(world: World) -> None:
    pid = world.propose()
    world.fake.state.advance(WEEK + 3600)
    world.fake.add_comment(1, "/ddra reject", user="alice")
    assert decide(world, pid, WEEK).kind == "rejected"


def test_a_comment_edited_into_an_approval_after_the_deadline_does_not_count(world: World) -> None:
    """V-H1: GitHub keeps created_at on an edit, so the edit time (updated_at) decides."""
    pid = world.propose()
    cid = world.fake.add_comment(1, "looks fine, will approve later", user="alice").id
    world.fake.state.advance(WEEK + 3600)
    world.fake.edit_external_comment(1, cid, f"/ddra approve {PATCH_SHA[:12]}")
    decision = decide(world, pid, WEEK)
    assert decision.kind == "pending"
    assert "after the approval deadline" in decision.ignored[0]


def test_a_comment_edited_into_an_approval_in_time_still_does_not_count(world: World) -> None:
    """Any edited approval is refused: REST does not say who edited it (approval/decision.py)."""
    pid = world.propose()
    cid = world.fake.add_comment(1, "looks fine, will approve later", user="alice").id
    world.fake.edit_external_comment(1, cid, f"/ddra approve {PATCH_SHA[:12]}")
    assert decide(world, pid, WEEK).kind == "pending"

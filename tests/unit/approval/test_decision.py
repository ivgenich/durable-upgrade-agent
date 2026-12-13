from ddra.approval.decision import Decision, find_decision
from tests.unit.approval.conftest import OLD_SHA, PATCH_SHA, REPO, World


def decide(world: World, proposal_id: int) -> Decision:
    return find_decision(
        world.gh, REPO, 1, proposal_comment_id=proposal_id, patch_sha256=PATCH_SHA, expected_head=world.head
    )


def test_writer_approval_of_current_hash(world: World) -> None:
    pid = world.propose()
    assert decide(world, pid).kind == "pending"
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}\n", user="mona")
    decision = decide(world, pid)
    assert (decision.kind, decision.by) == ("approved", "mona")


def test_approval_of_old_hash_rejected(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {OLD_SHA[:12]}", user="alice")
    decision = decide(world, pid)
    assert decision.kind == "pending"
    assert "not current" in decision.ignored[0]


def test_short_prefix_does_not_count(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:11]}", user="alice")
    assert decide(world, pid).kind == "pending"


def test_approval_before_the_proposal_rejected(world: World) -> None:
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="alice")
    pid = world.propose()
    decision = decide(world, pid)
    assert decision.kind == "pending"
    assert "before the proposal" in decision.ignored[0]


def test_read_only_user_ignored(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA}", user="rita")
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA}", user="stranger")
    decision = decide(world, pid)
    assert decision.kind == "pending"
    assert all("no write access" in why for why in decision.ignored)


def test_bot_approval_ignored(world: World) -> None:
    pid = world.propose()
    world.fake.set_role("helper[bot]", "admin")
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="helper[bot]")
    decision = decide(world, pid)
    assert decision.kind == "pending"
    assert "bots" in decision.ignored[0]


def test_head_moved_is_stale(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="alice")
    world.fake.push_external("dependabot/npm_and_yarn/js-yaml-4.1.0")
    assert decide(world, pid).kind == "stale"


def test_proposal_for_other_patch_is_stale(world: World) -> None:
    pid = world.propose(OLD_SHA)
    assert decide(world, pid).kind == "stale"


def test_reject_command_from_writer(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, "/ddra reject flaky approach", user="rita")  # ignored: read only
    world.fake.add_comment(1, "/ddra reject", user="alice")
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")  # too late: first valid decides
    decision = decide(world, pid)
    assert (decision.kind, decision.by) == ("rejected", "alice")

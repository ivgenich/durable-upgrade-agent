import pytest

from ddra.approval.decision import STALE_COMMENTS, Decision, find_decision
from ddra.approval.proposal import render
from ddra.github import observe
from tests.unit.approval.conftest import BOT, OLD_SHA, PATCH_SHA, REPO, RUN, World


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


@pytest.mark.parametrize("tail", [" but wait", "\nbut wait for the release", " /ddra reject", "."])
def test_an_approval_with_more_text_after_the_hash_does_not_count(world: World, tail: str) -> None:
    """The command is the whole comment: a condition written after the hash must not be read as a plain yes."""
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}{tail}", user="mona")
    decision = decide(world, pid)
    assert decision.kind == "pending"
    assert "not a recognised command" in decision.ignored[0]


@pytest.mark.parametrize("part", [PATCH_SHA[1:20], PATCH_SHA[20:40], PATCH_SHA[-12:]])
def test_only_the_start_of_the_hash_names_the_patch(world: World, part: str) -> None:
    assert not PATCH_SHA.startswith(part)
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {part}", user="mona")
    decision = decide(world, pid)
    assert decision.kind == "pending"
    assert "not current" in decision.ignored[0]


def test_a_closed_pr_cannot_be_approved(world: World) -> None:
    """Same head, valid approval, but the PR is closed: stale, on the wait and on the re-check before the push."""
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    assert decide(world, pid).kind == "approved"
    world.fake.repo().pulls[1].state = "closed"
    for decision in (decide(world, pid), _recheck(world, pid)):
        assert (decision.kind, decision.reason) == ("stale", "PR is closed")


def test_a_reject_past_the_last_page_read_does_not_leave_the_approval_standing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Comments come oldest in front, so a cut list misses the newest: here, the reject. No decision then."""
    monkeypatch.setattr(observe, "PER_PAGE", 2)
    monkeypatch.setattr(observe, "MAX_PAGES", 2)
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    assert _recheck(world, pid).kind == "approved"
    for text in ("one", "two", "/ddra reject"):
        world.fake.add_comment(1, text, user="mona")
    for decision in (decide(world, pid), _recheck(world, pid)):
        assert decision.kind == "stale"
        assert decision.reason.startswith(STALE_COMMENTS)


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


def _recheck(world: World, proposal_id: int) -> Decision:
    return find_decision(
        world.gh,
        REPO,
        1,
        proposal_comment_id=proposal_id,
        patch_sha256=PATCH_SHA,
        expected_head=world.head,
        last_wins=True,
    )


def test_the_recheck_sees_a_reject_after_the_approval(world: World) -> None:
    """R1-03: the read just before the push lets a later reject stop it; the first read still stops at the approval."""
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    world.fake.add_comment(1, "/ddra reject", user="mona")
    assert decide(world, pid).kind == "approved"
    assert (_recheck(world, pid).kind, _recheck(world, pid).by) == ("rejected", "mona")


def test_the_recheck_drops_an_approval_whose_writer_lost_access(world: World) -> None:
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    assert _recheck(world, pid).kind == "approved"
    world.fake.set_role("mona", "read")
    assert _recheck(world, pid).kind == "pending"


# Stale approvals (live 2026-12-16). A fresh database gives a new run the same run id, and the same model output the
# same patch hash. Only a reply posted after THIS run instance's proposal may count.
OLD_INSTANCE = "0ld0000000000001"


def test_an_earlier_runs_proposal_with_the_same_run_id_and_hash_is_not_adopted(world: World) -> None:
    """ddra-scratch#2: the old proposal (ddra-9's marker, no instance id) and its `/ddra approve` reply were found
    and counted by a new run on a fresh database, which then pushed. Now the new run posts its own proposal."""
    old = world.fake.add_comment(1, render(RUN, PATCH_SHA, "d\n"), user=BOT)  # ddra-9's marker, no instance
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    other = world.propose(instance=OLD_INSTANCE)  # an earlier run that did have an instance id
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="alice")
    world.fake.add_comment(1, "/ddra reject", user="alice")
    pid = world.propose()
    assert pid not in (old.id, other)
    for check in (decide, _recheck):  # the wait and the re-check right before the push
        decision = check(world, pid)
        assert decision.kind == "pending", decision
        assert len(decision.ignored) == 3
        assert all("before the proposal" in why for why in decision.ignored)
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    assert (decide(world, pid).kind, _recheck(world, pid).kind) == ("approved", "approved")


def test_an_earlier_runs_proposal_under_another_run_id_is_not_adopted(world: World) -> None:
    """ddra-scratch#5: the old proposal came from run `...:g1`; the new run (fresh database) is `...` with no
    suffix, so the markers differ, it posted a new proposal and the old approval did not count."""
    world.propose(run=f"{RUN}:g1", instance=OLD_INSTANCE)
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    pid = world.propose()
    assert len(world.fake.journal.writes_of("comment")) == 2
    assert decide(world, pid).kind == "pending"
    assert _recheck(world, pid).kind == "pending"


def test_a_crash_and_resume_keeps_an_approval_given_before_the_crash(world: World) -> None:
    """The same run instance after a crash (same row, same instance id) finds its own proposal again, so an approval
    given to it before the crash still counts, at the wait and at the re-check."""
    pid = world.propose()
    world.fake.add_comment(1, f"/ddra approve {PATCH_SHA[:12]}", user="mona")
    again = world.propose()  # the post step run again after the crash: found by its marker, not posted twice
    assert again == pid
    assert len(world.fake.journal.writes_of("comment")) == 1
    assert (decide(world, pid).kind, _recheck(world, pid).kind) == ("approved", "approved")


def test_an_old_comment_edited_into_an_approval_later_does_not_count(world: World) -> None:
    """GitHub keeps created_at on an edit: a comment written before this run's proposal and edited into an approve
    command after it is still older than the proposal."""
    note = world.fake.add_comment(1, "will look at this later", user="mona")
    pid = world.propose()
    world.fake.edit_external_comment(1, note.id, f"/ddra approve {PATCH_SHA[:12]}")
    assert decide(world, pid).kind == "pending"
    assert _recheck(world, pid).kind == "pending"

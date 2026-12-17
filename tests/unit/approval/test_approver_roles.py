"""Who may approve, with fixture users on the fake GitHub: what e2e scenario 06 checks live with a second account.

The users: a non-writer (read and triage), a writer who is not the owner, the owner (admin), a bot with write
access, and users whose permission changed after the proposal. Both decision paths are covered: the `/ddra approve`
comment (approval/decision.py), at the wait and at the re-check right before the push (`last_wins`), and the PR
review after the push (github/observe.py review_state). Permission is read from GitHub each time a decision is read,
never from the comment or from an earlier read.
"""

import pytest

from ddra.approval.decision import Decision, find_decision
from ddra.github.observe import review_state
from tests.unit.approval.conftest import PATCH_SHA, REPO, World

OWNER = "acme"  # the account that owns acme/widget
APPROVE = f"/ddra approve {PATCH_SHA[:12]}"


@pytest.fixture
def users(world: World) -> World:
    world.fake.set_role(OWNER, "admin")
    world.fake.set_role("wanda", "write")  # a writer, not the owner
    world.fake.set_role("rita", "read")
    world.fake.set_role("tom", "triage")
    world.fake.set_role("helper[bot]", "write")  # another App with write access
    world.fake.set_role("deploy-user", "write")  # a machine user: a plain User account, no [bot] suffix
    return world


def decide(
    world: World, proposal_id: int, *, last_wins: bool = False, approvers: frozenset[str] | None = None
) -> Decision:
    return find_decision(
        world.gh,
        REPO,
        1,
        proposal_comment_id=proposal_id,
        patch_sha256=PATCH_SHA,
        expected_head=world.head,
        last_wins=last_wins,
        approvers=approvers,
    )


@pytest.mark.parametrize("login", ["rita", "tom", "nobody"])
def test_a_non_writer_cannot_approve(users: World, login: str) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user=login)
    decision = decide(users, pid)
    assert decision.kind == "pending"
    assert len(decision.ignored) == 1
    assert decision.ignored[0].endswith(f"by {login}: no write access")


@pytest.mark.parametrize("login", ["wanda", OWNER])
def test_a_writer_who_is_not_the_owner_and_the_owner_both_approve(users: World, login: str) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user=login)
    assert (decide(users, pid).kind, decide(users, pid).by) == ("approved", login)
    assert decide(users, pid, last_wins=True).kind == "approved"  # and the re-check before the push agrees


def test_a_bot_with_write_access_cannot_approve(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="helper[bot]")
    decision = decide(users, pid)
    assert decision.kind == "pending"
    assert "bots cannot decide" in decision.ignored[0]


def test_a_non_writers_approval_next_to_a_writers_does_not_decide(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="rita")
    users.fake.add_comment(1, APPROVE, user="wanda")
    decision = decide(users, pid)
    assert (decision.kind, decision.by) == ("approved", "wanda")
    assert "rita: no write access" in decision.ignored[0]


def test_a_non_writers_reject_does_not_stop_the_push(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="wanda")
    users.fake.add_comment(1, "/ddra reject", user="rita")
    assert decide(users, pid, last_wins=True).kind == "approved"


def test_a_writer_who_loses_write_access_after_approving_no_longer_counts(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="wanda")
    assert decide(users, pid).kind == "approved"  # the wait sees it
    users.fake.set_role("wanda", "read")  # access taken away before the push
    again = decide(users, pid, last_wins=True)
    assert again.kind == "pending"  # the run ends approval_withdrawn instead of pushing
    assert "wanda: no write access" in again.ignored[0]


def test_a_user_given_write_access_after_commenting_counts_when_read_again(users: World) -> None:
    """Permission is read when the decision is read: an approval posted after the proposal by a user who has write
    access by then counts. Only comments posted after this run's proposal are read at all."""
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="rita")
    assert decide(users, pid).kind == "pending"
    users.fake.set_role("rita", "write")
    assert (decide(users, pid).kind, decide(users, pid).by) == ("approved", "rita")


def test_an_owner_who_left_the_repo_no_longer_counts(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user=OWNER)
    users.fake.set_role(OWNER, "none")
    assert decide(users, pid, last_wins=True).kind == "pending"


def _review(world: World, login: str, state: str = "APPROVED", approvers: frozenset[str] | None = None) -> str:
    since = "2000-01-01T00:00:00Z"
    world.fake.add_review(1, state, user=login)
    return review_state(world.gh, REPO, 1, world.head, since=since, approvers=approvers)


@pytest.mark.parametrize(("login", "state"), [("rita", "none"), ("tom", "none"), ("wanda", "approved")])
def test_a_review_counts_only_from_a_writer(users: World, login: str, state: str) -> None:
    assert _review(users, login) == state


def test_the_owners_review_counts(users: World) -> None:
    assert _review(users, OWNER) == "approved"


def test_a_bots_review_never_approves_but_still_blocks(users: World) -> None:
    assert _review(users, "helper[bot]") == "none"
    assert _review(users, "helper[bot]", "CHANGES_REQUESTED") == "changes_requested"


def test_a_reviewer_who_loses_write_access_no_longer_approves(users: World) -> None:
    assert _review(users, "wanda") == "approved"
    users.fake.set_role("wanda", "read")
    assert review_state(users.gh, REPO, 1, users.head, since="2000-01-01T00:00:00Z") == "none"


LISTED = frozenset({"wanda"})  # the repo's approver list (core/repo_settings.py), lower case


def test_with_an_approver_list_only_a_listed_writer_approves(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user=OWNER)  # the owner, not listed
    users.fake.add_comment(1, APPROVE, user="wanda")  # listed
    decision = decide(users, pid, approvers=LISTED)
    assert (decision.kind, decision.by) == ("approved", "wanda")
    assert decision.ignored[0].endswith(f"by {OWNER}: not on the repo's approver list")


def test_a_listed_user_without_write_access_still_cannot_approve(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="rita")
    assert decide(users, pid, approvers=frozenset({"rita"})).kind == "pending"


def test_an_unlisted_writer_can_still_reject(users: World) -> None:
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="wanda")
    users.fake.add_comment(1, "/ddra reject", user=OWNER)
    assert decide(users, pid, last_wins=True, approvers=LISTED).kind == "rejected"


@pytest.mark.parametrize(
    ("approvers", "kind"), [(None, "approved"), (LISTED, "pending"), (frozenset({"deploy-user"}), "approved")]
)
def test_a_machine_user_follows_the_approver_rule(users: World, approvers: frozenset[str] | None, kind: str) -> None:
    """A machine user is a plain User account with write access: any writer's rule without a list, the list's with
    one. Only accounts GitHub marks as bots are refused outright."""
    pid = users.propose()
    users.fake.add_comment(1, APPROVE, user="deploy-user")
    assert decide(users, pid, approvers=approvers).kind == kind


def test_a_review_follows_the_approver_list(users: World) -> None:
    assert _review(users, OWNER, approvers=LISTED) == "none"
    assert _review(users, "wanda", approvers=LISTED) == "approved"


def test_a_machine_users_review_follows_the_list_too(users: World) -> None:
    assert _review(users, "deploy-user", approvers=LISTED) == "none"

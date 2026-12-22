"""The doctor's `bump_prs` line names the bots whose PRs the service ignores, and says how to list them."""

from ddra.admin.doctor import checks_prs
from tests.unit.admin.doctor_fakes import REPO, FakeGitHub, facts, policy_file, pull, settings

BOT = "acme-updates[bot]"


def test_an_unlisted_bot_is_named_with_what_to_do() -> None:
    line = checks_prs.bump_prs(facts(FakeGitHub(pulls=[pull(4, login=BOT), pull(5, login="alice")])))
    assert line.status == "WARN"
    assert f"#4: author {BOT} is not an update bot" in line.why
    assert "alice" not in line.why  # people are only counted
    assert "2 other open PR(s)" in line.why
    assert "extra_update_bots" in line.fix


def test_it_is_named_next_to_prs_the_service_takes() -> None:
    line = checks_prs.bump_prs(facts(FakeGitHub(pulls=[pull(1), pull(4, login=BOT)])))
    assert line.status == "OK"
    assert "would take: [1]" in line.why
    assert "#4: author" in line.why


def test_a_listed_bots_pr_is_taken_and_poll_mode_sees_it_too() -> None:
    policy = policy_file({REPO: {"extra_update_bots": [BOT]}})
    gh = FakeGitHub(pulls=[pull(4, login=BOT, created="2026-12-01T00:00:00Z")])
    assert "would take: [4]" in checks_prs.bump_prs(facts(gh, policy=policy)).why
    old = checks_prs.bump_prs(facts(gh, policy=policy, cfg=settings(ingest="poll")))
    assert "no run for [4]" in old.why


def test_a_bot_login_on_an_account_that_is_no_bot_is_said_so() -> None:
    odd = pull(4)
    odd["user"]["type"] = "User"
    line = checks_prs.bump_prs(facts(FakeGitHub(pulls=[odd])))
    assert "#4: author dependabot[bot] is not a bot account" in line.why
    assert "extra_update_bots" not in line.fix


def test_a_long_list_is_cut() -> None:
    line = checks_prs.bump_prs(facts(FakeGitHub(pulls=[pull(n, login=BOT) for n in range(1, 9)])))
    assert "#5: author" in line.why
    assert "#6" not in line.why
    assert "and 3 more" in line.why

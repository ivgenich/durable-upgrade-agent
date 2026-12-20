"""Doctor's settings lines: allowlist, letter case, push policy, approvers."""

from ddra.admin.doctor import checks_settings
from ddra.core.repo_settings import RepoPolicy
from tests.unit.admin.doctor_fakes import FakeGitHub, facts, policy_file, settings


def test_listed_repo_is_ok() -> None:
    line = checks_settings.allowlist(facts())
    assert line.status == "OK"
    assert "DDRA_REPOS" in line.why


def test_unlisted_repo_fails_and_names_the_source() -> None:
    line = checks_settings.allowlist(facts(cfg=settings(repos="acme/other")))
    assert line.status == "FAIL"
    assert "not listed in DDRA_REPOS" in line.why
    assert "ignore_not_allowed" in line.why


def test_renamed_repo_fails_with_the_new_name() -> None:
    gh = FakeGitHub(repo={"full_name": "acme/gadget", "default_branch": "main"})
    line = checks_settings.allowlist(facts(gh, repo="Acme/Widget"))
    assert line.status == "FAIL"
    assert "acme/gadget" in line.fix


def test_settings_that_do_not_load_fail() -> None:
    line = checks_settings.allowlist(facts(policy="/etc/ddra/repos.toml: not valid TOML"))
    assert line.status == "FAIL"
    assert "not valid TOML" in line.why
    assert "service's own user" in line.fix


def test_case_mismatch_fails_in_poll_mode() -> None:
    line = checks_settings.allowlist_case(facts(cfg=settings(repos="acme/widget", ingest="poll")))
    assert line.status == "FAIL"
    assert "listed as acme/widget, GitHub spells it Acme/Widget" in line.why
    assert "head branch is in a fork" in line.why


def test_case_mismatch_warns_in_webhook_mode() -> None:
    line = checks_settings.allowlist_case(facts(cfg=settings(repos="acme/widget")))
    assert line.status == "WARN"
    assert "list it as Acme/Widget" in line.fix


def test_case_mismatch_typed_by_the_operator_is_fine() -> None:
    """The operator may type any case; only the listed spelling against GitHub's matters."""
    line = checks_settings.allowlist_case(facts(repo="acme/WIDGET"))
    assert line.status == "OK"


def test_file_case_mismatch_is_found() -> None:
    pol = policy_file({"acme/widget": {}})
    assert checks_settings.allowlist_case(facts(policy=pol, cfg=settings(repos="", ingest="poll"))).status == "FAIL"


def test_push_policy_narrowed_by_the_service() -> None:
    pol = policy_file({"Acme/Widget": {"push_policy": "auto"}})
    line = checks_settings.push_policy(facts(policy=pol, cfg=settings(repos="")))
    assert line.status == "OK"
    assert line.why.startswith("approve_first: the repo asks auto")
    auto = checks_settings.push_policy(facts(policy=pol, cfg=settings(repos="", push_policy="auto")))
    assert auto.why.startswith("auto")


def test_no_approvers_list_means_any_writer() -> None:
    line = checks_settings.approvers(facts())
    assert line.status == "OK"
    assert "any user with write access" in line.why


def test_approvers_of_an_unlisted_repo_are_left_to_the_allowlist_line() -> None:
    line = checks_settings.approvers(facts(cfg=settings(repos="acme/other")))
    assert line.status == "WARN"
    assert "nobody may approve" in line.why


def _approvers_policy() -> RepoPolicy:
    return policy_file({"Acme/Widget": {"approvers": [{"login": "alice", "id": 1}, {"login": "bob", "id": 2}]}})


def test_approvers_none_can_write_fails() -> None:
    gh = FakeGitHub(users={1: "alice", 2: "bob"}, writers=frozenset())
    line = checks_settings.approvers(facts(gh, policy=_approvers_policy(), cfg=settings(repos="")))
    assert line.status == "FAIL"
    assert "approval_timeout" in line.why


def test_approvers_some_cannot_warns_and_renamed_login_is_shown() -> None:
    gh = FakeGitHub(users={1: "alice2"}, writers=frozenset({"alice2"}))
    line = checks_settings.approvers(facts(gh, policy=_approvers_policy(), cfg=settings(repos="")))
    assert line.status == "WARN"
    assert "alice (id 1, now @alice2)" in line.why
    assert "bob (id 2): no such GitHub user" in line.why


def test_approvers_all_can_write_ok() -> None:
    gh = FakeGitHub(users={1: "alice", 2: "bob"}, writers=frozenset({"alice", "bob"}))
    line = checks_settings.approvers(facts(gh, policy=_approvers_policy(), cfg=settings(repos="")))
    assert line.status == "OK"
    assert "alice, bob" in line.why

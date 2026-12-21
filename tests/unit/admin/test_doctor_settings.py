"""Doctor's settings lines: allowlist, letter case, push policy, approvers."""

import pytest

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


def test_settings_that_do_not_load_fail() -> None:
    line = checks_settings.allowlist(facts(policy="/etc/ddra/repos.toml: not valid TOML"))
    assert line.status == "FAIL"
    assert "not valid TOML" in line.why
    assert "service's own user" in line.fix


@pytest.mark.parametrize("ingest", ["poll", "webhook"])
def test_case_mismatch_is_served_under_githubs_spelling(ingest: str) -> None:
    """Since #77 a listed spelling in another case gets runs in both modes: info, never a FAIL."""
    line = checks_settings.allowlist_case(facts(cfg=settings(repos="acme/widget", ingest=ingest)))
    assert line.status == "OK"
    assert line.why == "listed as acme/widget; served under GitHub's spelling Acme/Widget"


def test_case_mismatch_typed_by_the_operator_is_fine() -> None:
    """The operator may type any case; only the listed spelling against GitHub's matters."""
    line = checks_settings.allowlist_case(facts(repo="acme/WIDGET"))
    assert line.status == "OK"


def test_file_case_mismatch_is_found() -> None:
    pol = policy_file({"acme/widget": {}})
    line = checks_settings.allowlist_case(facts(policy=pol, cfg=settings(repos="", ingest="poll")))
    assert line.status == "OK"
    assert "listed as acme/widget" in line.why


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


@pytest.mark.parametrize(
    ("error", "euid", "root"),
    [
        ("/etc/ddra/repos.toml: not valid TOML", 501, False),
        ("/etc/ddra/repos.toml: not valid TOML", 0, True),
        ("/etc/ddra/repos.toml: the file is owned by uid 0; it must be owned by root or ...", 501, True),
        ("/etc/ddra: the service's own user can write it, so it could raise its own limits", 501, True),
    ],
)
def test_settings_hint_names_root(error: str, euid: int, root: bool) -> None:
    assert (checks_settings.settings_hint(error, euid) == checks_settings.AS_ROOT) is root


def test_approvers_are_not_checked_without_an_installation() -> None:
    """No installation: no repo token, so GitHub's 404 must not read as "no such GitHub user"."""
    gh = FakeGitHub(install=None)  # every user read finds nobody, as the real reader did on the mint's 404
    line = checks_settings.approvers(facts(gh, policy=_approvers_policy(), cfg=settings(repos="")))
    assert line.status == "WARN"
    assert line.why == "not checked: no installation"

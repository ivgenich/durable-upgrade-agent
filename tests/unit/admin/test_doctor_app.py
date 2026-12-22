"""Doctor's App lines: installed, permissions, events, repo access."""

import dataclasses

from ddra.admin.doctor import checks_app
from tests.unit.admin.doctor_fakes import FakeGitHub, facts, installation, settings


def test_installed_names_the_installation_and_account() -> None:
    line = checks_app.installed(facts())
    assert line.status == "OK"
    assert "installation 77" in line.why
    assert "id 4242" in line.why


def test_not_installed_fails_and_says_to_install() -> None:
    line = checks_app.installed(facts(FakeGitHub(install=None)))
    assert line.status == "FAIL"
    assert "not installed" in line.why
    assert "install the App" in line.fix


def test_suspended_installation_fails() -> None:
    line = checks_app.installed(facts(FakeGitHub(install=installation(suspended_at="2026-12-01T00:00:00Z"))))
    assert line.status == "FAIL"
    assert "suspended" in line.why


def test_installation_without_account_id_fails() -> None:
    line = checks_app.installed(facts(FakeGitHub(install=installation(account={"login": "x"}))))
    assert line.status == "FAIL"
    assert "account id" in line.why


def test_missing_permission_fails_and_names_it() -> None:
    perms = dict(installation()["permissions"])
    perms["contents"] = "read"
    del perms["checks"]
    line = checks_app.permissions(facts(FakeGitHub(install=installation(permissions=perms))))
    assert line.status == "FAIL"
    assert "contents: write (has read)" in line.why
    assert "checks: read (has none)" in line.why


def test_extra_write_permission_is_a_warning() -> None:
    perms = dict(installation()["permissions"]) | {"issues": "write", "administration": "read"}
    line = checks_app.permissions(facts(FakeGitHub(install=installation(permissions=perms))))
    assert line.status == "WARN"
    assert "issues: write" in line.why
    assert "administration: read" in line.why


def test_permissions_ok_when_exact() -> None:
    assert checks_app.permissions(facts()).status == "OK"


def test_missing_events_fail_without_catch_up_and_warn_with_it() -> None:
    gh = FakeGitHub(install=installation(events=["issue_comment"]))
    off = checks_app.events(facts(gh, cfg=settings(webhook_catch_up_s=0)))
    assert off.status == "FAIL"
    assert "pull_request" in off.why
    on = checks_app.events(facts(gh))
    assert on.status == "WARN"
    assert "within 900 s, DDRA_WEBHOOK_CATCH_UP_S" in on.why


def test_events_not_needed_in_poll_mode() -> None:
    gh = FakeGitHub(install=installation(events=[]))
    assert checks_app.events(facts(gh, cfg=settings(ingest="poll"))).status == "OK"


def test_lines_that_need_the_installation_are_not_checked_without_it() -> None:
    f = facts(FakeGitHub(install=None))
    assert [c(f).status for c in (checks_app.permissions, checks_app.events, checks_app.repo_access)] == ["WARN"] * 3


def test_repo_access_fails_when_the_repo_cannot_be_read() -> None:
    f = dataclasses.replace(facts(), repository=None, repo_error="GET /repos/x: HTTP 403")
    line = checks_app.repo_access(f)
    assert line.status == "FAIL"
    assert "HTTP 403" in line.why


def test_archived_repo_fails() -> None:
    gh = FakeGitHub(repo={"full_name": "Acme/Widget", "default_branch": "main", "archived": True})
    assert checks_app.repo_access(facts(gh)).status == "FAIL"


def _with_checks(level: str, *, on: bool) -> list[tuple[str, str]]:
    perms = dict(installation()["permissions"]) | {"checks": level}
    f = facts(FakeGitHub(install=installation(permissions=perms)), cfg=settings(status_check=on))
    return [(c.status, c.why + c.fix) for c in (checks_app.permissions(f), checks_app.status_check(f))]


def test_the_status_check_permission_is_named_only_when_the_setting_is_on() -> None:
    (permissions, _), (status, why) = _with_checks("read", on=True)
    assert (permissions, status) == ("OK", "WARN")  # a WARN: the repo still gets runs
    assert "has checks: read" in why
    assert "accept it on the installation" in why
    assert [s for s, _ in _with_checks("write", on=True)] == ["OK", "OK"]
    assert all("checks: write" not in text for _, text in _with_checks("read", on=False))


def test_checks_write_with_the_setting_off_is_more_than_needed() -> None:
    (status, why), _ = _with_checks("write", on=False)
    assert status == "WARN"
    assert "checks: write" in why

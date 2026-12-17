"""The per-repository settings file: strict validation, the unlisted-repo default, and narrowing only."""

import os
from pathlib import Path
from typing import Any

import pytest

from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
from ddra.core.repo_settings_file import RepoSettingsError, from_settings, load

GOOD = """
version = 1

[installations.4242]
account = "acme"
daily_budget_usd = 5.0

[repos."acme/widget"]
push_policy = "auto"
daily_budget_usd = 2.0
approvers = ["Wanda", "ops-user"]

[repos."acme/docs"]

[repos."other/tool"]
push_policy = "approve_first"
"""


def _file(tmp_path: Path, text: str, mode: int = 0o644) -> Path:
    folder = tmp_path / "etc"
    folder.mkdir(mode=0o755, exist_ok=True)
    path = folder / "repos.toml"
    path.write_text(text)
    path.chmod(mode)
    return path


def _load(tmp_path: Path, text: str) -> RepoPolicy:
    """As if root owned the file: the service's user (this test) is accepted as the owner and cannot write it."""
    return load(_file(tmp_path, text), owner=str(os.geteuid()), writable=lambda _p: False)


def test_a_good_file_loads(tmp_path: Path) -> None:
    policy = _load(tmp_path, GOOD)
    assert policy.names == ("acme/widget", "acme/docs", "other/tool")
    assert policy.repo_budget("acme/widget") == 2.0
    assert policy.repo_budget("acme/docs") is None
    assert policy.installation_budget(4242) == 5.0
    assert policy.installation_budget(9) is None
    assert policy.installation_budget(None) is None
    assert policy.approvers("ACME/widget") == frozenset({"wanda", "ops-user"})
    assert policy.approvers("acme/docs") is None  # any writer


def test_an_unlisted_repo_is_ignored_and_names_ignore_case(tmp_path: Path) -> None:
    policy = _load(tmp_path, GOOD)
    assert policy.allows("acme/widget")
    assert policy.allows("ACME/Widget")
    assert not policy.allows("acme/secret")
    assert not policy.allows("someone/else")


def test_a_repo_policy_can_only_narrow_the_service_policy(tmp_path: Path) -> None:
    policy = _load(tmp_path, GOOD)
    assert policy.push_policy("acme/widget", "auto") == "auto"
    assert policy.push_policy("acme/widget", "approve_first") == "approve_first"  # the service says no
    assert policy.push_policy("acme/docs", "auto") == "approve_first"  # the repo's default
    assert policy.push_policy("acme/secret", "auto") == "approve_first"  # unlisted


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (GOOD.replace("version = 1", "version = 2"), "version"),
        (GOOD.replace("version = 1\n", ""), "version"),
        (GOOD + "\nextra = 1\n", "extra"),  # an unknown top-level key
        (GOOD.replace("daily_budget_usd = 2.0", "daily_budget = 2.0"), "daily_budget"),  # a typo
        (GOOD.replace('push_policy = "auto"', 'push_policy = "yolo"'), "push_policy"),
        (GOOD.replace("daily_budget_usd = 2.0", "daily_budget_usd = -1.0"), "greater than 0"),
        (GOOD.replace("daily_budget_usd = 2.0", "daily_budget_usd = inf"), "finite"),
        (GOOD.replace("daily_budget_usd = 2.0", 'daily_budget_usd = "2.0"'), "valid number"),
        (GOOD.replace('[repos."acme/docs"]', '[repos."acme-docs"]'), "owner/name"),
        (GOOD.replace('[repos."acme/docs"]', '[repos."ACME/Widget"]'), "listed twice"),
        (GOOD.replace("[installations.4242]", "[installations.acme]"), "numeric id"),
        (GOOD.replace('approvers = ["Wanda", "ops-user"]', 'approvers = ["helper[bot]"]'), "bots cannot approve"),
        (GOOD.replace('approvers = ["Wanda", "ops-user"]', "approvers = []"), "at least 1"),
        (GOOD.replace('approvers = ["Wanda", "ops-user"]', 'approvers = ["wanda", "WANDA"]'), "listed twice"),
        (GOOD.replace('approvers = ["Wanda", "ops-user"]', 'approvers = "wanda"'), "valid list"),
        ("version = 1\n[repos]\n", "at least 1"),
        ("version = 1\n", "repos"),
        ("version = 1\nrepos = [", "not valid TOML"),
    ],
)
def test_a_bad_file_is_refused(tmp_path: Path, text: str, error: str) -> None:
    with pytest.raises(RepoSettingsError, match=error):
        _load(tmp_path, text)


@pytest.mark.parametrize("mode", [0o664, 0o646, 0o666])
def test_a_file_others_can_write_is_refused(tmp_path: Path, mode: int) -> None:
    with pytest.raises(RepoSettingsError, match="writable by group or others"):
        load(_file(tmp_path, GOOD, mode), self_owned=True)


def test_a_folder_others_can_write_is_refused(tmp_path: Path) -> None:
    path = _file(tmp_path, GOOD)
    path.parent.chmod(0o777)
    with pytest.raises(RepoSettingsError, match="folder is writable"):
        load(path, self_owned=True)


def test_a_file_owned_by_the_service_user_is_refused_by_default(tmp_path: Path) -> None:
    """This test's user owns the file: that is the service's own user, so it could raise its own caps."""
    with pytest.raises(RepoSettingsError, match="must be owned by root or DDRA_REPO_SETTINGS_OWNER"):
        load(_file(tmp_path, GOOD))


def test_a_file_the_service_user_can_write_is_refused_even_with_a_named_owner(tmp_path: Path) -> None:
    path = _file(tmp_path, GOOD)
    with pytest.raises(RepoSettingsError, match="service's own user can write it"):
        load(path, owner=str(os.geteuid()))  # owned as configured, but this process can write it


def test_a_writable_folder_is_refused_too(tmp_path: Path) -> None:
    path = _file(tmp_path, GOOD)
    with pytest.raises(RepoSettingsError, match="can write it"):
        load(path, owner=str(os.geteuid()), writable=lambda p: p == path.resolve().parent)


def test_the_mac_override_accepts_a_self_owned_file(tmp_path: Path) -> None:
    assert load(_file(tmp_path, GOOD), self_owned=True).allows("acme/widget")


def test_a_file_owned_by_someone_else_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="owned by uid"):
        load(_file(tmp_path, GOOD), euid=lambda: os.geteuid() + 1, writable=lambda _p: False)


def test_an_unknown_owner_name_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="names no user"):
        load(_file(tmp_path, GOOD), owner="no-such-user-ddra")


def test_a_missing_file_or_a_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="cannot read"):
        load(tmp_path / "nope.toml")
    with pytest.raises(RepoSettingsError, match="not a regular file"):
        load(tmp_path)


def _settings(**extra: Any) -> Settings:
    return Settings(_env_file=None, **extra)  # type: ignore[call-arg]


def test_without_a_file_ddra_repos_is_the_allowlist_with_the_service_policy() -> None:
    policy = from_settings(_settings(repos="acme/widget", push_policy="auto"))
    assert policy.allows("acme/widget")
    assert not policy.allows("acme/other")
    assert policy.push_policy("acme/widget", "auto") == "auto"  # as before the settings file
    assert policy.repo_budget("acme/widget") is None


def test_with_neither_nothing_is_allowed() -> None:
    policy = from_settings(_settings())
    assert policy.names == ()
    assert not policy.allows("acme/widget")


def test_the_file_and_ddra_repos_together_are_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="not both"):
        from_settings(_settings(repos="acme/widget", repo_settings=_file(tmp_path, GOOD)))


def test_the_file_is_read_through_the_setting(tmp_path: Path) -> None:
    policy = from_settings(_settings(repo_settings=_file(tmp_path, GOOD), repo_settings_self_owned=True))
    assert policy.source.endswith("repos.toml")
    assert policy.allows("other/tool")

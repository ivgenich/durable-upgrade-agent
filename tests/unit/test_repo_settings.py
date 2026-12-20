"""The per-repository settings file: strict validation, the unlisted-repo default, and narrowing only."""

import os
import stat
from pathlib import Path
from typing import Any

import pytest

from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
from ddra.core.repo_settings_file import RepoSettingsError, _check_owner, from_settings, load

A = 'approvers = [{ login = "Wanda", id = 583 }, { login = "ops-user", id = 9001 }]'
GOOD = """
version = 1

[accounts.4242]
login = "acme"
daily_budget_usd = 5.0

[repos."acme/widget"]
push_policy = "auto"
daily_budget_usd = 2.0
approvers = [{ login = "Wanda", id = 583 }, { login = "ops-user", id = 9001 }]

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


ME = str(os.geteuid())  # this test's user: the file's owner, named in DDRA_REPO_SETTINGS_OWNER
SERVICE = lambda: os.geteuid() + 1  # noqa: E731  the service runs as another user


def _load(tmp_path: Path, text: str) -> RepoPolicy:
    """As on a server: a named owner (this test's user) owns the file; the service is another user."""
    return load(_file(tmp_path, text), owner=ME, euid=SERVICE, writable=lambda _p: False)


def test_a_good_file_loads(tmp_path: Path) -> None:
    policy = _load(tmp_path, GOOD)
    assert policy.names == ("acme/widget", "acme/docs", "other/tool")
    assert policy.repo_budget("acme/widget") == 2.0
    assert policy.repo_budget("acme/docs") is None
    assert policy.account_budget(4242) == 5.0
    assert policy.account_budget(9) is None
    assert policy.account_budget(None) is None
    assert policy.approvers("ACME/widget") == frozenset({583, 9001})
    assert policy.approvers("acme/docs") is None  # any writer
    assert policy.approvers("other/x") == frozenset()  # not listed: nobody may approve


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
        (GOOD.replace("[accounts.4242]", "[accounts.acme]"), "numeric id"),
        (GOOD.replace(A, 'approvers = [{ login = "helper[bot]", id = 5 }]'), "bots cannot approve"),
        (GOOD.replace(A, 'approvers = ["wanda"]'), "valid dictionary"),
        (GOOD.replace(A, 'approvers = [{ login = "wanda" }]'), "Field required"),
        (GOOD.replace(A, 'approvers = [{ login = "wanda", id = 0 }]'), "greater than 0"),
        (GOOD.replace(A, 'approvers = [{ login = "wanda", id = "583" }]'), "valid integer"),
        (GOOD.replace(A, 'approvers = [{ login = "a", id = 1 }, { login = "b", id = 1 }]'), "id is listed twice"),
        (GOOD.replace(A, "approvers = []"), "at least 1"),
        (GOOD.replace(A, 'approvers = [{ login = "wanda", id = 1 }, { login = "WANDA", id = 2 }]'), "listed twice"),
        (GOOD.replace(A, 'approvers = "wanda"'), "valid list"),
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
    with pytest.raises(RepoSettingsError, match="the file is writable by group or others"):
        load(_file(tmp_path, GOOD, mode), owner=ME, euid=SERVICE)


def test_a_folder_others_can_write_is_refused(tmp_path: Path) -> None:
    path = _file(tmp_path, GOOD)
    path.parent.chmod(0o777)
    with pytest.raises(RepoSettingsError, match="a folder above the file is writable by group or others"):
        load(path, owner=ME, euid=SERVICE)


def test_every_folder_up_to_the_root_is_checked(tmp_path: Path) -> None:
    """Not only the file's own folder: one higher up, writable by others, lets anyone swap the whole branch."""
    path = _file(tmp_path, GOOD)
    tmp_path.chmod(0o777)
    with pytest.raises(RepoSettingsError, match=f"{tmp_path}: a folder above the file is writable"):
        load(path, owner=ME, euid=SERVICE)


def _stat(mode: int, uid: int) -> os.stat_result:
    return os.stat_result((mode, 0, 0, 1, uid, 0, 0, 0, 0, 0))


@pytest.mark.parametrize(
    ("mode", "uid", "sticky_ok", "accepted"),
    [
        (stat.S_IFDIR | 0o1777, 0, True, True),  # /tmp above the file
        (stat.S_IFDIR | 0o0777, 0, True, False),  # no sticky bit
        (stat.S_IFDIR | 0o1777, 4242, True, False),  # sticky, but not root's
        (stat.S_IFREG | 0o1666, 0, True, False),  # the sticky bit means nothing on a file
        (stat.S_IFDIR | 0o1777, 0, False, False),  # the exception is only for folders above the file
    ],
)
def test_only_a_root_owned_sticky_folder_may_be_writable_by_others(
    mode: int, uid: int, sticky_ok: bool, accepted: bool
) -> None:
    """A folder like /tmp is safe above the file: only an entry's owner or root can rename or delete the entry."""
    st = _stat(mode, uid)
    if accepted:
        _check_owner(Path("/x"), st, {0, 4242}, "a folder above the file", sticky_ok=sticky_ok)
    else:
        with pytest.raises(RepoSettingsError, match="writable by group or others"):
            _check_owner(Path("/x"), st, {0, 4242}, "a folder above the file", sticky_ok=sticky_ok)


def test_both_folder_walks_allow_a_root_owned_sticky_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The path as written and the path with links resolved: every folder check in both walks passes sticky_ok, so a
    folder like /tmp is accepted on either. The file's own check and a link's check do not."""
    real = tmp_path / "real"
    real.mkdir(mode=0o755)
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    _file(real, GOOD)
    path = tmp_path / "link" / "etc" / "repos.toml"
    seen: dict[Path, bool] = {}

    def record(where: Path, st: os.stat_result, allowed: set[int], what: str, **kw: Any) -> None:
        seen[where] = kw.get("sticky_ok", False)
        _check_owner(where, st, allowed, what, **kw)

    monkeypatch.setattr("ddra.core.repo_settings_file._check_owner", record)
    load(path, owner=ME, euid=SERVICE, writable=lambda _p: False)
    assert seen[tmp_path] is True  # the path as written
    assert seen[real / "etc"] is True  # only on the path with links resolved
    assert seen[tmp_path / "link"] is False  # a link is checked by its owner only
    assert [where for where, ok in seen.items() if ok and where.name == "repos.toml"] == []  # never the file


def test_a_folder_owned_by_the_service_user_is_refused(tmp_path: Path) -> None:
    """The test's folders belong to this user. Run as that user (the service), a folder above is the service's."""
    path = _file(tmp_path, GOOD)
    with pytest.raises(RepoSettingsError, match="owned by uid"):
        load(path, owner="0", euid=os.geteuid, writable=lambda _p: False)


def test_a_symbolic_link_is_refused(tmp_path: Path) -> None:
    real = _file(tmp_path, GOOD)
    link = tmp_path / "etc" / "link.toml"
    link.symlink_to(real)
    with pytest.raises(RepoSettingsError, match="a symbolic link is refused"):
        load(link, owner=ME, euid=SERVICE, writable=lambda _p: False)
    assert load(real, owner=ME, euid=SERVICE, writable=lambda _p: False).allows("acme/widget")


def test_a_file_owned_by_the_service_user_is_refused_by_default(tmp_path: Path) -> None:
    """This test's user owns the file and runs the load: that is the service's own user."""
    with pytest.raises(RepoSettingsError, match="not by the service's own user"):
        load(_file(tmp_path, GOOD))


def test_the_owner_setting_cannot_name_the_service_user(tmp_path: Path) -> None:
    """DDRA_REPO_SETTINGS_OWNER naming the service's own user is still refused: only the Mac override accepts it."""
    with pytest.raises(RepoSettingsError, match="not by the service's own user"):
        load(_file(tmp_path, GOOD), owner=ME, writable=lambda _p: False)


def test_a_file_the_service_user_can_write_is_refused(tmp_path: Path) -> None:
    path = _file(tmp_path, GOOD)
    with pytest.raises(RepoSettingsError, match="service's own user can write it"):
        load(path, owner=ME, euid=SERVICE, writable=lambda p: p == path)  # an ACL, say


def test_a_writable_folder_is_refused_too(tmp_path: Path) -> None:
    path = _file(tmp_path, GOOD)
    with pytest.raises(RepoSettingsError, match="can write it"):
        load(path, owner=ME, euid=SERVICE, writable=lambda p: p == path.parent)


def test_the_mac_override_accepts_a_self_owned_file(tmp_path: Path) -> None:
    assert load(_file(tmp_path, GOOD), self_owned=True).allows("acme/widget")


def test_a_file_owned_by_someone_else_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="owned by uid"):
        load(_file(tmp_path, GOOD), euid=SERVICE, writable=lambda _p: False)


def test_an_unknown_owner_name_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="names no user"):
        load(_file(tmp_path, GOOD), owner="no-such-user-ddra")


def test_a_missing_file_or_a_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="cannot open"):
        load(tmp_path / "nope.toml", self_owned=True)
    with pytest.raises(RepoSettingsError, match="not a regular file"):
        load(tmp_path, self_owned=True)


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


def test_a_linked_folder_is_checked_as_the_link_and_as_its_target(tmp_path: Path) -> None:
    """A folder on the way that is a link: its target's folders are walked too, so a writable target is refused."""
    real = tmp_path / "real"
    real.mkdir(mode=0o755)
    (real / "repos.toml").write_text(GOOD)
    (real / "repos.toml").chmod(0o644)
    (tmp_path / "etc").symlink_to(real)
    path = tmp_path / "etc" / "repos.toml"
    assert load(path, owner=ME, euid=SERVICE, writable=lambda _p: False).allows("acme/widget")
    real.chmod(0o777)
    with pytest.raises(RepoSettingsError, match=f"{real.resolve()}: a folder above the file is writable"):
        load(path, owner=ME, euid=SERVICE, writable=lambda _p: False)


def test_the_owners_mac_chain_passes_with_the_override(tmp_path: Path) -> None:
    """~/.config/ddra 700, ~/.config 700, ~ 750 (all the owner's), with DDRA_REPO_SETTINGS_SELF_OWNED=true."""
    home = tmp_path / "home"
    folder = home / ".config" / "ddra"
    folder.mkdir(parents=True)
    for d, mode in ((home, 0o750), (home / ".config", 0o700), (folder, 0o700)):
        d.chmod(mode)
    path = folder / "repos.toml"
    path.write_text(GOOD)
    path.chmod(0o600)
    assert load(path, self_owned=True).allows("acme/widget")


def test_ddra_repos_listed_twice_in_another_case_counts_once() -> None:
    """GitHub names ignore case: the same repo in two spellings is polled and allowed once, first spelling kept."""
    settings = _settings(repos="acme/widget, Acme/Widget,other/repo,ACME/WIDGET")
    assert settings.repo_list == ("acme/widget", "other/repo")
    assert from_settings(settings).names == ("acme/widget", "other/repo")

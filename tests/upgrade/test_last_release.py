"""tests/upgrade/releases.py on small repositories: the last release on a PR, on main and on the release PR, and an
error, never a skip, when the tags are missing."""

import subprocess
from pathlib import Path

import pytest

from tests.upgrade.releases import NoReleaseError, extract, last_release


def _git(repo: Path, *args: str) -> None:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def _commit(repo: Path, text: str, *tags: str) -> None:
    (repo / "file").write_text(text)
    _git(repo, "add", "file")
    _git(repo, "commit", "-m", text)
    for tag in tags:
        _git(repo, "tag", tag)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """main: v0.9.0, then v0.10.0 (the higher one by number, not by letter), then one merged change."""
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    _commit(path, "a", "v0.9.0")
    _commit(path, "b", "v0.10.0", "v0.10.1-rc1", "vnext", "other")
    _commit(path, "c")
    return path


def test_on_main_it_is_the_newest_release(repo: Path) -> None:
    assert last_release(repo) == "v0.10.0"


def test_on_the_release_pull_request_the_new_tag_does_not_exist_yet(repo: Path) -> None:
    _git(repo, "checkout", "-b", "release-v0.11.0")
    _commit(repo, "version 0.11.0")
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "-m", "the merge commit CI checks out", "release-v0.11.0")
    assert last_release(repo) == "v0.10.0"
    _git(repo, "tag", "v0.11.0")  # tagged after the merge; CI on main runs again
    assert last_release(repo) == "v0.10.0"
    _commit(repo, "after the release")
    assert last_release(repo) == "v0.11.0"


def test_a_tag_that_is_not_in_the_history_does_not_count(repo: Path) -> None:
    _git(repo, "checkout", "-b", "old", "v0.9.0")
    _commit(repo, "a change on an old base")
    assert last_release(repo) == "v0.9.0"


def test_missing_tags_are_an_error(repo: Path) -> None:
    _git(repo, "tag", "-d", "v0.9.0", "v0.10.0")
    with pytest.raises(NoReleaseError, match=r"no release tag.*fetch-depth: 0"):
        last_release(repo)


def test_a_shallow_clone_is_an_error_even_with_a_tag(repo: Path, tmp_path: Path) -> None:
    _git(repo, "tag", "v0.12.0")
    _git(tmp_path, "clone", "--depth", "1", repo.as_uri(), "shallow")
    with pytest.raises(NoReleaseError, match="shallow"):
        last_release(tmp_path / "shallow")


def test_the_files_come_from_the_tag_not_the_working_tree(repo: Path, tmp_path: Path) -> None:
    extract("v0.9.0", tmp_path / "out", repo)
    assert (tmp_path / "out" / "file").read_text() == "a"
    with pytest.raises(NoReleaseError, match="archive"):
        extract("v9.9.9", tmp_path / "none", repo)

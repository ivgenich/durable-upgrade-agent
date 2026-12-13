"""Item: a replayed round with a wiped work folder rebuilds its own checkout and install snapshot."""

import shutil
from pathlib import Path

import pytest

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.workflows import round_rebuild
from ddra.workflows.round_rebuild import RebuildError, check_same_tree, ensure_snapshot, ensure_source

FIXTURE = Path(__file__).parents[1] / "fixtures" / "rename_api"


def test_from_dir_refuses_a_missing_root(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        CanonicalTree.from_dir(tmp_path / "gone")


def test_base_digest_tracks_content_not_edits(tmp_path: Path) -> None:
    shutil.copytree(FIXTURE, tmp_path / "a")
    shutil.copytree(FIXTURE, tmp_path / "b")
    a, b = CanonicalTree.from_dir(tmp_path / "a"), CanonicalTree.from_dir(tmp_path / "b")
    assert a.base_digest() == b.base_digest()
    a.write("src/greet.js", b"x", before_sha256=a.base_sha256("src/greet.js"))
    assert a.base_digest() == b.base_digest()  # edits are not the base
    (tmp_path / "b" / "src" / "greet.js").write_text("changed")
    assert CanonicalTree.from_dir(tmp_path / "b").base_digest() != a.base_digest()


def test_wiped_source_is_checked_out_again_at_the_recorded_sha(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, str]] = []

    def fake_checkout(repo: str, sha: str, dest: str) -> str:
        calls.append((repo, sha, dest))
        shutil.copytree(FIXTURE, dest)
        return dest

    monkeypatch.setattr(round_rebuild, "ensure_checkout", fake_checkout)
    dest = str(tmp_path / "work" / "head")
    ensure_source(dest, "o/r", "h1")
    ensure_source(dest, "o/r", "h1")  # present now: no second checkout
    assert calls == [("o/r", "h1", dest)]
    check_same_tree(CanonicalTree.from_dir(Path(dest)), CanonicalTree.from_dir(FIXTURE).base_digest())


def test_wiped_source_without_a_sha_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(RebuildError):
        ensure_source(str(tmp_path / "gone"), None, None)


def test_a_rebuilt_tree_that_differs_is_refused(tmp_path: Path) -> None:
    shutil.copytree(FIXTURE, tmp_path / "repo")
    with pytest.raises(RebuildError):
        check_same_tree(CanonicalTree.from_dir(tmp_path / "repo"), "0" * 64)


def test_wiped_snapshot_is_installed_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installs: list[Path] = []

    def fake_install(tree: CanonicalTree, *, run_id: str, image: str, snapshot_dir: Path) -> CheckResult:
        installs.append(snapshot_dir)
        snapshot_dir.mkdir(parents=True)
        tree.deps_snapshot = snapshot_dir
        return CheckResult(0, "", 0.1, False)

    monkeypatch.setattr(checks, "install", fake_install)
    tree = CanonicalTree.from_dir(FIXTURE)
    snapshot = str(tmp_path / "deps")
    ensure_snapshot(tree, run_id="r", image="img", snapshot=snapshot)
    ensure_snapshot(tree, run_id="r", image="img", snapshot=snapshot)  # present: no second install
    assert installs == [Path(snapshot)]


def test_failed_reinstall_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "install", lambda *_a, **_k: CheckResult(1, "npm ERR!", 0.1, False))
    with pytest.raises(RebuildError, match="npm ERR"):
        ensure_snapshot(CanonicalTree.from_dir(FIXTURE), run_id="r", image="img", snapshot=str(tmp_path / "deps"))

import tarfile
from io import BytesIO
from pathlib import Path

import pytest

from ddra.sandbox.canonical_tree import CanonicalTree, StaleEditError, sha256
from ddra.sandbox.path_policy import PolicyError
from ddra.sandbox.volumes import tree_tar


@pytest.fixture
def tree(tmp_path: Path) -> CanonicalTree:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "index.js").write_bytes(b"old\n")
    (root / "package.json").write_text("{}")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("secret")
    (root / "node_modules" / "dep").mkdir(parents=True)
    (root / "node_modules" / "dep" / "index.js").write_text("host copy")
    (root / "linked").symlink_to("src")
    bin_file = root / "bin.sh"
    bin_file.write_text("#!/bin/sh\n")
    bin_file.chmod(0o755)
    return CanonicalTree.from_dir(root)


def test_snapshot_skips_git_and_node_modules_and_records_symlinks(tree: CanonicalTree) -> None:
    assert tree.list_files() == ["bin.sh", "package.json", "src/index.js"]
    entries = {e.path: e for e in tree.entries()}
    assert entries["linked"].link_target == "src"
    assert entries["bin.sh"].executable


def test_read_returns_content_and_hash(tree: CanonicalTree) -> None:
    got = tree.read("/sandbox/repo/src/index.js")
    assert (got.path, got.content, got.sha256) == ("src/index.js", b"old\n", sha256(b"old\n"))


def test_edit_requires_current_hash(tree: CanonicalTree) -> None:
    before = tree.read("src/index.js").sha256
    after = tree.write("src/index.js", b"new\n", before_sha256=before)
    with pytest.raises(StaleEditError):
        tree.write("src/index.js", b"newer\n", before_sha256=before)
    tree.write("src/index.js", b"newer\n", before_sha256=after)
    assert tree.read("src/index.js").content == b"newer\n"
    assert tree.base_sha256("src/index.js") == before


def test_new_file_needs_no_hash_and_existing_file_does(tree: CanonicalTree) -> None:
    tree.write("src/new.js", b"x", before_sha256=None)
    with pytest.raises(StaleEditError):
        tree.write("src/index.js", b"x", before_sha256=None)


@pytest.mark.parametrize("path", ["package.json", ".git/config", "linked/index.js", "linked", "../x"])
def test_policy_refuses_writes(tree: CanonicalTree, path: str) -> None:
    with pytest.raises(PolicyError):
        tree.write(path, b"x", before_sha256=None)


def test_patch_is_only_agent_bytes_and_deterministic(tree: CanonicalTree, tmp_path: Path) -> None:
    assert tree.patch().files == {}
    tree.write("src/b.js", b"b", before_sha256=None)
    tree.write("src/index.js", b"new\n", before_sha256=sha256(b"old\n"))
    patch = tree.patch()
    assert patch.files == {"src/b.js": b"b", "src/index.js": b"new\n"}

    other = CanonicalTree.from_dir(tmp_path / "repo")
    other.write("src/index.js", b"new\n", before_sha256=sha256(b"old\n"))
    other.write("src/b.js", b"b", before_sha256=None)
    assert other.patch().patch_sha256 == patch.patch_sha256

    tree.write("src/index.js", b"old\n", before_sha256=sha256(b"new\n"))  # revert to base drops the edit
    assert tree.patch().files == {"src/b.js": b"b"}
    assert tree.patch().patch_sha256 != patch.patch_sha256


def test_node_modules_reads_come_from_snapshot(tree: CanonicalTree, tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        tree.read("node_modules/dep/index.js")
    snap = tmp_path / "snap"
    (snap / "node_modules" / "dep").mkdir(parents=True)
    (snap / "node_modules" / "dep" / "index.js").write_text("installed")
    tree.deps_snapshot = snap
    assert tree.read("node_modules/dep/index.js").content == b"installed"
    with pytest.raises(PolicyError):
        tree.write("node_modules/dep/index.js", b"x", before_sha256=None)


def test_tar_contains_edits_owner_and_modes(tree: CanonicalTree) -> None:
    tree.write("src/index.js", b"new\n", before_sha256=sha256(b"old\n"))
    with tarfile.open(fileobj=BytesIO(tree_tar(tree))) as tar:
        members = {m.name: m for m in tar.getmembers()}
        extracted = tar.extractfile("repo/src/index.js")
        assert extracted is not None
        assert extracted.read() == b"new\n"
    assert members["repo/bin.sh"].mode == 0o755
    assert members["repo/linked"].issym()
    assert {m.uid for m in members.values()} == {10001}
    with tarfile.open(fileobj=BytesIO(tree_tar(tree, with_edits=False))) as tar:
        base = tar.extractfile("repo/src/index.js")
        assert base is not None
        assert base.read() == b"old\n"

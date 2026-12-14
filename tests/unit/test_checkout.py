import io
import tarfile
from pathlib import Path

import pytest

from ddra.github.checkout import CheckoutError, checkout, extract, is_complete
from ddra.sandbox.canonical_tree import CanonicalTree


def _tar(entries: list[tuple[str, bytes | None, str]]) -> bytes:
    """entries: (name, content, kind) with kind in file|dir|symlink."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, content, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tar.addfile(info)
            else:
                data = content or b""
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_strips_top_folder_and_skips_links(tmp_path: Path) -> None:
    archive = _tar(
        [
            ("o-r-abc/", None, "dir"),
            ("o-r-abc/src/a.js", b"x", "file"),
            ("o-r-abc/link", None, "symlink"),
        ]
    )
    assert extract(archive, tmp_path / "t") == 1
    assert (tmp_path / "t" / "src" / "a.js").read_bytes() == b"x"
    assert not (tmp_path / "t" / "link").exists()


def test_path_escape_is_refused(tmp_path: Path) -> None:
    archive = _tar([("o-r-abc/../../evil.js", b"x", "file")])
    with pytest.raises(tarfile.FilterError):
        extract(archive, tmp_path / "t")
    assert not (tmp_path / "evil.js").exists()
    assert not (tmp_path / "t").exists()  # nothing half-written at the target


def test_checkout_is_reused_on_replay(tmp_path: Path) -> None:
    calls: list[str] = []

    def fetch(repo: str, sha: str) -> bytes:
        calls.append(sha)
        return _tar([("o-r-abc/a.txt", b"1", "file")])

    checkout(fetch, "o/r", "abc", tmp_path / "t")
    checkout(fetch, "o/r", "abc", tmp_path / "t")
    assert calls == ["abc"]


def test_oversized_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ddra.github.checkout.MAX_ARCHIVE_BYTES", 10)
    with pytest.raises(CheckoutError):
        extract(_tar([("o-r-abc/a.txt", b"1" * 100, "file")]), tmp_path / "t")


def test_the_checkout_marker_is_not_part_of_the_tree(tmp_path: Path) -> None:
    def fetch(repo: str, sha: str) -> bytes:
        return _tar([("o-r-abc/package.json", b"{}", "file"), ("o-r-abc/src/a.js", b"1", "file")])

    target = checkout(fetch, "o/r", "abc", tmp_path / "t")
    assert CanonicalTree.from_dir(target).list_files() == ["package.json", "src/a.js"]
    assert is_complete(target, "abc")
    assert not is_complete(target, "def")

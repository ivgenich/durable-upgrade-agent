"""Item: a recovered run and its recovered child round rebuild the same checkout folder at once."""

import contextlib
import io
import shutil
import tarfile
import threading
import time
from pathlib import Path

from ddra.github.checkout import checkout, marker_file


def _archive() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for i in range(50):
            data = f"file {i}".encode()
            info = tarfile.TarInfo(f"o-r-abc/src/f{i}.js")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _race(dest: Path, fetch_delay_s: float) -> tuple[list[BaseException], list[str]]:
    archive = _archive()
    errors: list[BaseException] = []
    fetched: list[str] = []
    barrier = threading.Barrier(2)

    def fetch(repo: str, sha: str) -> bytes:
        fetched.append(sha)
        time.sleep(fetch_delay_s)
        return archive

    def worker() -> None:
        barrier.wait()
        try:
            checkout(fetch, "o/r", "abc", dest)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors, fetched


def test_two_threads_checking_out_the_same_wiped_folder_both_succeed(tmp_path: Path) -> None:
    dest = tmp_path / "work" / "head"
    for _ in range(20):
        shutil.rmtree(tmp_path / "work", ignore_errors=True)
        errors, fetched = _race(dest, fetch_delay_s=0.01)
        assert errors == []
        assert fetched == ["abc"]  # the second caller found the first one's complete checkout under the lock
        assert (dest / "src" / "f49.js").read_text() == "file 49"
        assert marker_file(dest).read_text() == "abc"
        leftovers = [p.name for p in dest.parent.iterdir() if p.name not in ("head", "head.lock", "head.ddra-checkout")]
        assert leftovers == []


def test_an_incomplete_folder_and_a_killed_staging_are_replaced(tmp_path: Path) -> None:
    dest = tmp_path / "head"
    (dest / "src").mkdir(parents=True)
    (dest / "src" / "half.js").write_text("partial")  # no marker: a checkout interrupted the old way
    (tmp_path / ".head.dead1234.partial").mkdir()  # a staging folder left by kill -9
    (tmp_path / ".head.x.y.partial").mkdir()  # another target's name: not ours to remove
    checkout(lambda _r, _s: _archive(), "o/r", "abc", dest)
    assert not (dest / "src" / "half.js").exists()
    assert marker_file(dest).read_text() == "abc"
    assert not (tmp_path / ".head.dead1234.partial").exists()
    assert (tmp_path / ".head.x.y.partial").exists()


def test_a_failed_extraction_leaves_no_staging_behind(tmp_path: Path) -> None:
    dest = tmp_path / "head"

    def broken(_repo: str, _sha: str) -> bytes:
        return b"not a tarball"

    with contextlib.suppress(tarfile.TarError):
        checkout(broken, "o/r", "abc", dest)
    assert not dest.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["head.lock"]

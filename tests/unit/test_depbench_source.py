"""DepBench fetch: the archive's SHA-256 is checked against the manifest before anything is extracted. No network."""

import hashlib
import io
import json
import tarfile
import urllib.request
from pathlib import Path

import pytest

from ddra.bench.real import depbench_source
from ddra.bench.real.depbench_source import ArchiveError, extract, fetch, verify_archive
from ddra.bench.real.manifest import load_manifest

BENCHMARKS = Path(__file__).parents[2] / "benchmarks"


def tiny_archive(path: Path) -> str:
    """A tar.gz with the dataset layout (dataset/task_summary.json, dataset/tasks/x/), returning its sha256."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in (("dataset/task_summary.json", b"[]"), ("dataset/tasks/x/task.toml", b"name = 'x'\n")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    path.write_bytes(buf.getvalue())
    return hashlib.sha256(buf.getvalue()).hexdigest()


def test_a_matching_archive_is_extracted_into_the_layout_the_loader_reads(tmp_path: Path) -> None:
    sha = tiny_archive(tmp_path / "a.tar.gz")
    dataset = fetch(sha, root=tmp_path / "depbench", archive=tmp_path / "a.tar.gz")
    assert dataset == tmp_path / "depbench" / "dataset" / "dataset"
    assert json.loads((dataset / "task_summary.json").read_text()) == []


def test_a_wrong_hash_stops_before_anything_is_extracted(tmp_path: Path) -> None:
    tiny_archive(tmp_path / "a.tar.gz")
    with pytest.raises(ArchiveError, match="does not match"):
        extract(tmp_path / "a.tar.gz", "0" * 64, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_missing_archive_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ArchiveError, match="no archive"):
        verify_archive(tmp_path / "none.tar.gz", "0" * 64)


def test_a_download_with_the_wrong_hash_is_deleted(tmp_path: Path) -> None:
    tiny_archive(tmp_path / "a.tar.gz")
    body = (tmp_path / "a.tar.gz").read_bytes()
    with pytest.raises(ArchiveError, match="does not match"):
        fetch("0" * 64, root=tmp_path / "depbench", opener=lambda _url: io.BytesIO(body))
    assert not (tmp_path / "depbench" / "archive" / "ds.tar.gz").exists()
    assert not (tmp_path / "depbench" / "dataset").exists()


def test_a_good_download_is_cached_and_extracted(tmp_path: Path) -> None:
    sha = tiny_archive(tmp_path / "a.tar.gz")
    body = (tmp_path / "a.tar.gz").read_bytes()
    urls: list[str] = []

    def opener(url: str) -> io.BytesIO:
        urls.append(url)
        return io.BytesIO(body)

    fetch(sha, root=tmp_path / "depbench", opener=opener)
    fetch(sha, root=tmp_path / "depbench", opener=opener)  # the cached copy is checked again, not re-downloaded
    assert urls == [depbench_source.archive_url()]
    assert (tmp_path / "depbench" / "dataset" / "dataset" / "task_summary.json").is_file()


def test_an_oversized_download_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ArchiveError, match="larger than"):
        depbench_source.download("https://x/y", tmp_path / "d.tar.gz", lambda _u: io.BytesIO(b"x" * 10), max_bytes=5)
    assert list(tmp_path.iterdir()) == []


def test_a_plain_http_url_is_refused() -> None:
    with pytest.raises(ArchiveError, match="non-https"):
        depbench_source._open_url("http://example.com/a.tar.gz")


class _Redirected(io.BytesIO):
    def __init__(self, body: bytes, final_url: str) -> None:
        super().__init__(body)
        self.final_url = final_url

    def geturl(self) -> str:
        return self.final_url


def test_a_download_that_ends_on_a_non_https_url_is_refused(tmp_path: Path) -> None:
    def opener(_url: str) -> _Redirected:
        return _Redirected(b"data", "http://cdn.example/a.tar.gz")

    with pytest.raises(ArchiveError, match="non-https"):
        depbench_source.download("https://x/y", tmp_path / "d.tar.gz", opener)
    assert list(tmp_path.iterdir()) == []


def test_a_redirect_to_a_non_https_url_is_not_followed() -> None:
    handler = depbench_source._HttpsOnlyRedirects()
    req = urllib.request.Request("https://huggingface.co/x")
    with pytest.raises(ArchiveError, match="non-https"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://cdn.example/x")
    followed = handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.example/x")
    assert followed is not None
    assert followed.full_url == "https://cdn.example/x"


def test_both_manifests_pin_the_same_source_as_the_code() -> None:
    for suite in ("real", "real/python"):
        source = json.loads((BENCHMARKS / suite / "manifest.json").read_text())["source"]
        assert source["archive_sha256"] == depbench_source.ARCHIVE_SHA256
        assert source["url"] == depbench_source.archive_url()
        assert source["revision"] == depbench_source.REVISION
        assert depbench_source.REVISION in source["url"]
    assert load_manifest(BENCHMARKS / "real").source.archive_sha256 == depbench_source.ARCHIVE_SHA256

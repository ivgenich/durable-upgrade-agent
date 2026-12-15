"""Where the DepBench dataset comes from, and how `ddra-bench cases fetch` gets it.

The archive is checked against the manifest's `archive_sha256` before anything is extracted. A mismatch stops the
fetch and deletes the file it downloaded. A folder extracted by hand (DDRA_DEPBENCH_DIR) is not checked.
Source details, licence terms and the citation: docs/DEPBENCH.md.
"""

import hashlib
import shutil
import tarfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

from ddra.core.paths import work_dir

DATASET_URL = "https://huggingface.co/datasets/Depbench/build_from_source"
REVISION = "3eef955c222baa310ef039153755ec9d7cdb03f3"  # Hugging Face dataset revision
HELPER_REPO = "https://github.com/Jacksadventure/DepBench"
HELPER_COMMIT = "30033c20384c557456bdca7b59f6947ad16c384c"  # its MANIFEST.json pins the revision and the hash
ARCHIVE_NAME = "depbench-main-source-build201.tar.gz"
ARCHIVE_SHA256 = "00f641612d40e4d5fe9550a7f8eaee945277afb5a20bebab42028140d20b658d"
CITATION = (
    "Luo et al., 'Update from Hell: Can Coding Agents Survive Hidden Breakage in Dependency Upgrades?', "
    "arXiv:2608.30300, 2026"
)
LICENCE_NOTE = (
    "Helper code MIT; task content keeps each upstream repository's licence (not relicensed). "
    "Per-task licences: DepBench analysis/task_repository_metadata.csv; see docs/DEPBENCH.md"
)
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024  # the pinned archive is about 8.5 MB
_CHUNK = 1 << 20

Opener = Callable[[str], BinaryIO]


class ArchiveError(ValueError):
    """The DepBench archive is missing, too large, or its SHA-256 does not match the manifest."""


def archive_url(revision: str = REVISION) -> str:
    return f"{DATASET_URL}/resolve/{revision}/{ARCHIVE_NAME}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive(path: Path, expected: str) -> None:
    """Raise ArchiveError unless `path` exists and its SHA-256 equals `expected`."""
    if not path.is_file():
        raise ArchiveError(f"no archive at {path}")
    got = sha256_file(path)
    if got != expected.lower():
        raise ArchiveError(f"{path}: sha256 {got} does not match the manifest's archive_sha256 {expected}")


def _require_https(url: str) -> None:
    if not url.startswith("https://"):
        raise ArchiveError(f"refusing a non-https URL: {url}")


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another https URL (Hugging Face redirects the download to its CDN)."""

    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        _require_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url(url: str) -> BinaryIO:
    _require_https(url)
    opener = urllib.request.build_opener(_HttpsOnlyRedirects)
    response: BinaryIO = opener.open(url, timeout=60)
    return response


def download(url: str, dest: Path, opener: Opener = _open_url, max_bytes: int = MAX_ARCHIVE_BYTES) -> Path:
    """Stream `url` to `dest` (through a `.part` file), refusing more than `max_bytes`."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    size = 0
    try:
        with opener(url) as src, part.open("wb") as out:
            final = getattr(src, "geturl", None)
            if callable(final):
                _require_https(str(final()))  # where any redirects ended
            while chunk := src.read(_CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise ArchiveError(f"{url}: larger than {max_bytes} bytes")
                out.write(chunk)
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


def extract(archive: Path, expected: str, dest: Path) -> Path:
    """Check the hash, then extract into `dest` with tarfile's "data" filter. Returns the dataset folder."""
    verify_archive(archive, expected)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(dest, filter="data")
    dataset = dest / "dataset"
    if not (dataset / "task_summary.json").is_file():
        raise ArchiveError(f"{archive}: no dataset/task_summary.json inside")
    return dataset


def fetch(
    expected: str,
    root: Path | None = None,
    archive: Path | None = None,
    url: str | None = None,
    opener: Opener = _open_url,
) -> Path:
    """Get the archive (download it unless `archive` or the cached copy exists), check it, extract it.

    Layout: <root>/archive/ds.tar.gz and <root>/dataset/dataset/{task_summary.json,tasks/}, which is where
    `depbench.dataset_dir()` looks by default (root = <work dir>/depbench). Returns the dataset folder.
    """
    base = root or work_dir("depbench")
    cached = base / "archive" / "ds.tar.gz"
    if archive is None:
        archive = cached
        if not archive.is_file():
            download(url or archive_url(), archive, opener)
            try:
                verify_archive(archive, expected)
            except ArchiveError:
                archive.unlink(missing_ok=True)
                raise
    return extract(archive, expected, base / "dataset")

"""Get a repository's files at one commit, as plain files on the host. Never executed here.

Uses GitHub's tarball endpoint (one request, no git credentials on disk). The archive is untrusted:
extraction uses Python's "data" filter (no absolute paths, no escapes, no devices) and drops links,
and both the archive and its unpacked size are capped. The top folder GitHub adds ("owner-repo-sha/") is stripped.
Two paths that differ only in case (or Unicode normalisation) are refused: on a case-insensitive host (macOS) one
would silently overwrite the other, so what we check would not be what the repo holds.

Concurrency: after a crash DBOS may recover a run and its child round at once, and both rebuild the same folder.
checkout() takes an exclusive flock on "<dest>.lock" (next to dest), re-checks for a complete checkout once it
holds the lock, and unpacks into its own staging folder (a fresh tempdir in the same parent), which is renamed into
place with its completion marker already inside: `dest` is either absent or complete, never half-written.
"""

import fcntl
import io
import shutil
import tarfile
import tempfile
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

MAX_ARCHIVE_BYTES = 200 * 1024 * 1024
MAX_FILES = 50_000
MAX_UNPACKED_BYTES = 1024 * 1024 * 1024
MARKER_SUFFIX = ".ddra-checkout"  # <target>.ddra-checkout next to the folder: never part of the repository tree

FetchTarball = Callable[[str, str], bytes]  # (repo, sha) -> gzip tar bytes


class CheckoutError(RuntimeError):
    pass


def extract(archive: bytes, target: Path, *, marker: str | None = None) -> int:
    """Unpack into a private staging folder, then swap it in at `target`. Callers that may race hold dest_lock."""
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise CheckoutError(f"archive too large: {len(archive)} bytes")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", suffix=".partial", dir=target.parent))
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            members = _members(tar)
            for member in members:
                tar.extract(member, staging, filter="data")
        marker_file(target).unlink(missing_ok=True)  # the old marker must not vouch for the new tree
        _swap_in(staging, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if marker is not None:
        marker_file(target).write_text(marker)  # written last: a crash before this only means a re-checkout
    return len(members)


def marker_file(target: Path) -> Path:
    return target.with_name(target.name + MARKER_SUFFIX)


def _swap_in(staging: Path, target: Path) -> None:
    """Move an old (incomplete or other-sha) tree aside, then rename the staging folder into place."""
    if target.exists():
        trash = Path(tempfile.mkdtemp(prefix=f".{target.name}.", suffix=".old", dir=target.parent))
        target.rename(trash / "tree")
        shutil.rmtree(trash, ignore_errors=True)
    staging.rename(target)  # only a complete checkout ever appears at `target`


def _fold(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def _members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Files and dirs below the top folder, renamed, after the count, size and case-collision checks (all of them
    run before anything is written)."""
    members: list[tarfile.TarInfo] = []
    total = 0
    seen: dict[str, str] = {}  # folded path (and every parent) -> the spelling first seen
    for member in tar.getmembers():
        parts = member.name.split("/", 1)
        if len(parts) < 2 or not parts[1] or not (member.isfile() or member.isdir()):
            continue  # the top folder itself, links, devices: skipped
        if len(members) >= MAX_FILES:
            raise CheckoutError("too many files in archive")
        total += max(member.size, 0)
        if total > MAX_UNPACKED_BYTES:
            raise CheckoutError(f"archive unpacks to more than {MAX_UNPACKED_BYTES} bytes")
        member.name = parts[1].rstrip("/")
        segments = member.name.split("/")
        for i in range(1, len(segments) + 1):
            prefix = "/".join(segments[:i])
            first = seen.setdefault(_fold(prefix), prefix)
            if first != prefix:
                raise CheckoutError(f"paths differ only in case: {first!r} and {prefix!r}")
        members.append(member)
    return members


@contextmanager
def dest_lock(target: Path) -> Iterator[None]:
    """Exclusive, cross-thread and cross-process lock for one checkout folder (released when the fd closes)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.with_name(target.name + ".lock").open("a+b") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def is_complete(target: Path, sha: str) -> bool:
    marker = marker_file(target)
    return target.is_dir() and marker.is_file() and marker.read_text() == sha


def _drop_stale_staging(target: Path) -> None:
    """Leftovers of a killed extraction. Safe under dest_lock: no other extraction for this target is running.
    Only names made for this very target (".<name>.<random>.partial|.old", the random part has no dots)."""
    prefix = f".{target.name}."
    for entry in target.parent.iterdir():
        for suffix in (".partial", ".old"):
            middle = entry.name[len(prefix) : -len(suffix)]
            if entry.name.startswith(prefix) and entry.name.endswith(suffix) and middle and "." not in middle:
                shutil.rmtree(entry, ignore_errors=True)


def checkout(fetch: FetchTarball, repo: str, sha: str, target: Path) -> Path:
    """Idempotent and safe to call concurrently for the same target: a complete checkout is reused."""
    if is_complete(target, sha):
        return target
    with dest_lock(target):
        if is_complete(target, sha):  # another caller finished it while we waited
            return target
        _drop_stale_staging(target)
        extract(fetch(repo, sha), target, marker=sha)
    return target

"""A package tarball, read in memory and never unpacked: does it match an integrity, and what files does it hold?

Used by sandbox.yarn_bundled to prove that the files of a bundled package are the ones in its pinned parent's
tarball. Paths are given without the tarball's top folder (`package/`), the way npm and yarn unpack it.
"""

import base64
import hashlib
import io
import tarfile

# Strongest to weakest; anything else in an integrity string is ignored.
_ALGORITHMS = ("sha512", "sha384", "sha256", "sha1")
MAX_MEMBERS = 200_000
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024
OTHER = "other"  # a member that is not a regular file or a folder (a link, a device)
TWICE = "twice"  # a path that appears more than once
_CHUNK = 1024 * 1024


def matches(integrity: str, data: bytes) -> bool:
    """True when `data` has the hash of the strongest algorithm `integrity` lists (any of its hashes for that one)."""
    by_algo: dict[str, set[str]] = {}
    for item in integrity.split():
        algo, sep, digest = item.partition("-")
        if sep and algo in _ALGORITHMS:
            by_algo.setdefault(algo, set()).add(digest.split("?", 1)[0])
    for algo in _ALGORITHMS:
        if algo in by_algo:
            return base64.b64encode(hashlib.new(algo, data).digest()).decode() in by_algo[algo]
    return False


def file_hashes(tarball: bytes) -> dict[str, str] | None:
    """path -> sha256 hex of every regular file; OTHER for a link or device, TWICE for a repeated path. Folders are
    left out. None when the tarball cannot be read or is past the size caps."""
    found: dict[str, str] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
            for count, member in enumerate(tar, start=1):
                total += max(member.size, 0)
                if count > MAX_MEMBERS or total > MAX_UNPACKED_BYTES:
                    return None
                name = member.name.removeprefix("./").rstrip("/")
                rel = name.split("/", 1)[1] if "/" in name else ""
                if not rel or member.isdir():
                    continue
                if rel in found:
                    found[rel] = TWICE
                    continue
                found[rel] = _sha256(tar, member) if member.isfile() else OTHER
    except tarfile.TarError, OSError, EOFError, ValueError:
        return None
    return found


def _sha256(tar: tarfile.TarFile, member: tarfile.TarInfo) -> str:
    digest = hashlib.sha256()
    handle = tar.extractfile(member)
    if handle is None:
        return OTHER
    while chunk := handle.read(_CHUNK):
        digest.update(chunk)
    return digest.hexdigest()

"""One off-host copy: encrypt the dump, copy it, read it back, compare size and SHA-256, record the result.

Work files go to `.offhost/` in the backups folder (mode 0700) and are deleted after; nothing there matches the
dump names that backups, prune and the "no backup" alert look at. Leftovers of a run that was killed are removed at
the start of the next. The remote name is the dump's name plus `.enc`. Old copies are not deleted here: set a
lifecycle rule on the bucket, or clean the destination with your own tool.
"""

import hashlib
import os
import re
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from ddra.offhost import envelope, status
from ddra.offhost.config import CopyConfig
from ddra.offhost.transport import CopyError

WORK = ".offhost"
SUFFIX = ".enc"
FETCH_MAX_BYTES = 16 * 1024**3  # a fetched copy over this is refused: a bad destination cannot fill the disk
COPY_NAME = re.compile(r"ddra-\d{8}T\d{6}Z\.dump\.enc")
# Only the work files ddra itself makes in an --out folder; never anything else that is there.
LEFTOVER = re.compile(r"(ddra-\d{8}T\d{6}Z\.dump\.enc|\.ddra-open)\.(download|opening)(\.partial)?")
OPEN_TMP = ".ddra-open"


@dataclass(frozen=True)
class Copied:
    name: str  # the remote name
    size: int
    sha256: str  # of the encrypted file


def file_digest(path: Path) -> tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while chunk := f.read(envelope.CHUNK):
            h.update(chunk)
            size += len(chunk)
    return size, h.hexdigest()


def _unlink_file(path: Path) -> None:
    """Remove a regular file or a symbolic link (the link, never what it points to); leave anything else."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
        path.unlink(missing_ok=True)


def work_dir(backup_dir: Path) -> Path:
    work = backup_dir / WORK
    try:
        mode = os.lstat(work).st_mode
    except FileNotFoundError:
        work.mkdir(mode=0o700)
        mode = os.lstat(work).st_mode
    if not stat.S_ISDIR(mode):  # a symbolic link included: never follow it out of the backups folder
        raise CopyError(f"{work} is not a plain folder (a symbolic link?): remove it")
    work.chmod(0o700)
    for old in work.iterdir():  # a killed run's sealed copy or read-back
        _unlink_file(old)
    return work


def _clean(out_dir: Path, keep: Path | None = None) -> None:
    """Remove leftovers of a killed fetch or open in `out_dir`, never `keep` (the file being opened)."""
    for old in out_dir.iterdir():
        if LEFTOVER.fullmatch(old.name) and not (keep is not None and _same(old, keep)):
            _unlink_file(old)


def _same(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


def send(dump: Path, cfg: CopyConfig, backup_dir: Path, *, now: float | None = None) -> Copied:
    """Copy `dump` off the host and record the result in the status file. Raises CopyError or EnvelopeError (also
    recorded) when any step fails, the read-back included."""
    try:
        done = _send(dump, cfg, backup_dir)
    except Exception as exc:  # recorded, so the alert says why; our own errors carry fixed texts only
        ours = isinstance(exc, CopyError | envelope.EnvelopeError)
        status.record_error(backup_dir, str(exc) if ours else f"unexpected error ({type(exc).__name__})", now=now)
        raise
    status.record_ok(backup_dir, name=done.name, size=done.size, sha256=done.sha256, now=now)
    return done


def _send(dump: Path, cfg: CopyConfig, backup_dir: Path) -> Copied:
    key = envelope.load_key(cfg.key_file)
    work = work_dir(backup_dir)
    name = dump.name + SUFFIX
    sealed = work / name
    back = work / (name + ".readback")
    try:
        envelope.seal(dump, sealed, key, dump.name)
        size, digest = file_digest(sealed)
        cfg.transport.put(sealed, name)
        back.unlink(missing_ok=True)
        cfg.transport.get(name, back, max_bytes=size, what="read-back")
        if not back.exists():
            raise CopyError("read-back wrote no file")
        if file_digest(back) != (size, digest):
            raise CopyError("read-back differs from the copy sent (size or SHA-256)")
    finally:
        sealed.unlink(missing_ok=True)
        back.unlink(missing_ok=True)
    return Copied(name, size, digest)


def newest_dump(backup_dir: Path) -> Path | None:
    dumps = sorted(backup_dir.glob("ddra-*.dump"))
    return dumps[-1] if dumps else None


def fetch(cfg: CopyConfig, name: str, out_dir: Path, *, max_bytes: int = FETCH_MAX_BYTES) -> Path:
    """Download `name` (a remote name, `...dump.enc`, or the dump name), check it and decrypt it into `out_dir`.
    Writes `<out_dir>/<dump name>` (0600) only when the integrity check passed."""
    remote = name if name.endswith(SUFFIX) else name + SUFFIX
    if "/" in remote or remote.startswith("."):
        raise CopyError("give the copy's file name only, as `ddra-<time>.dump.enc`")
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    _clean(out_dir)
    got = out_dir / (remote + ".download")
    try:
        cfg.transport.get(remote, got, max_bytes=max_bytes)
        return open_file(got, cfg.key_file, out_dir, expect=remote.removesuffix(SUFFIX), clean=False)
    finally:
        got.unlink(missing_ok=True)


def expected_name(sealed: Path) -> str | None:
    """The dump name a copy must carry, when its file name is one we gave it (`ddra-<time>.dump.enc`)."""
    return sealed.name.removesuffix(SUFFIX) if COPY_NAME.fullmatch(sealed.name) else None


def open_file(sealed: Path, key_file: Path, out_dir: Path, *, expect: str | None = None, clean: bool = True) -> Path:
    """Check and decrypt an encrypted copy you already have. Writes `<out_dir>/<dump name>` (0600). A file named
    `ddra-<time>.dump.enc` must carry that dump's name, so an older copy renamed to a newer name is refused."""
    key = envelope.load_key(key_file)
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if clean:
        _clean(out_dir, keep=sealed)
    own = sealed.name.removesuffix(".download")
    tmp = out_dir / ((own if COPY_NAME.fullmatch(own) else OPEN_TMP) + ".opening")
    name = envelope.open_copy(sealed, tmp, key, expect_name=expect or expected_name(sealed))
    if "/" in name or name.startswith(".") or not name.endswith(".dump"):
        tmp.unlink(missing_ok=True)
        raise envelope.EnvelopeError("the copy carries an unexpected dump name")
    target = out_dir / name
    if target.exists():
        tmp.unlink(missing_ok=True)
        raise CopyError(f"{target} exists already: move it away or pick another --out folder")
    shutil.move(tmp, target)
    return target

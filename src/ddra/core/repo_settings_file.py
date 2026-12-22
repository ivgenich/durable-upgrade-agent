"""Load the per-repository settings file (DDRA_REPO_SETTINGS), or fall back to DDRA_REPOS.

The file is TOML, read once at start (app/main.py) and passed on. It is opened once without following a symbolic
link (O_NOFOLLOW), and the checks read that open file (fstat), so it cannot be swapped between check and read. It is
refused, and the service does not start, when:
- it is a symbolic link, not a regular file, or larger than MAX_BYTES;
- it or any folder above it, up to /, can be written by group or others (as OpenSSH's StrictModes checks). A folder
  owned by root with the sticky bit, such as /tmp, is the one exception: only an entry's owner or root can rename or
  replace it. The folders are those of the path as written (read with lstat, so a link is checked as
  itself) and those of the path with every link resolved;
- it or any of those folders is owned by anyone but root or DDRA_REPO_SETTINGS_OWNER;
- it or any of those folders is owned by the service's own user, even when DDRA_REPO_SETTINGS_OWNER names it: that
  user could rename or replace the file and raise its own caps at the next restart;
- the service's own user can write it or its own folder (an ACL, say; only these two are checked for ACLs);
- it is not valid TOML, or it fails the models in core/repo_settings.py (unknown keys included);
- it lists this service's own App as an update bot (refuse_own_app).

DDRA_REPO_SETTINGS_SELF_OWNED=true is the override for one Mac, where the service runs as the owner's own user: it
accepts a file and folders that user owns and can write, with a warning at every start.
"""

import errno
import logging
import os
import pwd
import stat
import tomllib
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy, SettingsFile

log = logging.getLogger(__name__)
MAX_BYTES = 1024 * 1024


class RepoSettingsError(RuntimeError):
    pass


def _writable(path: Path) -> bool:
    return os.access(path, os.W_OK)


def load(
    path: Path,
    *,
    owner: str | None = None,
    self_owned: bool = False,
    euid: Callable[[], int] = os.geteuid,
    writable: Callable[[Path], bool] = _writable,
) -> RepoPolicy:
    path = path.expanduser().absolute()  # links not resolved: each folder on the way is checked
    allowed = _allowed_owners(owner, self_owned, euid())
    text = _read_checked(path, allowed, self_owned=self_owned, writable=writable)
    try:
        raw = tomllib.loads(text.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise RepoSettingsError(f"{path}: not valid TOML ({exc})") from None
    try:
        parsed = SettingsFile.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'file'}: {e['msg']}" for e in exc.errors())
        raise RepoSettingsError(f"{path}: {problems}") from None
    return RepoPolicy.from_file(parsed, source=str(path))


def from_settings(settings: Settings) -> RepoPolicy:
    """The file when DDRA_REPO_SETTINGS is set (DDRA_REPOS must then be empty), else DDRA_REPOS."""
    if settings.repo_settings is None:
        return RepoPolicy.from_repo_list(settings.repo_list, settings.push_policy)
    if settings.repo_list:
        raise RepoSettingsError("set DDRA_REPO_SETTINGS or DDRA_REPOS, not both: the file lists the repositories")
    policy = load(
        settings.repo_settings, owner=settings.repo_settings_owner, self_owned=settings.repo_settings_self_owned
    )
    if settings.github_app_slug:
        refuse_own_app(policy, f"{settings.github_app_slug}[bot]")
    return policy


def refuse_own_app(policy: RepoPolicy, bot_login: str) -> None:
    """ddra never works for itself. It opens no pull requests, so such an entry can only be a mistake."""
    for name in policy.names:
        if bot_login.lower() in policy.update_bots(name):
            raise RepoSettingsError(
                f"{policy.source}: repos.{name}.extra_update_bots: {bot_login!r} is this service's own App"
            )


def _uid_of(owner: str) -> int:
    if owner.isdigit():
        return int(owner)
    try:
        return pwd.getpwnam(owner).pw_uid
    except KeyError:
        raise RepoSettingsError(f"DDRA_REPO_SETTINGS_OWNER names no user: {owner!r}") from None


def _allowed_owners(owner: str | None, self_owned: bool, uid: int) -> set[int]:
    """Root and the named owner; never the service's own user, unless the Mac override is on."""
    allowed = {0} | ({_uid_of(owner)} if owner else set())
    if self_owned:
        return allowed | {uid}
    return allowed - {uid}


def _read_checked(path: Path, allowed: set[int], *, self_owned: bool, writable: Callable[[Path], bool]) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        hint = " (a symbolic link is refused)" if exc.errno == errno.ELOOP else ""
        raise RepoSettingsError(f"{path}: cannot open ({exc.strerror}){hint}") from None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise RepoSettingsError(f"{path}: not a regular file")
    with os.fdopen(fd, "rb") as f:
        if st.st_size > MAX_BYTES:
            raise RepoSettingsError(f"{path}: larger than {MAX_BYTES} bytes")
        _check_owner(path, st, allowed, "the file")
        _check_folders(path, allowed)
        if self_owned:
            log.warning("%s: DDRA_REPO_SETTINGS_SELF_OWNED is on: the service could change its own limits", path)
        else:
            for target in (path, path.parent):
                if writable(target):
                    raise RepoSettingsError(
                        f"{target}: the service's own user can write it, so it could raise its own limits"
                        " (DDRA_REPO_SETTINGS_SELF_OWNED=true accepts that, for one Mac)"
                    )
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise RepoSettingsError(f"{path}: larger than {MAX_BYTES} bytes")
    return data


def _check_folders(path: Path, allowed: set[int]) -> None:
    """Every folder above the path as written, each read with lstat (a symbolic link is checked as the link: its
    owner, as its own mode means nothing), then every folder above the path with all links resolved. On macOS
    /etc is a link to /private/etc, so both /etc (the link) and /private, /private/etc are checked."""
    for folder in path.parents:
        st = folder.lstat()
        if stat.S_ISLNK(st.st_mode):
            _check_owner(folder, st, allowed, "a link above the file", mode=False)
        else:
            _check_owner(folder, st, allowed, "a folder above the file", sticky_ok=True)
    written = set(path.parents)
    for folder in path.resolve().parents:
        if folder not in written:
            _check_owner(folder, folder.stat(), allowed, "a folder above the file", sticky_ok=True)


def _shared_sticky(st: os.stat_result) -> bool:
    """A folder like /tmp: owned by root, with the sticky bit. Others may add entries, but only an entry's owner or
    root can rename or delete it, so the next folder down cannot be swapped. That folder is checked on its own."""
    return stat.S_ISDIR(st.st_mode) and bool(st.st_mode & stat.S_ISVTX) and st.st_uid == 0


def _check_owner(
    path: Path, st: os.stat_result, allowed: set[int], what: str, *, mode: bool = True, sticky_ok: bool = False
) -> None:
    """sticky_ok is set only for folders above the file, never for the file itself."""
    if mode and st.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not (sticky_ok and _shared_sticky(st)):
        raise RepoSettingsError(f"{path}: {what} is writable by group or others")
    if st.st_uid not in allowed:
        raise RepoSettingsError(
            f"{path}: {what} is owned by uid {st.st_uid}; it must be owned by root or DDRA_REPO_SETTINGS_OWNER, and"
            " not by the service's own user (DDRA_REPO_SETTINGS_SELF_OWNED=true accepts that user, for one Mac)"
        )

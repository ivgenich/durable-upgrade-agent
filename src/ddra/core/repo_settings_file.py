"""Load the per-repository settings file (DDRA_REPO_SETTINGS), or fall back to DDRA_REPOS.

The file is TOML, read once at start. It is refused, and the service does not start, when:
- it is not a regular file, or it is larger than MAX_BYTES;
- it or its folder can be written by group or others;
- it is owned by anyone but root or DDRA_REPO_SETTINGS_OWNER;
- the service's own user can write it or its folder (so a compromised service could raise its own caps at the next
  restart);
- it is not valid TOML, or it fails the models in core/repo_settings.py (unknown keys included).

DDRA_REPO_SETTINGS_SELF_OWNED=true is the override for one Mac, where the service runs as the owner's own user: it
accepts a file that user owns and can write, with a warning at every start.
"""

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
    path = path.expanduser()
    _check_access(path, owner=owner, self_owned=self_owned, uid=euid(), writable=writable)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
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
    return load(
        settings.repo_settings, owner=settings.repo_settings_owner, self_owned=settings.repo_settings_self_owned
    )


def _uid_of(owner: str) -> int:
    if owner.isdigit():
        return int(owner)
    try:
        return pwd.getpwnam(owner).pw_uid
    except KeyError:
        raise RepoSettingsError(f"DDRA_REPO_SETTINGS_OWNER names no user: {owner!r}") from None


def _check_access(
    path: Path, *, owner: str | None, self_owned: bool, uid: int, writable: Callable[[Path], bool]
) -> None:
    try:
        st = path.stat()
    except OSError as exc:
        raise RepoSettingsError(f"{path}: cannot read ({exc.strerror})") from None
    if not stat.S_ISREG(st.st_mode):
        raise RepoSettingsError(f"{path}: not a regular file")
    if st.st_size > MAX_BYTES:
        raise RepoSettingsError(f"{path}: larger than {MAX_BYTES} bytes")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise RepoSettingsError(f"{path}: writable by group or others (chmod 644 or 640)")
    folder = path.resolve().parent
    if folder.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise RepoSettingsError(f"{folder}: the folder is writable by group or others")
    owners = {0} | ({_uid_of(owner)} if owner else set()) | ({uid} if self_owned else set())
    if st.st_uid not in owners:
        raise RepoSettingsError(
            f"{path}: owned by uid {st.st_uid}; it must be owned by root or DDRA_REPO_SETTINGS_OWNER"
            " (DDRA_REPO_SETTINGS_SELF_OWNED=true accepts the service's own user, for one Mac)"
        )
    if self_owned:
        log.warning("%s: DDRA_REPO_SETTINGS_SELF_OWNED is on: the service could change its own limits", path)
        return
    for target in (path, folder):
        if writable(target):
            raise RepoSettingsError(
                f"{target}: the service's own user can write it, so it could raise its own limits"
                " (DDRA_REPO_SETTINGS_SELF_OWNED=true accepts that, for one Mac)"
            )

"""What every check reads, gathered once: the settings, the repo settings as the service loads them, the GitHub
installation and repository, and a read-only database connection when one can be opened."""

from dataclasses import dataclass
from typing import Any

import jwt

from ddra.admin.doctor.github_read import Reader
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
from ddra.github.client import MOVED_MARK
from ddra.github.errors import GitHubError
from ddra.storage.db import Conn


@dataclass(frozen=True)
class Facts:
    repo: str  # as the operator typed it
    settings: Settings
    policy: RepoPolicy | None  # None: the settings could not be loaded (policy_error says why)
    policy_error: str
    reader: Reader
    installation: dict[str, Any] | None  # None: not installed, or not read (install_error)
    install_error: str
    repository: dict[str, Any] | None  # None: not read with the repo's token (repo_error)
    repo_error: str
    db: Conn | None  # read-only (doctor/db_read.py); None: not reachable (db_error)
    db_error: str
    schema_note: str = ""  # not "": the schema is not this code's (doctor/db_read.schema_note); no table is read

    @property
    def name(self) -> str:
        """GitHub's spelling of the repo when it was read, else the operator's."""
        if self.repository and isinstance(self.repository.get("full_name"), str):
            return str(self.repository["full_name"])
        return self.repo

    @property
    def account_id(self) -> int | None:
        account = (self.installation or {}).get("account") or {}
        value = account.get("id") if isinstance(account, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


# A missing or unreadable App key (OSError), a key that is not a key (ValueError, PyJWTError): said on a line.
LOCAL_ERRORS: tuple[type[Exception], ...] = (OSError, ValueError, jwt.PyJWTError)
KEY_HINT = "run doctor as the service's own user, with its settings: the App key must be readable"
MOVED = "GitHub answered without the {what} " + MOVED_MARK + ": GitHub redirects the old name"


def read_github(reader: Reader, repo: str) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None, str]:
    """(installation, why not, repository, why not). The repository is read only when an installation holds it.
    A 301 for a renamed or moved repo is a MovedError from the client, whose text carries MOVED_MARK. An answer
    without the object's id or full_name is an error too, never an installation or a repo."""
    try:
        installation = reader.installation(repo)
    except GitHubError as exc:
        return None, f"the installation lookup failed: {exc}", None, "not read: the installation lookup failed"
    except LOCAL_ERRORS as exc:
        return None, f"the App key could not be used ({type(exc).__name__}: {exc}); {KEY_HINT}", None, "not read"
    if installation is None:
        return None, "", None, "not read: the App is not installed on the repo"
    if not isinstance(installation.get("id"), int):
        return None, MOVED.format(what="installation"), None, "not read: the installation lookup failed"
    try:
        repository = reader.repository(repo)
    except GitHubError as exc:
        return installation, "", None, str(exc)
    except LOCAL_ERRORS as exc:
        return installation, "", None, f"the App key could not be used ({type(exc).__name__}: {exc}); {KEY_HINT}"
    if not isinstance(repository.get("full_name"), str):
        return installation, "", None, MOVED.format(what="repo")
    return installation, "", repository, ""

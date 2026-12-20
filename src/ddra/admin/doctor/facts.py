"""What every check reads, gathered once: the settings, the repo settings as the service loads them, the GitHub
installation and repository, and a read-only database connection when one can be opened."""

from dataclasses import dataclass
from typing import Any

from ddra.admin.doctor.github_read import Reader
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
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


def read_github(reader: Reader, repo: str) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None, str]:
    """(installation, why not, repository, why not). The repository is read only when an installation holds it."""
    try:
        installation = reader.installation(repo)
    except GitHubError as exc:
        return None, f"the installation lookup failed: {exc}", None, "not read: the installation lookup failed"
    if installation is None:
        return None, "", None, "not read: the App is not installed on the repo"
    try:
        return installation, "", reader.repository(repo), ""
    except GitHubError as exc:
        return installation, "", None, str(exc)

"""Who may decide: a repo collaborator with admin, maintain or write access, read back from GitHub."""

from ddra.github.client import GitHubClient
from ddra.github.errors import RequestRejectedError

WRITE_ROLES = {"admin", "maintain", "write"}


def can_write(gh: GitHubClient, repo: str, login: str) -> bool:
    try:
        body = gh.get(f"/repos/{repo}/collaborators/{login}/permission")
    except RequestRejectedError:
        return False  # unknown user or not visible to us: no write access we can prove
    if not isinstance(body, dict):
        return False  # an answer we cannot read proves nothing
    return body.get("role_name") in WRITE_ROLES or body.get("permission") in ("admin", "write")

"""Parse one GraphQL search node (a pull request) into the facts the screen needs. Untrusted data: parsed only."""

from dataclasses import dataclass
from typing import Any

BOT_LOGINS = frozenset({"dependabot[bot]", "renovate[bot]", "dependabot-preview[bot]"})  # as commit authors
PR_BOTS = frozenset({"dependabot", "renovate", "dependabot-preview"})  # as PR authors (GraphQL drops "[bot]")


@dataclass(frozen=True, slots=True)
class Commit:
    sha: str
    author: str  # GitHub login, "" when the commit's author is not linked to an account
    parents: tuple[str, ...]
    checks: str  # SUCCESS | FAILURE | ERROR | PENDING | EXPECTED | "" (no checks)

    @property
    def is_bot(self) -> bool:
        return self.author.endswith("[bot]")


@dataclass(frozen=True, slots=True)
class PullRequest:
    repo: str  # owner/name
    number: int
    title: str
    url: str
    merged_at: str
    author: str
    license: str  # SPDX id, "" when GitHub has none
    is_fork: bool
    is_archived: bool
    stars: int
    language: str
    total_commits: int
    commits: tuple[Commit, ...]

    @property
    def key(self) -> str:
        return f"{self.repo}#{self.number}"


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _commit(node: dict[str, Any]) -> Commit:
    c = node.get("commit") or {}
    user = ((c.get("author") or {}).get("user") or {}).get("login")
    parents = tuple(_str(p.get("oid")) for p in ((c.get("parents") or {}).get("nodes") or []))
    return Commit(_str(c.get("oid")), _str(user), parents, _str((c.get("statusCheckRollup") or {}).get("state")))


def parse(node: dict[str, Any]) -> PullRequest | None:
    """None for a search hit that is not a pull request (or lacks the fields)."""
    repo = node.get("repository") or {}
    if not node.get("number") or not repo.get("nameWithOwner"):
        return None
    commits = node.get("commits") or {}
    return PullRequest(
        repo=_str(repo["nameWithOwner"]),
        number=int(node["number"]),
        title=_str(node.get("title")),
        url=_str(node.get("url")),
        merged_at=_str(node.get("mergedAt")),
        author=_str((node.get("author") or {}).get("login")),
        license=_str((repo.get("licenseInfo") or {}).get("spdxId")),
        is_fork=bool(repo.get("isFork")),
        is_archived=bool(repo.get("isArchived")),
        stars=int(repo.get("stargazerCount") or 0),
        language=_str((repo.get("primaryLanguage") or {}).get("name")),
        total_commits=int(commits.get("totalCount") or 0),
        commits=tuple(_commit(n) for n in commits.get("nodes") or []),
    )

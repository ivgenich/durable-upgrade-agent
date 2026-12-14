"""One commit on a branch via createCommitOnBranch, and the reconcile lookup by parent + op-key trailer."""

import base64
from dataclasses import dataclass
from typing import Any, Literal

from ddra.github.client import GitHubClient

OP_TRAILER = "Ddra-Op"
MUTATION = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid } }
}"""


@dataclass(frozen=True)
class CommitRequest:
    repo: str  # owner/name
    branch: str
    expected_head: str
    headline: str
    op_key: str
    additions: dict[str, bytes]
    deletions: tuple[str, ...] = ()
    author: str | None = None  # the App's bot login; reconcile accepts only commits it made (None: tests only)

    @property
    def trailer(self) -> str:
        return f"{OP_TRAILER}: {self.op_key}"


@dataclass(frozen=True)
class CommitOutcome:
    kind: Literal["created", "stale", "not_found", "error"]
    oid: str | None = None
    message: str = ""


def create_commit(gh: GitHubClient, req: CommitRequest) -> CommitOutcome:
    result = gh.graphql(
        MUTATION,
        {
            "input": {
                "branch": {"repositoryNameWithOwner": req.repo, "branchName": req.branch},
                "message": {"headline": req.headline, "body": req.trailer},
                "fileChanges": {
                    "additions": [
                        {"path": p, "contents": base64.b64encode(c).decode()} for p, c in req.additions.items()
                    ],
                    "deletions": [{"path": p} for p in req.deletions],
                },
                "expectedHeadOid": req.expected_head,
            }
        },
    )
    errors = result.get("errors") or []
    if errors:
        kind = errors[0].get("type", "")
        message = str(errors[0].get("message", ""))
        if kind == "STALE_DATA":
            return CommitOutcome("stale", message=message)
        if kind == "NOT_FOUND":
            return CommitOutcome("not_found", message=message)
        return CommitOutcome("error", message=f"{kind}: {message}")
    return CommitOutcome("created", oid=result["data"]["createCommitOnBranch"]["commit"]["oid"])


def branch_head(gh: GitHubClient, repo: str, branch: str) -> str:
    ref = gh.get(f"/repos/{repo}/git/ref/heads/{branch}")
    return str(ref["object"]["sha"])


GITHUB_COMMITTER = "web-flow"  # createCommitOnBranch commits are committed and signed by GitHub


def _made_by(commit: dict[str, Any], author: str) -> bool:
    """Authored by our App and committed + signed by GitHub, as createCommitOnBranch does. A writer can copy our
    trailer, and can even get our bot as the author login (by its noreply e-mail), but not GitHub's signature."""
    login = (commit.get("author") or {}).get("login")
    committer = (commit.get("committer") or {}).get("login")
    verified = ((commit.get("commit") or {}).get("verification") or {}).get("verified") is True
    return login == author and committer == GITHUB_COMMITTER and verified


def _is_ours(commit: dict[str, Any], parent: str, op_key: str, author: str | None) -> bool:
    """Our commit: its parent is the head we wrote against, its message carries our trailer, and (when the App's
    login is known) the App made it."""
    parents = {p["sha"] for p in commit["parents"]}
    trailer = f"{OP_TRAILER}: {op_key}" in commit["commit"]["message"].splitlines()
    return parent in parents and trailer and (author is None or _made_by(commit, author))


def find_commit_by_op_key(
    gh: GitHubClient, repo: str, branch: str, parent: str, op_key: str, author: str | None = None
) -> str | None:
    for commit in gh.get(f"/repos/{repo}/commits", sha=branch, per_page=30):
        if _is_ours(commit, parent, op_key, author):
            return str(commit["sha"])
    return None


def commit_is_ours(gh: GitHubClient, repo: str, sha: str, parent: str, op_key: str, author: str | None = None) -> bool:
    """The one commit `sha` read directly: covers a list page that is stale or does not reach our commit."""
    return _is_ours(gh.get(f"/repos/{repo}/commits/{sha}"), parent, op_key, author)

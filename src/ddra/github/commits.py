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


def _is_ours(commit: dict[str, Any], parent: str, op_key: str) -> bool:
    """Our commit is the one whose parent is the head we wrote against and whose message carries our trailer."""
    parents = {p["sha"] for p in commit["parents"]}
    return parent in parents and f"{OP_TRAILER}: {op_key}" in commit["commit"]["message"].splitlines()


def find_commit_by_op_key(gh: GitHubClient, repo: str, branch: str, parent: str, op_key: str) -> str | None:
    for commit in gh.get(f"/repos/{repo}/commits", sha=branch, per_page=30):
        if _is_ours(commit, parent, op_key):
            return str(commit["sha"])
    return None


def commit_is_ours(gh: GitHubClient, repo: str, sha: str, parent: str, op_key: str) -> bool:
    """The one commit `sha` read directly: covers a list page that is stale or does not reach our commit."""
    return _is_ours(gh.get(f"/repos/{repo}/commits/{sha}"), parent, op_key)

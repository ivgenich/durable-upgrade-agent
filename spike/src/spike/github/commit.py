"""createCommitOnBranch with an expected head: GitHub checks the branch tip atomically."""

import base64
from typing import Any

from spike.github.api import GitHub

MUTATION = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid url committedDate } }
}"""

OP_TRAILER = "Ddra-Op"


def commit_files(gh: GitHub, *, repo: str, branch: str, expected_head: str, headline: str, op_key: str,
                 files: dict[str, str]) -> tuple[int, dict[str, Any]]:
    additions = [{"path": p, "contents": base64.b64encode(c.encode()).decode()} for p, c in files.items()]
    return gh.graphql(MUTATION, {"input": {
        "branch": {"repositoryNameWithOwner": repo, "branchName": branch},
        "message": {"headline": headline, "body": f"{OP_TRAILER}: {op_key}"},
        "fileChanges": {"additions": additions},
        "expectedHeadOid": expected_head,
    }})


def branch_head(gh: GitHub, repo: str, branch: str) -> str:
    status, body = gh.get(f"/repos/{repo}/git/ref/heads/{branch}")
    if status != 200:
        raise RuntimeError(f"cannot read {branch}: {status} {body}")
    return body["object"]["sha"]


def find_by_op_key(gh: GitHub, repo: str, branch: str, parent: str, op_key: str) -> str | None:
    """Reconcile: is there a commit on the branch whose parent is `parent` and whose trailer is our op key?"""
    _, commits = gh.get(f"/repos/{repo}/commits", sha=branch, per_page=20)
    for c in commits:
        if any(p["sha"] == parent for p in c["parents"]) and f"{OP_TRAILER}: {op_key}" in c["commit"]["message"]:
            return c["sha"]
    return None

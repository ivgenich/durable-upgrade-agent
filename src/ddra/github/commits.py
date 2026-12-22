"""One commit on a branch via createCommitOnBranch, and the reconcile lookup by parent + op-key trailer."""

import base64
import re
from dataclasses import dataclass
from typing import Any, Literal

from ddra.github.client import GitHubClient
from ddra.github.errors import RequestRejectedError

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
    author: str | None = None  # the App's bot login; reconcile accepts only commits it made (None: tests only)

    @property
    def trailer(self) -> str:
        return f"{OP_TRAILER}: {self.op_key}"


# GraphQL error types that mean GitHub refused the write: nothing was committed, and asking again gets the same.
REFUSALS = frozenset({"FORBIDDEN", "NOT_FOUND", "UNPROCESSABLE", "INSUFFICIENT_SCOPES"})


@dataclass(frozen=True)
class CommitOutcome:
    # unclear: an error without a known refusal type (GitHub's own timeout message has none), or an answer with
    # neither errors nor a commit. The write may have landed, so the caller reconciles before anything else.
    kind: Literal["created", "stale", "error", "unclear"]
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
                },
                "expectedHeadOid": req.expected_head,
            }
        },
    )
    errors = result.get("errors") or []
    if errors:
        first = errors[0] if isinstance(errors, list) and isinstance(errors[0], dict) else {}
        kind = str(first.get("type") or "")
        message = str(first.get("message", ""))[:500]
        if kind == "STALE_DATA":
            return CommitOutcome("stale", message=message)
        if kind in REFUSALS:
            return CommitOutcome("error", message=f"{kind}: {message}")
        return CommitOutcome("unclear", message=f"{kind or 'untyped'}: {message}")
    oid = _created_oid(result)
    if oid is None:
        return CommitOutcome("unclear", message="no error and no commit in the answer")
    return CommitOutcome("created", oid=oid)


def _created_oid(result: dict[str, Any]) -> str | None:
    commit = ((result.get("data") or {}).get("createCommitOnBranch") or {}).get("commit") or {}
    oid = commit.get("oid") if isinstance(commit, dict) else None
    return oid if isinstance(oid, str) and oid else None


def branch_head(gh: GitHubClient, repo: str, branch: str) -> str:
    ref = gh.get(f"/repos/{repo}/git/ref/heads/{branch}")
    return str(ref["object"]["sha"])


def branch_gone(gh: GitHubClient, repo: str, branch: str) -> bool:
    """True only when the branch itself answers 404 while the repo can still be read. GitHub answers 404 for a repo
    we lost access to as well (the App uninstalled), and that says nothing about the branch."""
    try:
        branch_head(gh, repo, branch)
    except RequestRejectedError as exc:
        if not _MISSING.search(str(exc)):
            return False
    else:
        return False
    try:
        gh.get(f"/repos/{repo}")
    except RequestRejectedError:
        return False
    return True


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


COMPARE_PAGE = 100


def find_commit_since(
    gh: GitHubClient, repo: str, parent: str, head: str, op_key: str, author: str | None = None
) -> str | None:
    """Our commit among the commits from `parent` to `head` (oldest first), when more than the newest 30 landed on
    top of it. Our commit's parent is `parent`, so it is among the first commits of the comparison. A `parent`
    GitHub no longer knows (force-pushed away) means it is not there."""
    try:
        body = gh.get(f"/repos/{repo}/compare/{parent}...{head}", per_page=COMPARE_PAGE)
    except RequestRejectedError:
        return None
    commits = body.get("commits") if isinstance(body, dict) else None
    for commit in commits if isinstance(commits, list) else []:
        if isinstance(commit, dict) and _is_ours(commit, parent, op_key, author):
            return str(commit["sha"])
    return None


def commit_is_ours(gh: GitHubClient, repo: str, sha: str, parent: str, op_key: str, author: str | None = None) -> bool:
    """The one commit `sha` read directly: covers a list page that is stale or does not reach our commit."""
    return _is_ours(gh.get(f"/repos/{repo}/commits/{sha}"), parent, op_key, author)


ACTIVITY_PAGE = 100


def find_removed_commit(
    gh: GitHubClient,
    repo: str,
    branch: str,
    parent: str,
    op_key: str,
    author: str | None = None,
    *,
    branch_deleted: bool = False,
) -> str | None:
    """Our commit, if it landed on `branch` and the branch was then taken away from it (V1-01): the repository
    activity log keeps each event's `before`. Every kind of event is read (RA-04): our commit is the `before` of the
    earliest event that moved the branch off it, whether that was a force-push, a push on top (later force-pushed
    back), or a branch deletion (the branch then created again). Raises RequestRejectedError when the log cannot be
    read or is not a list (the caller must then not write again). A `before` commit GitHub no longer has (404, or
    422 for an unknown SHA: an old commit that was garbage-collected) is not ours to find, so it is skipped.

    `branch_deleted`: each event's `after` is read too, for a log that shows our push but not yet the deletion. Not
    for a branch that exists: our commit as an `after` may still be on it, behind a branch read that is late."""
    activity = gh.get(f"/repos/{repo}/activity", ref=f"refs/heads/{branch}", per_page=ACTIVITY_PAGE)
    if not isinstance(activity, list):
        raise RequestRejectedError(f"/repos/{repo}/activity: expected a list, got {type(activity).__name__}")
    checked: set[str] = {parent}
    sides = ("before", "after") if branch_deleted else ("before",)
    for sha in [event.get(side) for event in activity if isinstance(event, dict) for side in sides]:
        if not isinstance(sha, str) or sha in checked or not sha.strip("0"):
            continue  # nothing to read: no commit, ours already ruled out, or a creation's or deletion's zero sha
        checked.add(sha)
        try:
            if commit_is_ours(gh, repo, sha, parent, op_key, author):
                return sha
        except RequestRejectedError as exc:
            if not _GONE.search(str(exc)):
                raise
    return None


_MISSING = re.compile(r"^[^:]*: HTTP 404\b")
_GONE = re.compile(r": HTTP (404|422)\b")  # the client's RequestRejectedError text: "<method> <path>: HTTP <status>"

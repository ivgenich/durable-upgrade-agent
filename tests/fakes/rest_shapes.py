"""REST JSON shapes, modelled on tests/fixtures/github_responses/commit_rest.json (only the fields we use)."""

from typing import Any

from tests.fakes.github_state import Commit, IssueComment, PullRequest, Repo, Review
from tests.fakes.wire import API, WEB, user


def commit_summary(repo: Repo, c: Commit) -> dict[str, Any]:
    """An entry of GET /repos/{o}/{r}/commits (no files/stats, like the real list endpoint)."""
    return {
        "sha": c.oid,
        "commit": {
            "author": {"name": c.author, "email": f"{c.author}@users.noreply.github.com", "date": c.date},
            "committer": {"name": "GitHub", "email": "noreply@github.com", "date": c.date},
            "message": c.message,
            "verification": {"verified": c.verified, "reason": "valid" if c.verified else "unsigned"},
        },
        "url": f"{API}/repos/{repo.full_name}/commits/{c.oid}",
        "html_url": f"{WEB}/{repo.full_name}/commit/{c.oid}",
        "author": user(c.author),
        "committer": user(c.committer),
        "parents": [
            {
                "sha": p,
                "url": f"{API}/repos/{repo.full_name}/commits/{p}",
                "html_url": f"{WEB}/{repo.full_name}/commit/{p}",
            }
            for p in c.parents
        ],
    }


def commit_detail(repo: Repo, c: Commit) -> dict[str, Any]:
    """GET /repos/{o}/{r}/commits/{sha}: the summary plus per-file changes against the first parent."""
    before = repo.commits[c.parents[0]].files if c.parents else {}
    files: list[dict[str, Any]] = []
    for path in sorted(set(before) | set(c.files)):
        old, new = before.get(path), c.files.get(path)
        if old == new:
            continue
        status = "added" if old is None else "removed" if new is None else "modified"
        adds = 0 if new is None else len(new.splitlines())
        dels = 0 if old is None else len(old.splitlines())
        files.append({"filename": path, "status": status, "additions": adds, "deletions": dels, "changes": adds + dels})
    additions = sum(f["additions"] for f in files)
    deletions = sum(f["deletions"] for f in files)
    stats = {"total": additions + deletions, "additions": additions, "deletions": deletions}
    return {**commit_summary(repo, c), "stats": stats, "files": files}


def ref(repo: Repo, branch: str, sha: str) -> dict[str, Any]:
    return {
        "ref": f"refs/heads/{branch}",
        "url": f"{API}/repos/{repo.full_name}/git/refs/heads/{branch}",
        "object": {"sha": sha, "type": "commit", "url": f"{API}/repos/{repo.full_name}/git/commits/{sha}"},
    }


def pull(repo: Repo, pr: PullRequest) -> dict[str, Any]:
    repo_obj = {"full_name": repo.full_name, "name": repo.name, "owner": user(repo.owner)}
    head = repo.commits.get(pr.head_sha)
    return {
        "id": pr.id or 900_000 + pr.number,
        "number": pr.number,
        "state": pr.state,
        "updated_at": head.date if head else None,
        "created_at": pr.created_at
        or (head.date if head else None),  # the fake's PRs change only when their head moves
        "title": pr.title,
        "html_url": f"{WEB}/{repo.full_name}/pull/{pr.number}",
        "user": user(pr.author),
        "head": {"ref": pr.head_ref, "sha": pr.head_sha, "repo": repo_obj},
        "base": {"ref": pr.base_ref, "sha": repo.branches.get(pr.base_ref), "repo": repo_obj},
        "auto_merge": {"merge_method": "squash", "enabled_by": user("maintainer")} if pr.auto_merge else None,
        "mergeable": not pr.merge_conflict,
        "mergeable_state": "dirty" if pr.merge_conflict else "clean",
    }


def comment(repo: Repo, number: int, c: IssueComment) -> dict[str, Any]:
    return {
        "id": c.id,
        "body": c.body,
        "user": user(c.user),
        "created_at": c.created_at,
        "updated_at": c.updated_at or c.created_at,
        "html_url": f"{WEB}/{repo.full_name}/pull/{number}#issuecomment-{c.id}",
        "issue_url": f"{API}/repos/{repo.full_name}/issues/{number}",
    }


def review(r: Review) -> dict[str, Any]:
    return {
        "id": r.id,
        "user": user(r.user),
        "body": r.body,
        "state": r.state,
        "commit_id": r.commit_id,
        "submitted_at": r.submitted_at,
    }

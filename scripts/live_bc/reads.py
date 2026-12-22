"""Read-only views of GitHub (as the App) and of the check's database. Nothing here writes to GitHub.

Comment bodies are reduced to their first line; tokens and keys are never returned.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from ddra.app.runtime_factory import app_key
from ddra.core.config import Settings
from ddra.github.app_auth import app_jwt
from ddra.github.app_clients import repo_clients
from ddra.github.client import GitHubClient
from ddra.github.observe import list_all
from ddra.github.own_checks import is_own
from ddra.storage.db import connect


def _jwt_get(cfg: Settings, path: str) -> dict[str, Any]:
    """GET `path` with the App's JWT (not an installation token)."""
    assert cfg.github_app_id is not None
    key = app_key(cfg)
    pem = key.read_text() if isinstance(key, Path) else key.get_secret_value()
    headers = {"Authorization": f"Bearer {app_jwt(cfg.github_app_id, pem)}", "Accept": "application/vnd.github+json"}
    resp = httpx.get(f"{cfg.github_api_url}{path}", headers=headers, timeout=30)
    resp.raise_for_status()
    return dict(resp.json())


def app_permissions(cfg: Settings) -> dict[str, str]:
    """The App's registered permissions (GET /app). An installation can still hold older ones until its owner
    accepts the change, so check (b) uses installation_permissions."""
    return dict(_jwt_get(cfg, "/app").get("permissions") or {})


def installation_permissions(cfg: Settings, repo: str) -> dict[str, str]:
    """The permissions of the App's installation on `repo` (GET /repos/R/installation with the App's JWT): what
    its installation tokens actually carry."""
    return dict(_jwt_get(cfg, f"/repos/{repo}/installation").get("permissions") or {})


def clients(cfg: Settings) -> Callable[[str], GitHubClient]:
    assert cfg.github_app_id is not None
    return repo_clients(cfg.github_app_id, app_key(cfg), cfg.github_api_url)


def client(cfg: Settings, repo: str) -> GitHubClient:
    return clients(cfg)(repo)


def _first_line(text: str | None) -> str:
    return (text or "").strip().splitlines()[0][:200] if (text or "").strip() else ""


def pull(gh: GitHubClient, repo: str, pr: int) -> dict[str, Any]:
    p = gh.get(f"/repos/{repo}/pulls/{pr}")
    return {
        "state": p["state"],
        "author": p["user"]["login"],
        "branch": p["head"]["ref"],
        "head_sha": p["head"]["sha"],
        "same_repo": (p["head"].get("repo") or {}).get("full_name") == repo,
        "mergeable_state": p.get("mergeable_state"),
    }


def commits(gh: GitHubClient, repo: str, pr: int) -> list[dict[str, Any]]:
    return [
        {
            "sha": c["sha"],
            "author": (c.get("author") or {}).get("login") or c["commit"]["author"]["name"],
            "headline": _first_line(c["commit"]["message"]),
        }
        for c in list_all(gh, f"/repos/{repo}/pulls/{pr}/commits")
    ]


def comments(gh: GitHubClient, repo: str, pr: int) -> list[dict[str, Any]]:
    return [
        {"id": c["id"], "user": c["user"]["login"], "created_at": c["created_at"], "first_line": _first_line(c["body"])}
        for c in list_all(gh, f"/repos/{repo}/issues/{pr}/comments")
    ]


def proposal_body(gh: GitHubClient, repo: str, pr: int, bot: str) -> str | None:
    """The newest proposal comment by the App, whole (it is our own text: it carries the `/ddra approve` line)."""
    found = [
        c["body"]
        for c in list_all(gh, f"/repos/{repo}/issues/{pr}/comments")
        if c["user"]["login"] == bot and str(c["body"]).startswith("<!-- ddra:proposal ")
    ]
    return found[-1] if found else None


def check_conclusions(gh: GitHubClient, repo: str, sha: str, own_app: int | None) -> list[dict[str, Any]]:
    """The CI checks on the commit: our own App's status check is left out."""
    runs = gh.get(f"/repos/{repo}/commits/{sha}/check-runs", per_page=100).get("check_runs", [])
    return [
        {"name": r["name"], "status": r["status"], "conclusion": r["conclusion"]}
        for r in runs
        if not is_own(r, own_app)
    ]


def database(database_url: str, repo: str, pr: int) -> dict[str, Any]:
    with connect(database_url) as conn:
        runs = conn.execute(
            "SELECT run_id, state, reason_code, terminal FROM repair_runs WHERE repo = %s AND pr_number = %s"
            " ORDER BY created_at",
            (repo, pr),
        ).fetchall()
        run_ids = [str(r[0]) for r in runs]
        ledger = conn.execute(
            "SELECT op_key, kind, status, attempts, result_sha, last_error FROM action_ledger"
            " WHERE run_id = ANY(%s) ORDER BY created_at",
            (run_ids,),
        ).fetchall()
        inbox = conn.execute(
            "SELECT delivery_id, event, action, received_at, processed_at,"
            " payload #>> '{comment,id}', payload #>> '{comment,user,login}', payload #>> '{comment,body}'"
            " FROM webhook_inbox WHERE repo = %s"
            " AND (pr_number = %s OR (payload #>> '{issue,number}') = %s) ORDER BY received_at",
            (repo, pr, str(pr)),
        ).fetchall()
        audit = conn.execute(
            "SELECT run_id, kind, created_at FROM audit_events WHERE run_id = ANY(%s) ORDER BY id", (run_ids,)
        ).fetchall()
    return {
        "runs": [{"run_id": r[0], "state": r[1], "reason": r[2], "terminal": r[3]} for r in runs],
        "ledger": [
            {"op_key": r[0], "kind": r[1], "status": r[2], "attempts": r[3], "result_sha": r[4], "error": r[5]}
            for r in ledger
        ],
        "inbox": [
            {
                "delivery_id": r[0],
                "event": r[1],
                "action": r[2],
                "received_at": str(r[3]),
                "processed_at": str(r[4]) if r[4] else None,
                "comment_id": r[5],
                "comment_user": r[6],
                "comment_first_line": _first_line(str(r[7])) if r[7] else None,
            }
            for r in inbox
        ],
        "audit": [{"run_id": r[0], "kind": r[1], "at": str(r[2])} for r in audit],
    }

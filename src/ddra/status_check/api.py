"""The GitHub calls of the status check: list ours on a commit, create one, update one.

https://docs.github.com/rest/checks/runs. Creating and updating need the App permission `checks: write`; listing
needs `checks: read`. A check is recognised by our App's id, its name and `external_id`, which is the run id.
"""

import re
from dataclasses import dataclass
from typing import Any

from ddra.github.client import GitHubClient
from ddra.github.errors import RequestRejectedError, UnclearResponseError
from ddra.github.observe import list_all
from ddra.github.own_checks import NAME, is_own
from ddra.status_check.view import CONCLUSION, View

_STATUS = re.compile(r": HTTP (\d{3})\b")
_NO_PERMISSION = "not accessible by integration"  # GitHub's words for an App permission that is missing


@dataclass(frozen=True)
class OwnCheck:
    id: int
    completed: bool
    shown: tuple[object, ...]  # what GitHub shows now, comparable with `content(view)`


def _http_status(exc: RequestRejectedError) -> str | None:
    found = _STATUS.search(str(exc))
    return found[1] if found else None


def lacks_permission(exc: RequestRejectedError) -> bool:
    """A 403 for a missing App permission, not one for an archived repo or a rate limit."""
    return _http_status(exc) == "403" and _NO_PERMISSION in str(exc)


def bad_credentials(exc: RequestRejectedError) -> bool:
    """A 401: the App's key or token, not this check. It says nothing about the write, so it is never a refusal."""
    return _http_status(exc) == "401"


def secondary_rate_limit(exc: RequestRejectedError) -> bool:
    """A 403 that says "rate limit" in its text only. GitHub documents that a secondary limit may come with neither
    `retry-after` nor `x-ratelimit-remaining: 0`; the client then sees a plain 403."""
    return _http_status(exc) == "403" and "rate limit" in str(exc).lower()


def about_this_check(exc: RequestRejectedError) -> bool:
    """A definite no to this write, and not trouble with the App or its limits, which pauses more than one check."""
    return not (lacks_permission(exc) or bad_credentials(exc) or secondary_rate_limit(exc))


def content(view: View) -> tuple[object, ...]:
    return (view.status, CONCLUSION if view.completed else None, view.title, view.summary, view.details_url)


def _body(view: View) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": NAME,
        "status": view.status,
        "details_url": view.details_url,
        "output": {"title": view.title, "summary": view.summary},
    }
    return body | {"conclusion": CONCLUSION} if view.completed else body


def find(gh: GitHubClient, repo: str, sha: str, app_id: int, run_id: str) -> list[OwnCheck]:
    """This run's checks on the commit, newest in front. `filter=all`: an older run's check has the same name."""
    path = f"/repos/{repo}/commits/{sha}/check-runs"
    found = []
    for c in list_all(gh, path, key="check_runs", app_id=app_id, filter="all"):
        if not is_own(c, app_id) or c.get("external_id") != run_id:
            continue
        out = c.get("output") or {}
        shown = (c.get("status"), c.get("conclusion"), out.get("title"), out.get("summary"), c.get("details_url"))
        found.append(OwnCheck(int(c["id"]), c.get("status") == "completed", shown))
    return sorted(found, key=lambda c: c.id, reverse=True)


def create(gh: GitHubClient, repo: str, sha: str, run_id: str, view: View) -> int:
    answer = gh.post(f"/repos/{repo}/check-runs", _body(view) | {"head_sha": sha, "external_id": run_id})
    if not isinstance(answer, dict) or not isinstance(answer.get("id"), int):
        raise UnclearResponseError(f"POST /repos/{repo}/check-runs: the answer names no check run")
    return int(answer["id"])


def update(gh: GitHubClient, repo: str, check_id: int, view: View) -> None:
    gh.patch(f"/repos/{repo}/check-runs/{check_id}", _body(view))

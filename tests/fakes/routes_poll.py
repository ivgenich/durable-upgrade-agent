"""The list endpoints poll mode reads: open pull requests and the check suites on a commit.

GitHub groups check runs into one suite per app and commit, and so does the fake. A suite's updated_at moves with
the newest run, so a finished CI gives a new (id, updated_at) pair.
"""

import re
from typing import Any

import httpx

from tests.fakes import rest_shapes as shape
from tests.fakes.ci_state import CheckRun
from tests.fakes.github_state import Repo
from tests.fakes.wire import Ctx, Handler, json_response, next_page, not_found, page_of

_REPO = r"/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)"


def _repo(ctx: Ctx, p: dict[str, str]) -> Repo | None:
    return ctx.state.repo(f"{p['owner']}/{p['repo']}")


def list_pulls(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    wanted = request.url.params.get("state", "open")
    pulls = [pr for _, pr in sorted(repo.pulls.items()) if wanted == "all" or pr.state == wanted]
    return json_response(200, [shape.pull(repo, pr) for pr in page_of(request, pulls)], next_page(request, len(pulls)))


def get_repo(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    """GET /repos/{o}/{r}: the name as GitHub spells it, whatever case the request used."""
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    return json_response(200, {"full_name": repo.full_name, "name": repo.name, "owner": {"login": repo.owner}})


def list_check_suites(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    sha = p["sha"]
    by_app: dict[int, list[CheckRun]] = {}
    for run in repo.check_runs.get(sha, []):
        by_app.setdefault(run.app_id, []).append(run)
    suites = [_suite(repo, sha, app_id, runs) for app_id, runs in by_app.items()]
    return json_response(200, {"total_count": len(suites), "check_suites": suites})


def _suite(repo: Repo, sha: str, app_id: int, runs: list[CheckRun]) -> dict[str, Any]:
    done = all(r.status == "completed" for r in runs)
    conclusions = {r.conclusion for r in runs}
    conclusion = None if not done else "failure" if conclusions - {"success", "neutral", "skipped"} else "success"
    numbers = [n for n, pr in sorted(repo.pulls.items()) if pr.head_sha == sha]
    return {
        "id": 10_000 + min(r.id for r in runs),
        "head_sha": sha,
        "status": "completed" if done else "in_progress",
        "conclusion": conclusion,
        # The fake has no clock per run; the newest run's id stands in for the time it last changed.
        "updated_at": f"2026-12-13T12:00:00Z#{max(r.id for r in runs)}:{'/'.join(sorted(map(str, conclusions)))}",
        "pull_requests": [{"number": n} for n in numbers],
        "app": {"id": app_id},
    }


ROUTES: list[tuple[str, str, re.Pattern[str], Handler]] = [
    ("GET", "rest.get_repo", re.compile(_REPO), get_repo),
    ("GET", "rest.list_pulls", re.compile(rf"{_REPO}/pulls"), list_pulls),
    ("GET", "rest.list_check_suites", re.compile(rf"{_REPO}/commits/(?P<sha>[^/]+)/check-suites"), list_check_suites),
]

"""The list endpoints poll mode reads: open pull requests and the check suites on a commit.

GitHub groups check runs into one suite per app and commit; the fake has one app (its CI), so a commit's check runs
make one suite. Its updated_at moves with the newest run, so a finished CI gives a new (id, updated_at) pair.
"""

import re

import httpx

from tests.fakes import rest_shapes as shape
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
    runs = repo.check_runs.get(sha, [])
    if not runs:
        return json_response(200, {"total_count": 0, "check_suites": []})
    done = all(r.status == "completed" for r in runs)
    conclusions = {r.conclusion for r in runs}
    conclusion = None if not done else "failure" if conclusions - {"success", "neutral", "skipped"} else "success"
    numbers = [n for n, pr in sorted(repo.pulls.items()) if pr.head_sha == sha]
    suite = {
        "id": 10_000 + min(r.id for r in runs),
        "head_sha": sha,
        "status": "completed" if done else "in_progress",
        "conclusion": conclusion,
        # The fake has no clock per run; the newest run's id stands in for the time it last changed.
        "updated_at": f"2026-12-13T12:00:00Z#{max(r.id for r in runs)}:{'/'.join(sorted(map(str, conclusions)))}",
        "pull_requests": [{"number": n} for n in numbers],
    }
    return json_response(200, {"total_count": 1, "check_suites": [suite]})


ROUTES: list[tuple[str, str, re.Pattern[str], Handler]] = [
    ("GET", "rest.get_repo", re.compile(_REPO), get_repo),
    ("GET", "rest.list_pulls", re.compile(rf"{_REPO}/pulls"), list_pulls),
    ("GET", "rest.list_check_suites", re.compile(rf"{_REPO}/commits/(?P<sha>[^/]+)/check-suites"), list_check_suites),
]

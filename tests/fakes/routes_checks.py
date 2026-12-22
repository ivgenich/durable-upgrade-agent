"""Check runs: list on a commit, create, update (docs.github.com/rest/checks/runs).

Modelled: only an App with `checks: write` may write, and only its own checks; an unknown commit is a 422; `completed`
needs a conclusion. A check is written by our App (OWN_APP); CI's checks are added by the test (actors.py).
"""

import re
from typing import Any

import httpx

from tests.fakes.ci_state import OWN_APP, CheckRun
from tests.fakes.github_state import Repo
from tests.fakes.wire import Ctx, Handler, error, json_response, not_found, page_of, read_json

_REPO = r"/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)"
CONCLUSIONS = {"action_required", "cancelled", "failure", "neutral", "success", "skipped", "timed_out"}


def _repo(ctx: Ctx, p: dict[str, str]) -> Repo | None:
    return ctx.state.repo(f"{p['owner']}/{p['repo']}")


def _shape(run: CheckRun, sha: str) -> dict[str, Any]:
    return {
        "id": run.id,
        "name": run.name,
        "head_sha": sha,
        "status": run.status,
        "conclusion": run.conclusion,
        "external_id": run.external_id,
        "details_url": run.details_url,
        "output": run.output,
        "app": {"id": run.app_id},
    }


def list_check_runs(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    runs = list(repo.check_runs.get(p["sha"], []))
    if app := request.url.params.get("app_id"):
        runs = [r for r in runs if r.app_id == int(app)]
    if request.url.params.get("filter", "latest") == "latest":  # the newest run per name and App
        latest: dict[tuple[str, int], CheckRun] = {}
        for run in runs:
            key = (run.name, run.app_id)
            if key not in latest or run.id > latest[key].id:
                latest[key] = run
        runs = list(latest.values())
    items = [_shape(r, p["sha"]) for r in page_of(request, runs)]
    return json_response(200, {"total_count": len(runs), "check_runs": items})


def _refusal(ctx: Ctx, body: Any) -> httpx.Response | None:
    if ctx.state.checks_permission != "write":
        return error(403, "Resource not accessible by integration")
    if not isinstance(body, dict):
        return error(422, "Invalid request.")
    if body.get("status") == "completed" and body.get("conclusion") not in CONCLUSIONS:
        return error(422, "Invalid request. completed needs a conclusion")
    return None


def _apply(run: CheckRun, body: dict[str, Any]) -> None:
    run.status = body.get("status", run.status)
    run.conclusion = body.get("conclusion") if run.status == "completed" else None
    run.details_url = body.get("details_url", run.details_url)
    run.output = body.get("output", run.output)


def create_check_run(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    body = read_json(request)
    if (refused := _refusal(ctx, body)) is not None:
        return refused
    sha = str(body.get("head_sha"))
    if sha not in repo.commits:
        return error(422, f"No commit found for SHA: {sha}")
    run = CheckRun(ctx.state.tick(), str(body["name"]), "queued", None, OWN_APP, str(body.get("external_id", "")))
    _apply(run, body)
    repo.check_runs.setdefault(sha, []).append(run)
    ctx.journal.record_write("check_create", repo.full_name, run.external_id, str(run.id))
    return json_response(201, _shape(run, sha))


def update_check_run(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    body = read_json(request)
    if (refused := _refusal(ctx, body)) is not None:
        return refused
    for sha, runs in repo.check_runs.items():
        for run in runs:
            if run.id == int(p["id"]) and run.app_id == OWN_APP:
                _apply(run, body)
                ctx.journal.record_write("check_update", repo.full_name, run.external_id, str(run.id))
                return json_response(200, _shape(run, sha))
    return not_found()


ROUTES: list[tuple[str, str, re.Pattern[str], Handler]] = [
    ("GET", "rest.list_check_runs", re.compile(rf"{_REPO}/commits/(?P<sha>[^/]+)/check-runs"), list_check_runs),
    ("POST", "rest.create_check_run", re.compile(rf"{_REPO}/check-runs"), create_check_run),
    ("PATCH", "rest.update_check_run", re.compile(rf"{_REPO}/check-runs/(?P<id>\d+)"), update_check_run),
]

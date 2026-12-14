"""Read-only REST endpoints for approval and observation: permissions, CI results, repository contents.

Shapes follow docs.github.com/rest (only the fields the service reads); see the report for guessed details.
"""

import base64
import hashlib
import re

import httpx

from tests.fakes.ci_state import ROLE_TO_PERMISSION, CheckRun
from tests.fakes.github_state import Repo
from tests.fakes.wire import Ctx, Handler, error, json_response, not_found, page_of, user

_REPO = r"/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)"


def _repo(ctx: Ctx, p: dict[str, str]) -> Repo | None:
    return ctx.state.repo(f"{p['owner']}/{p['repo']}")


def get_permission(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    role = repo.roles.get(p["user"], "none")
    body = {"permission": ROLE_TO_PERMISSION[role], "role_name": role, "user": user(p["user"])}
    return json_response(200, body)


def list_check_runs(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    latest: dict[str, CheckRun] = {}  # GitHub's default filter=latest: the newest run per name
    for run in repo.check_runs.get(p["sha"], []):
        if run.name not in latest or run.id > latest[run.name].id:
            latest[run.name] = run
    runs = list(latest.values())
    items = [
        {"id": r.id, "name": r.name, "head_sha": p["sha"], "status": r.status, "conclusion": r.conclusion}
        for r in page_of(request, runs)
    ]
    return json_response(200, {"total_count": len(runs), "check_runs": items})


def combined_status(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    statuses = repo.statuses.get(p["sha"], [])
    states = {s.state for s in statuses}
    state = "pending" if not statuses or "pending" in states else "success"
    state = "failure" if states & {"failure", "error"} else state
    items = [{"id": s.id, "context": s.context, "state": s.state} for s in page_of(request, statuses)]
    return json_response(200, {"state": state, "sha": p["sha"], "total_count": len(statuses), "statuses": items})


def _entry(kind: str, path: str, text: str = "") -> dict[str, object]:
    sha = hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()
    return {"type": kind, "name": path.rsplit("/", 1)[-1], "path": path, "sha": sha, "size": len(text.encode())}


def get_contents(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    ref = request.url.params.get("ref", "main")
    commit = repo.resolve(ref)
    if commit is None:
        return error(404, f"No commit found for the ref {ref}")
    path = p["path"].strip("/")
    if path in commit.files:
        text = commit.files[path]
        content = base64.encodebytes(text.encode()).decode()  # GitHub wraps base64 at 60 columns
        return json_response(200, {**_entry("file", path, text), "encoding": "base64", "content": content})
    prefix = f"{path}/" if path else ""
    children: dict[str, dict[str, object]] = {}
    for name in sorted(f for f in commit.files if f.startswith(prefix)):
        head, sep, _ = name[len(prefix) :].partition("/")
        child = f"{prefix}{head}"
        children.setdefault(child, _entry("dir", child) if sep else _entry("file", child, commit.files[name]))
    if not children:
        return not_found()
    return json_response(200, list(children.values()))


ROUTES: list[tuple[str, str, re.Pattern[str], Handler]] = [
    ("GET", "rest.get_permission", re.compile(rf"{_REPO}/collaborators/(?P<user>[^/]+)/permission"), get_permission),
    ("GET", "rest.list_check_runs", re.compile(rf"{_REPO}/commits/(?P<sha>[^/]+)/check-runs"), list_check_runs),
    ("GET", "rest.combined_status", re.compile(rf"{_REPO}/commits/(?P<sha>[^/]+)/status"), combined_status),
    ("GET", "rest.get_contents", re.compile(rf"{_REPO}/contents/?(?P<path>.*)"), get_contents),
]

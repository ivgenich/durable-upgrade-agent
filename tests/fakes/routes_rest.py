"""The REST endpoints the service uses. Route names (for fault rules) are "rest.<name>"."""

import re
from typing import Any

import httpx

from tests.fakes import rest_shapes as shape
from tests.fakes import routes_archive, routes_checks, routes_observe, routes_poll
from tests.fakes.github_state import IssueComment, Repo
from tests.fakes.journal import parse_op_key
from tests.fakes.wire import Ctx, Handler, error, json_response, next_page, not_found, page_of, read_json

COMMENT_MAX_CHARS = 65_536  # GitHub refuses a longer comment body with 422
_REPO = r"/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)"


def _repo(ctx: Ctx, p: dict[str, str]) -> Repo | None:
    return ctx.state.repo(f"{p['owner']}/{p['repo']}")


def get_ref(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None or p["branch"] not in repo.branches:
        return not_found()
    return json_response(200, shape.ref(repo, p["branch"], repo.branches[p["branch"]]))


def list_commits(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    start = request.url.params.get("sha", "main")
    if repo.resolve(start) is None:
        return error(404, f"No commit found for SHA: {start}")
    history = page_of(request, repo.history(start))
    return json_response(200, [shape.commit_summary(repo, c) for c in history])


def get_commit(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    commit = repo.resolve(p["sha"])
    if commit is None:
        return error(422, f"No commit found for SHA: {p['sha']}")
    return json_response(200, shape.commit_detail(repo, commit))


def compare(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    """`git log base..head`, oldest first (first-parent walk: enough for linear PR branches)."""
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    base, head = repo.resolve(p["base"]), repo.resolve(p["head"])
    if base is None or head is None:
        return not_found()
    span: list[Any] = []
    for c in repo.history(p["head"]):
        if c.oid == base.oid:
            break
        span.append(c)
    commits = [shape.commit_summary(repo, c) for c in page_of(request, list(reversed(span)))]
    return json_response(200, {"status": "ahead" if span else "identical", "ahead_by": len(span), "commits": commits})


def list_activity(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    """GitHub's repository activity log (pushes, force-pushes, branch creation), newest first, filtered by `ref`
    (refs/heads/x or x) and `activity_type`."""
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    ref, kind = request.url.params.get("ref"), request.url.params.get("activity_type")
    full = None if ref is None else ref if ref.startswith("refs/") else f"refs/heads/{ref}"
    events = [
        e for e in reversed(repo.activity) if (full is None or e["ref"] == full) and kind in (None, e["activity_type"])
    ]
    return json_response(200, page_of(request, events))


def get_pull(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    pr = repo.pulls.get(int(p["number"])) if repo else None
    if repo is None or pr is None:
        return not_found()
    body = shape.pull(repo, pr)
    if pr.mergeable_stale:  # the first read after the head moved: GitHub is still computing
        body.update(mergeable=None, mergeable_state="unknown")
        pr.mergeable_stale = False
    return json_response(200, body)


def list_comments(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    number = int(p["number"])
    if repo is None or number not in repo.pulls:
        return not_found()
    since = request.url.params.get("since", "")
    found = [c for c in repo.comments.get(number, []) if c.created_at >= since]
    body = [shape.comment(repo, number, c) for c in page_of(request, found)]
    return json_response(200, body, next_page(request, len(found)))


def create_comment(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    number = int(p["number"])
    if repo is None or number not in repo.pulls:
        return not_found()
    payload: Any = read_json(request)
    if not isinstance(payload, dict) or not isinstance(payload.get("body"), str):
        return error(422, 'Invalid request.\n\n"body" wasn\'t supplied.')
    if len(payload["body"]) > COMMENT_MAX_CHARS:
        return error(422, "Validation Failed: body is too long (maximum is 65536 characters)")
    c = IssueComment(id=ctx.state.tick(), body=payload["body"], user=ctx.author, created_at=ctx.state.now())
    repo.comments.setdefault(number, []).append(c)
    ctx.journal.record_write("comment", repo.full_name, parse_op_key(c.body), str(c.id))
    return json_response(201, shape.comment(repo, number, c))


def _find_comment(repo: Repo, comment_id: int) -> tuple[int, IssueComment] | None:
    for number, comments in repo.comments.items():
        for c in comments:
            if c.id == comment_id:
                return number, c
    return None


def get_comment(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    found = _find_comment(repo, int(p["id"])) if repo else None
    if repo is None or found is None:
        return not_found()
    return json_response(200, shape.comment(repo, *found))


def edit_comment(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    """PATCH: only the comment's author may edit it, like GitHub (an App edits its own comments)."""
    repo = _repo(ctx, p)
    found = _find_comment(repo, int(p["id"])) if repo else None
    if repo is None or found is None:
        return not_found()
    payload: Any = read_json(request)
    if not isinstance(payload, dict) or not isinstance(payload.get("body"), str):
        return error(422, 'Invalid request.\n\n"body" wasn\'t supplied.')
    if len(payload["body"]) > COMMENT_MAX_CHARS:
        return error(422, "Validation Failed: body is too long (maximum is 65536 characters)")
    number, c = found
    if c.user != ctx.author:
        return error(403, "Resource not accessible by integration")
    c.body = payload["body"]
    c.updated_at = ctx.state.now()
    ctx.journal.record_write("comment_edit", repo.full_name, parse_op_key(c.body), str(c.id))
    return json_response(200, shape.comment(repo, number, c))


def list_reviews(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    number = int(p["number"])
    if repo is None or number not in repo.pulls:
        return not_found()
    reviews = repo.reviews.get(number, [])
    return json_response(200, [shape.review(r) for r in page_of(request, reviews)], next_page(request, len(reviews)))


def create_ref(ctx: Ctx, request: httpx.Request, p: dict[str, str]) -> httpx.Response:
    repo = _repo(ctx, p)
    if repo is None:
        return not_found()
    payload: Any = read_json(request)
    ref, sha = (payload.get("ref"), payload.get("sha")) if isinstance(payload, dict) else (None, None)
    if not isinstance(ref, str) or not ref.startswith("refs/heads/") or not isinstance(sha, str):
        return error(422, "Reference name must start with 'refs/' and have at least two slashes.")
    branch = ref.removeprefix("refs/heads/")
    if branch in repo.branches:
        return error(422, "Reference already exists")
    if sha not in repo.commits:
        return error(422, "Object does not exist")
    repo.move_branch(branch, sha)
    ctx.journal.record_write("ref", repo.full_name, None, sha)
    return json_response(201, shape.ref(repo, branch, sha))


ROUTES: list[tuple[str, str, re.Pattern[str], Handler]] = [
    ("GET", "rest.get_ref", re.compile(rf"{_REPO}/git/ref/heads/(?P<branch>.+)"), get_ref),
    ("POST", "rest.create_ref", re.compile(rf"{_REPO}/git/refs"), create_ref),
    ("GET", "rest.list_commits", re.compile(rf"{_REPO}/commits"), list_commits),
    ("GET", "rest.get_commit", re.compile(rf"{_REPO}/commits/(?P<sha>[^/]+)"), get_commit),
    ("GET", "rest.list_activity", re.compile(rf"{_REPO}/activity"), list_activity),
    ("GET", "rest.compare", re.compile(rf"{_REPO}/compare/(?P<base>[^/.]+)\.\.\.(?P<head>[^/]+)"), compare),
    ("GET", "rest.get_pull", re.compile(rf"{_REPO}/pulls/(?P<number>\d+)"), get_pull),
    ("GET", "rest.list_comments", re.compile(rf"{_REPO}/issues/(?P<number>\d+)/comments"), list_comments),
    ("POST", "rest.create_comment", re.compile(rf"{_REPO}/issues/(?P<number>\d+)/comments"), create_comment),
    ("GET", "rest.get_comment", re.compile(rf"{_REPO}/issues/comments/(?P<id>\d+)"), get_comment),
    ("PATCH", "rest.edit_comment", re.compile(rf"{_REPO}/issues/comments/(?P<id>\d+)"), edit_comment),
    ("GET", "rest.list_reviews", re.compile(rf"{_REPO}/pulls/(?P<number>\d+)/reviews"), list_reviews),
    *routes_observe.ROUTES,
    *routes_checks.ROUTES,
    *routes_poll.ROUTES,
    *routes_archive.ROUTES,
]


def match(method: str, path: str) -> tuple[str, Handler, dict[str, str]] | None:
    for route_method, name, pattern, handler in ROUTES:
        found = pattern.fullmatch(path)
        if route_method == method and found:
            return name, handler, found.groupdict()
    return None

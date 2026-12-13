"""POST /graphql: createCommitOnBranch only, with the error shapes recorded in the spike (D.1).

Errors are HTTP 200 with `errors[].type` and `data.createCommitOnBranch = null`, exactly like real GitHub.
"""

import base64
import binascii
from typing import Any

import httpx

from tests.fakes.journal import parse_op_key
from tests.fakes.wire import WEB, Ctx, json_response, read_json

MUTATION = "createCommitOnBranch"
ROUTE_COMMIT = "graphql.createCommitOnBranch"
ROUTE_OTHER = "graphql.other"


def route_name(request: httpx.Request) -> str:
    body = read_json(request)
    query = body.get("query", "") if isinstance(body, dict) else ""
    return ROUTE_COMMIT if isinstance(query, str) and f"{MUTATION}(" in query else ROUTE_OTHER


def _location(query: str) -> dict[str, int]:
    """1-based line/column of the mutation field, as GitHub reports it (line 3, column 3 in the spike)."""
    index = query.find(f"{MUTATION}(")
    before = query[:index]
    return {"line": before.count("\n") + 1, "column": index - (before.rfind("\n") + 1) + 1}


def _fail(query: str, kind: str, message: str) -> httpx.Response:
    err = {"type": kind, "path": [MUTATION], "locations": [_location(query)], "message": message}
    return json_response(200, {"data": {MUTATION: None}, "errors": [err]})


def unsupported(ctx: Ctx, request: httpx.Request, _: dict[str, str]) -> httpx.Response:
    message = "FakeGitHub supports only the createCommitOnBranch mutation (with $input variables)."
    return json_response(200, {"errors": [{"message": message}]})


def _decode(additions: list[dict[str, str]]) -> dict[str, str] | None:
    try:
        return {a["path"]: base64.b64decode(a["contents"], validate=True).decode() for a in additions}
    except KeyError, binascii.Error, UnicodeDecodeError:
        return None


def create_commit_on_branch(ctx: Ctx, request: httpx.Request, _: dict[str, str]) -> httpx.Response:
    body: Any = read_json(request)
    query: str = body["query"]
    inp: Any = (body.get("variables") or {}).get("input")
    if not isinstance(inp, dict) or "expectedHeadOid" not in inp or "branch" not in inp:
        message = "Variable $input of type CreateCommitOnBranchInput! was provided invalid value"
        return json_response(200, {"errors": [{"message": message, "locations": [{"line": 2, "column": 10}]}]})
    repo_name = inp["branch"].get("repositoryNameWithOwner", "")
    branch = inp["branch"].get("branchName", "")
    expected: str = inp["expectedHeadOid"]
    repo = ctx.state.repo(repo_name)
    if repo is None:
        return _fail(query, "NOT_FOUND", f"Could not resolve to a Repository with the name '{repo_name}'.")
    if expected not in repo.commits:
        return _fail(query, "NOT_FOUND", f"No commit exists with specified expectedHeadOid '{expected}'.")
    if branch not in repo.branches:
        return _fail(query, "NOT_FOUND", f'A ref named "refs/heads/{branch}" does not exist.')
    if repo.branches[branch] != expected:
        return _fail(
            query, "STALE_DATA", f'Expected branch to point to "{expected}" but it did not.  Pull and try again.'
        )
    changes = inp.get("fileChanges") or {}
    additions = _decode(changes.get("additions") or [])
    if additions is None:
        return _fail(query, "UNPROCESSABLE", "Invalid file addition: contents must be valid base64.")
    deletions = [d["path"] for d in changes.get("deletions") or []]
    tip_files = repo.commits[expected].files
    missing = [p for p in deletions if p not in tip_files]
    if missing:
        message = f"A path was requested for deletion which does not exist as of commit oid `{expected}`"
        return _fail(query, "UNPROCESSABLE", message)
    msg = inp.get("message") or {}
    message = msg.get("headline", "") + (f"\n\n{msg['body']}" if msg.get("body") else "")
    commit = ctx.state.create_commit(
        repo, branch=branch, message=message, author=ctx.author, additions=additions, deletions=deletions
    )
    ctx.journal.record_write("commit", repo.full_name, parse_op_key(message), commit.oid)
    url = f"{WEB}/{repo.full_name}/commit/{commit.oid}"
    result = {"commit": {"oid": commit.oid, "url": url, "committedDate": commit.date}}
    return json_response(200, {"data": {MUTATION: result}})

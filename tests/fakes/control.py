"""Control routes under /_fake/ for the out-of-process fake: seed, repo, journal, faults, push_external, pull, act."""

from dataclasses import asdict
from typing import Any

from tests.fakes import control_humans
from tests.fakes.faults import FaultKind, FaultRule
from tests.fakes.server import FakeGitHub

PREFIX = "/_fake/"
_RULE_FIELDS = {"times", "at_match", "probability", "status", "retry_after", "reset_in", "error", "hang_seconds"}


def _seed(fake: FakeGitHub, body: dict[str, Any]) -> tuple[int, Any]:
    keys = {"repo", "number", "branch", "base", "base_files", "head_files", "author", "title"}
    pr = fake.seed_pr(**{k: v for k, v in body.items() if k in keys})
    repo = fake.repo(body.get("repo", "acme/widget"))
    return 201, {"repo": repo.full_name, **asdict(pr), "base_sha": repo.branches[pr.base_ref]}


def _repo(fake: FakeGitHub, body: dict[str, Any]) -> tuple[int, Any]:
    """A repo with only its base branch (one root commit), so a poller can list it before any PR exists."""
    r = fake.state.add_repo(str(body["repo"]))
    base = str(body.get("base", "main"))
    if base not in r.branches:
        files = body.get("files") or {"package.json": '{"dependencies": {}}\n'}
        fake.state.create_commit(r, branch=base, message="initial", author="octocat", additions=files)
    return 201, {"repo": r.full_name, "base_sha": r.branches[base]}


def _journal(fake: FakeGitHub) -> tuple[int, Any]:
    return 200, {
        "writes": [asdict(w) for w in fake.journal.writes],
        "requests": [asdict(r) for r in fake.journal.requests],
    }


def _add_fault(fake: FakeGitHub, body: dict[str, Any]) -> tuple[int, Any]:
    try:
        kind = FaultKind(body["kind"])
        route = str(body["route"])
    except (KeyError, ValueError) as exc:
        return 422, {"message": f"need kind in {[k.value for k in FaultKind]} and route: {exc}"}
    rule = fake.faults.add(FaultRule(kind, route, **{k: v for k, v in body.items() if k in _RULE_FIELDS}))
    return 201, asdict(rule)


def _push_external(fake: FakeGitHub, body: dict[str, Any]) -> tuple[int, Any]:
    keys = {"files", "repo", "deletions", "message", "author"}
    commit = fake.push_external(body["branch"], **{k: v for k, v in body.items() if k in keys})
    return 201, {"oid": commit.oid, "parents": commit.parents}


def handle(fake: FakeGitHub, method: str, path: str, body: Any, query: dict[str, str] | None = None) -> tuple[int, Any]:
    """(status, json) for a control request."""
    action = path.removeprefix(PREFIX)
    payload: dict[str, Any] = body if isinstance(body, dict) else {}
    match method, action:
        case "POST", "seed":
            return _seed(fake, payload)
        case "POST", "repo":
            return _repo(fake, payload)
        case "GET", "journal":
            return _journal(fake)
        case "GET", "faults":
            return 200, [asdict(r) for r in fake.faults.rules]
        case "POST", "faults":
            return _add_fault(fake, payload)
        case "DELETE", "faults":
            fake.faults.clear()
            return 204, None
        case "POST", "push_external":
            return _push_external(fake, payload)
        case "GET", "pull":
            return control_humans.pull(fake, query or {})
        case "POST", "act":
            return control_humans.act(fake, payload)
    return 404, {"message": f"unknown control route {method} {path}"}

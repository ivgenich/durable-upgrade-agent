"""Log every GitHub request the service makes: method, path, query, status, and the GraphQL mutation's name.

No header and no body is written (the token is a header; file contents are in the commit mutation's body). Each
line names the phase (DDRA_BC_PHASE, or the `phase` given to `logged`), so the evidence can count writes and
activity-log reads per process.
"""

import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from ddra.github.client import GitHubClient

Clients = Callable[[str], GitHubClient]
PHASE_ENV = "DDRA_BC_PHASE"
_MUTATION = re.compile(r"\bmutation\b[^{]*\{\s*(\w+)")


def _mutation(request: httpx.Request) -> str | None:
    if not request.url.path.endswith("/graphql"):
        return None
    try:
        query = json.loads(request.content or b"{}").get("query", "")
    except ValueError:
        return "unreadable"
    found = _MUTATION.search(query) if isinstance(query, str) else None
    return found.group(1) if found else None


def _hook(path: Path, phase: str | None = None) -> Callable[[httpx.Response], None]:
    def log(response: httpx.Response) -> None:
        req = response.request
        line = {
            "ts": round(time.time(), 3),
            "phase": phase if phase is not None else os.environ.get(PHASE_ENV, ""),
            "method": req.method,
            "path": req.url.path,
            "query": req.url.query.decode(),
            "status": response.status_code,
            "mutation": _mutation(req),
        }
        with path.open("a") as f:  # one short line per request, flushed on close: a SIGKILL loses at most this one
            f.write(json.dumps(line) + "\n")

    return log


def logged(clients: Clients, path: Path, phase: str | None = None) -> Clients:
    """`clients` with the response hook on each repo's client (repo_clients caches one client per repo). `phase`
    names the lines when the caller is not a service phase (the evidence script's own reads)."""
    hooked: set[int] = set()

    def for_repo(repo: str) -> GitHubClient:
        client = clients(repo)
        if id(client) not in hooked:
            hooked.add(id(client))
            client.http.event_hooks = {"request": [], "response": [_hook(path, phase)]}
        return client

    return for_repo

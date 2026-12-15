"""Read-only GitHub access through the `gh` CLI, cached on disk so a rerun spends no rate limit.

Every request is a GET (REST) or a GraphQL query (never a mutation). Responses are cached by request under
<work dir>/mined/http/ and reused forever: the miner is deterministic over the cache.
"""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from ddra.core.paths import work_dir

GH_TIMEOUT_S = 120
RETRIES = 4
# Pauses between network requests, under GitHub's secondary rate limits (search: 30 a minute, and less in bursts).
SEARCH_GAP_S = 20.0
OTHER_GAP_S = 1.5
_REST_PATH = re.compile(r"^(?:repos|search)/[A-Za-z0-9_.\-/]+(?:\?[A-Za-z0-9_.\-=&%+:~]*)?$")
_MUTATION = re.compile(r"^\s*mutation\b", re.IGNORECASE | re.MULTILINE)


class GhError(RuntimeError):
    pass


class NotFoundError(GhError):
    """GitHub answered 404 (or 422 for an unknown commit): cached like a success, so it is not asked again."""


def cache_key(kind: str, request: str, variables: dict[str, Any] | None = None) -> str:
    blob = json.dumps({"kind": kind, "request": request, "vars": variables or {}}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


_HEAD_END = re.compile(r"\r?\n\r?\n")


def split_response(stdout: str) -> tuple[dict[str, str], str]:
    """`gh api --include` output -> (lower-cased headers, body)."""
    if not stdout.startswith("HTTP/"):
        return {}, stdout
    parts = _HEAD_END.split(stdout, maxsplit=1)
    head, body = parts[0], parts[1] if len(parts) > 1 else ""
    headers = {}
    for line in head.splitlines()[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return headers, body


def backoff_s(headers: dict[str, str], attempt: int, rate_limited: bool, now: float) -> float:
    """How long to wait before a retry: GitHub's Retry-After, else its rate-limit reset time when the remaining
    allowance is 0, else 60 s doubling per attempt for a secondary rate limit, else 5 s (a 5xx)."""
    if (after := headers.get("retry-after", "")).isdigit():
        return float(after)
    if headers.get("x-ratelimit-remaining") == "0" and headers.get("x-ratelimit-reset", "").isdigit():
        return max(1.0, float(headers["x-ratelimit-reset"]) - now + 1)
    return 60.0 * 2**attempt if rate_limited else 5.0


def _partial_graphql(stdout: str) -> bool:
    """GraphQL answered with data and per-field errors (e.g. one PR of a batch does not exist): keep the data."""
    try:
        body = json.loads(stdout)
    except json.JSONDecodeError:
        return False
    return isinstance(body, dict) and isinstance(body.get("data"), dict)


class Gh:
    def __init__(self, cache: Path | None = None, *, offline: bool = False) -> None:
        self.cache = cache or work_dir("mined", "http")
        self.offline = offline
        self.calls = 0  # network requests made (cache misses)
        self._last = {"search": 0.0, "other": 0.0}

    def _pace(self, argv: list[str]) -> None:
        kind = "search" if any(a.startswith("search/") for a in argv) else "other"
        gap = SEARCH_GAP_S if kind == "search" else OTHER_GAP_S
        if (wait := self._last[kind] + gap - time.monotonic()) > 0:
            time.sleep(wait)
        self._last[kind] = time.monotonic()

    def _cached(self, key: str) -> Any:
        path = self.cache / key[:2] / f"{key}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def _store(self, key: str, value: Any) -> None:
        path = self.cache / key[:2] / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value), encoding="utf-8")
        tmp.replace(path)

    def _run(self, argv: list[str]) -> str:
        gh = shutil.which("gh")
        if gh is None:
            raise GhError("gh is not on PATH")
        last = ""
        for attempt in range(RETRIES):
            self._pace(argv)
            self.calls += 1
            proc = subprocess.run(  # noqa: S603 - argv list, no shell
                [gh, argv[0], "--include", *argv[1:]], capture_output=True, text=True, timeout=GH_TIMEOUT_S
            )
            headers, body = split_response(proc.stdout)
            if proc.returncode == 0 or _partial_graphql(body):
                return body
            last = (proc.stderr or body).strip()[-500:]
            if "HTTP 404" in last or "HTTP 422" in last:
                raise NotFoundError(last)
            wait = backoff_s(headers, attempt, "rate limit" in last.lower(), time.time())
            what = next((a for a in argv[1:] if "/" in a), argv[1])[:60]
            print(f"gh {what}: {last[:120]!r}; retry in {wait}s", file=sys.stderr, flush=True)
            time.sleep(wait)
        raise GhError(f"gh {' '.join(argv[:3])} failed: {last}")

    def _get(self, key: str, argv: list[str]) -> Any:
        hit = self._cached(key)
        if hit is not None:
            if isinstance(hit, dict) and hit.get("__not_found__"):
                raise NotFoundError(hit["__not_found__"])
            return hit
        if self.offline:
            raise GhError("offline and not cached")
        try:
            value = json.loads(self._run(argv))
        except NotFoundError as exc:
            self._store(key, {"__not_found__": str(exc)})
            raise
        self._store(key, value)
        return value

    def rest(self, path: str) -> Any:
        """GET `path` (e.g. `repos/o/r/compare/a...b`). Only repos/ and search/ paths, only GET."""
        if not _REST_PATH.fullmatch(path):
            raise GhError(f"refused REST path {path!r}")
        return self._get(cache_key("rest", path), ["api", "--method", "GET", path])

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        """Run a GraphQL query (never a mutation). Variables are strings or ints."""
        if _MUTATION.search(query):
            raise GhError("refused: GraphQL mutation")
        argv = ["api", "graphql", "-f", f"query={query}"]
        for name, value in sorted(variables.items()):
            if value is None:
                continue
            argv += ["-F" if isinstance(value, int) else "-f", f"{name}={value}"]
        return self._get(cache_key("graphql", query, variables), argv)

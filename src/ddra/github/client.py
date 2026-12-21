"""Thin GitHub client over an injected httpx.Client (real, or the fake's MockTransport in tests)."""

import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ddra.github.errors import (
    MovedError,
    RateLimitedError,
    RequestRejectedError,
    ResponseTooLargeError,
    UnclearResponseError,
)

DEFAULT_API = "https://api.github.com"
DEFAULT_RATE_LIMIT_WAIT_S = 60.0
MAX_RATE_LIMIT_WAIT_S = 3600.0  # GitHub's primary limit resets within the hour
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
_REPO_PATH = re.compile(r"^/repos/([^/?#]+/[^/?#]+)")
MOVED_MARK = "(renamed or transferred?)"  # in every MovedError; doctor reads it to give the fix


def _seconds(value: str | None) -> float | None:
    try:
        return None if value is None else float(value)
    except ValueError:
        return None


def rate_limit_wait(resp: httpx.Response) -> float | None:
    """Seconds to wait if this answer is a rate limit, else None (a 403 without the signs is a real refusal)."""
    if resp.status_code not in (403, 429):
        return None
    retry_after = _seconds(resp.headers.get("retry-after"))
    if retry_after is not None:
        wait = retry_after
    elif resp.headers.get("x-ratelimit-remaining") == "0":
        reset = _seconds(resp.headers.get("x-ratelimit-reset"))
        wait = DEFAULT_RATE_LIMIT_WAIT_S if reset is None else reset - time.time()
    elif resp.status_code == 429 or "retry-after" in resp.headers:
        wait = DEFAULT_RATE_LIMIT_WAIT_S
    else:
        return None
    return min(max(wait, 1.0), MAX_RATE_LIMIT_WAIT_S)


def moved_message(method: str, path: str, status: int) -> str:
    """What a 3xx means here: the repo in the path was renamed or transferred, and the settings still list the old
    name."""
    repo = _REPO_PATH.match(path)
    what = repo.group(1) if repo else path
    hint = ": update DDRA_REPOS / repos.toml" if repo else ""
    return f"{method} {path}: HTTP {status}: GitHub moved {what} {MOVED_MARK}{hint}"


def _raise_for_status(method: str, path: str, resp: httpx.Response, body: str = "") -> None:
    """Only a 2xx passes. A 3xx is never taken for the answer: its body is GitHub's "Moved Permanently" note, not
    the list or object asked for. The client does not follow it (a write sent on to a new address is not what was
    approved, and a read under the old name would mix two names in the run ids)."""
    wait = rate_limit_wait(resp)
    if wait is not None:
        raise RateLimitedError(wait)
    if resp.status_code in (301, 302, 307, 308):
        raise MovedError(moved_message(method, path, resp.status_code))
    if 300 <= resp.status_code < 400:
        raise RequestRejectedError(f"{method} {path}: HTTP {resp.status_code}, not an answer")
    if resp.status_code >= 500:
        raise UnclearResponseError(f"{method} {path}: HTTP {resp.status_code}")
    if resp.status_code >= 400:
        raise RequestRejectedError(f"{method} {path}: HTTP {resp.status_code} {body[:300]}".rstrip())


def _graphql_rate_limited(result: dict[str, Any]) -> bool:
    return any(isinstance(e, dict) and e.get("type") == "RATE_LIMITED" for e in result.get("errors") or [])


@dataclass
class GitHubClient:
    http: httpx.Client
    api_url: str = DEFAULT_API  # the fake GitHub in tests, GHES in principle

    def _send(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            resp = self.http.request(method, f"{self.api_url}{path}", **kwargs)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise UnclearResponseError(f"{method} {path}: {type(exc).__name__}") from exc
        _raise_for_status(method, path, resp, resp.text)
        try:
            return resp.json()
        except ValueError as exc:  # a 2xx that is not JSON (a proxy's HTML error page): we cannot tell what happened
            raise UnclearResponseError(f"{method} {path}: HTTP {resp.status_code} answer is not JSON") from exc

    def get_with_headers(self, path: str, headers: dict[str, str]) -> Any:
        return self._send("GET", path, headers=headers)

    def post_with_headers(self, path: str, body: dict[str, Any], headers: dict[str, str]) -> Any:
        return self._send("POST", path, json=body, headers=headers)

    def get(self, path: str, **params: Any) -> Any:
        return self._send("GET", path, params=params)

    def post(self, path: str, body: dict[str, Any]) -> Any:
        return self._send("POST", path, json=body)

    def patch(self, path: str, body: dict[str, Any]) -> Any:
        return self._send("PATCH", path, json=body)

    def get_bytes(self, path: str, max_bytes: int = MAX_DOWNLOAD_BYTES) -> bytes:
        """Binary downloads (tarballs), streamed with a byte cap. GitHub redirects these to codeload."""
        try:
            with self.http.stream("GET", f"{self.api_url}{path}", follow_redirects=True) as resp:
                _raise_for_status("GET", path, resp)
                declared = _seconds(resp.headers.get("content-length"))
                if declared is not None and declared > max_bytes:
                    raise ResponseTooLargeError(f"GET {path}: {int(declared)} bytes is over {max_bytes}")
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    buf += chunk
                    if len(buf) > max_bytes:
                        raise ResponseTooLargeError(f"GET {path}: over {max_bytes} bytes")
                return bytes(buf)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise UnclearResponseError(f"GET {path}: {type(exc).__name__}") from exc

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        """GraphQL errors arrive as HTTP 200: the caller must read result['errors'] (a RATE_LIMITED one raises)."""
        result = self._send("POST", "/graphql", json={"query": query, "variables": variables})
        if not isinstance(result, dict):
            raise UnclearResponseError("POST /graphql: the answer is not a JSON object")
        if _graphql_rate_limited(result):
            raise RateLimitedError(DEFAULT_RATE_LIMIT_WAIT_S)
        return result

"""Conditional GETs (ETag / If-None-Match) for the poller, so an unchanged list costs no rate limit.

GitHub answers 304 Not Modified when the ETag still matches, and a 304 to an authenticated request does not count
against the primary rate limit. The cache keeps the last body per URL, so a 304 gives the same body back and the
caller handles it the same way. The cache lives in memory: after a restart the first poll is a full one, which is
the catch-up.
"""

from dataclasses import dataclass, field
from typing import Any

import httpx

from ddra.github.client import GitHubClient, _raise_for_status
from ddra.github.errors import UnclearResponseError


@dataclass
class ConditionalCache:
    _entries: dict[str, tuple[str, Any]] = field(default_factory=dict)  # url key -> (etag, body)
    requests: int = 0
    not_modified: int = 0

    def get(self, gh: GitHubClient, path: str, **params: Any) -> Any:
        """The JSON body at `path`, from GitHub or, on a 304, from the cache. Raises like GitHubClient.get
        (RateLimitedError with the wait for a 403/429 rate limit)."""
        key = f"{gh.api_url}{path}?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        cached = self._entries.get(key)
        headers = {"If-None-Match": cached[0]} if cached else {}
        self.requests += 1
        try:
            resp = gh.http.request("GET", f"{gh.api_url}{path}", params=params, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise UnclearResponseError(f"GET {path}: {type(exc).__name__}") from exc
        if resp.status_code == 304 and cached is not None:
            self.not_modified += 1
            return cached[1]
        _raise_for_status("GET", path, resp, resp.text)
        body = resp.json()
        if etag := resp.headers.get("etag"):
            self._entries[key] = (etag, body)
        return body

"""Conditional GETs (ETag / If-None-Match) for the poller, so an unchanged list costs no rate limit.

GitHub answers 304 Not Modified when the ETag still matches, and a 304 to an authenticated request does not count
against the primary rate limit. The cache keeps the last body per URL, so a 304 gives the same body back and the
caller handles it the same way. The cache lives in memory: after a restart the first poll is a full one, which is
the catch-up.

`get_all` follows GitHub's `Link: <...>; rel="next"` header page by page, each page with its own ETag, up to
MAX_PAGES (100 items each); past that it logs and returns what it has.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from ddra.github import call_record
from ddra.github.client import GitHubClient, _raise_for_status
from ddra.github.errors import UnclearResponseError

log = logging.getLogger(__name__)
MAX_PAGES = 10
_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')


def next_link(header: str | None) -> str | None:
    found = _NEXT.search(header or "")
    return found.group(1) if found else None


@dataclass
class ConditionalCache:
    _entries: dict[str, tuple[str, Any, str | None]] = field(default_factory=dict)  # key -> (etag, body, next url)
    requests: int = 0
    not_modified: int = 0

    def get(self, gh: GitHubClient, path: str, **params: Any) -> Any:
        """The JSON body at `path`, from GitHub or, on a 304, from the cache. Raises like GitHubClient.get
        (RateLimitedError with the wait for a 403/429 rate limit)."""
        return self._page(gh, f"{gh.api_url}{path}", params)[0]

    def get_all(self, gh: GitHubClient, path: str, *, key: str | None = None, **params: Any) -> list[Any]:
        """Every item of a list endpoint, page by page. `key`: the list sits under this key of each page's body
        (check-suites answers {"total_count": n, "check_suites": [...]})."""
        items: list[Any] = []
        url: str | None = f"{gh.api_url}{path}"
        query: dict[str, Any] = params
        for _ in range(MAX_PAGES):
            if url is None:
                return items
            body, url = self._page(gh, url, query)
            query = {}  # the next link carries its own query
            items += (body.get(key) or []) if key else body
        if url is not None:
            log.warning("GET %s: more than %d pages; read the first %d items", path, MAX_PAGES, len(items))
        return items

    def _page(self, gh: GitHubClient, url: str, params: dict[str, Any]) -> tuple[Any, str | None]:
        key = f"{url}?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        cached = self._entries.get(key)
        headers = {"If-None-Match": cached[0]} if cached else {}
        self.requests += 1
        path = url.removeprefix(gh.api_url)
        try:
            resp = gh.http.request("GET", url, params=params or None, headers=headers)  # None keeps a next link's query
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            call_record.no_answer()
            raise UnclearResponseError(f"GET {path}: {type(exc).__name__}") from exc
        if resp.status_code == 304 and cached is not None:
            self.not_modified += 1
            call_record.answered(path)
            return cached[1], cached[2]
        _raise_for_status("GET", path, resp, resp.text)
        body = resp.json()
        call_record.answered(path)
        following = next_link(resp.headers.get("link"))
        if etag := resp.headers.get("etag"):
            self._entries[key] = (etag, body, following)
        return body, following

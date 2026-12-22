"""Each answer from GitHub, counted for /metrics (core/outside_calls.py).

Contact is a good answer to a request made with an installation token. The App's own requests (looking up the
installation, asking for a token) do not count: GitHub answers the lookup also for a suspended App, which can do
nothing. Their failures do count.
"""

import re

import httpx

from ddra.core.outside_calls import GITHUB

_AS_APP = re.compile(r"^(/app(/.*)?|/repos/[^/]+/[^/]+/installation)$")


def answered(path: str) -> None:
    if not _AS_APP.match(path):
        GITHUB.contact()


def no_answer() -> None:
    GITHUB.failed("network")


def unreadable() -> None:
    GITHUB.failed("other")


def rate_limited() -> None:
    GITHUB.failed("rate_limit")


def refused(resp: httpx.Response, body: str, *, rate_limit: bool) -> None:
    GITHUB.failed(kind(resp.status_code, body, rate_limit=rate_limit))


def kind(status: int, body: str, *, rate_limit: bool) -> str:
    if rate_limit or (status == 403 and "rate limit" in body.lower()):
        return "rate_limit"
    if status in (401, 403):  # a 403 is mostly a permission the App lacks, or a suspended App
        return "auth"
    return "server" if status >= 500 else "other"

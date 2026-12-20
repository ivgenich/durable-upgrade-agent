"""The dead-man ping: an alert job that runs on the host it watches dies with that host, and then says nothing.
With DDRA_ALERT_HEARTBEAT_URL set, every `ddra-alert check` pass ends with a GET to that URL. Point it at an
outside service you choose that alerts when the pings stop (a "dead man's switch"); none is built in. The URL is
a secret and is never printed."""

from collections.abc import Callable

import httpx

TIMEOUT_S = 15.0

Get = Callable[[str], int]  # url -> HTTP status, -1 when there was no answer


def http_get(url: str) -> int:
    try:
        return httpx.get(url, timeout=TIMEOUT_S, follow_redirects=True).status_code
    except httpx.HTTPError, httpx.InvalidURL:
        return -1


def ping(url: str, get: Get = http_get) -> bool:
    return 200 <= get(url) < 300

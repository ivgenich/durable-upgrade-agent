"""Read the service's GET /healthz and turn a failure into an alert.

The Host header is always `127.0.0.1`: the service answers /healthz only to a loopback Host (app/ops_routes.py),
and in the compose stack the alert job reaches it by its service name. The alert names the failing checks, never
the body's reasons, so the text stays short and fixed.
"""

from collections.abc import Callable

import httpx

from ddra.alert import github_contact
from ddra.mac.alerts import Alert

DEFAULT_URL = "http://127.0.0.1:8000/healthz"
TIMEOUT_S = 10.0
HOST_HEADER = "127.0.0.1"

Get = Callable[[str], tuple[int, object]]  # url -> (status, parsed JSON body or None); raises httpx.HTTPError


def http_get(url: str) -> tuple[int, object]:
    response = httpx.get(url, headers={"Host": HOST_HEADER}, timeout=TIMEOUT_S, follow_redirects=False)
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def alerts(url: str, github_after_h: float, get: Get = http_get) -> list[Alert]:
    """What one answer of /healthz says: a failed check, and a GitHub that was not reached for a long time."""
    seen: list[object] = []

    def once(url: str) -> tuple[int, object]:
        status, body = get(url)
        seen.append(body)
        return status, body

    found = [check(url, once), *(github_contact.check(body, github_after_h) for body in seen)]
    return [a for a in found if a is not None]


def check(url: str = DEFAULT_URL, get: Get = http_get) -> Alert | None:
    """None when /healthz answers 200; otherwise one alert keyed by what failed."""
    try:
        status, body = get(url)
    # A malformed DDRA_HEALTHZ_URL is a failed check too: InvalidURL (a bad port or host), UnsupportedProtocol (no
    # or another scheme, an HTTPError), ValueError (anything else httpx refuses to parse).
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        return Alert("healthz:unreachable", f"ddra: /healthz did not answer ({type(exc).__name__})")
    if status == 200:
        return None
    failing = body.get("failing") if isinstance(body, dict) else None
    names = sorted(str(name)[:40] for name in failing) if isinstance(failing, list) else []
    what = ", ".join(names) if names else f"HTTP {status}"
    return Alert(f"healthz:{what}", f"ddra: /healthz answered {status}, failing: {what}")

"""Which Host headers may read /healthz and /metrics: the guard against DNS rebinding.

A web page can point its own name at 127.0.0.1 and have the browser on this machine send requests here. The browser
still sends the page's name as Host, so a request whose Host is not a name of ours is refused with 403.

- /healthz: this machine's loopback names only. A scraper does not need it: /metrics has its own numbers, and the
  alert job sends `Host: 127.0.0.1` itself (alert/healthz.py).
- /metrics: the loopback names, and the exact names in DDRA_METRICS_HOSTS (core/host_names.py).

Any port is accepted, since the published port may differ from ours. Only the Host header counts: X-Forwarded-Host
and Forwarded are never read, because any client can write them. A request with no Host or more than one is refused.
"""

from collections.abc import Collection

from fastapi import HTTPException, Request

from ddra.core import host_names

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})


def local_host_only(request: Request) -> None:
    """Refuse a Host header that is not this machine's loopback name."""
    require(request, LOCAL_HOSTS)


def require(request: Request, allowed: Collection[str]) -> None:
    hosts = request.headers.getlist("host")
    if len(hosts) != 1 or host_names.of_header(hosts[0]) not in allowed:
        raise HTTPException(403, "this Host is not allowed")

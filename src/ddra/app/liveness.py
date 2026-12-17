"""`python -m ddra.app.liveness`: the container healthcheck. It reads GET /healthz and passes when the service's
own checks pass (database, instance lock, drain loop, poll loop), whatever `sandbox_runtime` says.

Why not /healthz's status: with a remote sandbox engine, /healthz is 503 while that engine is down. A healthcheck
that failed then would hold `docker compose up --wait` and mark a working service unhealthy, though the service
waits out a Docker outage by itself. The sandbox is watched by `ddra-alert` instead, which alerts on any /healthz
failure (alert/healthz.py). Docker does not restart an unhealthy container either way: the service exits by itself
when it loses its instance lock, and `restart: unless-stopped` starts it again.
"""

import json
import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/healthz"
TIMEOUT_S = 8.0
LIVENESS = ("database", "instance_lock", "drain_loop", "poll_loop")
PASSING = frozenset({"ok", "off"})


def live(body: object) -> bool:
    """True when every liveness check in a /healthz body is ok or off."""
    checks = body.get("checks") if isinstance(body, dict) else None
    return isinstance(checks, dict) and all(checks.get(name) in PASSING for name in LIVENESS)


def read(url: str = URL) -> object:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:  # noqa: S310 - fixed loopback URL
            raw = response.read()
    except urllib.error.HTTPError as exc:  # 503 still carries the JSON body
        raw = exc.read()
    except OSError:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def main() -> int:
    body = read()
    ok = live(body)
    print("live" if ok else f"not live: {json.dumps(body)[:300]}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

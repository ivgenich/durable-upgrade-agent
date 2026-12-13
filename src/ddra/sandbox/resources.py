"""List the sandbox's Docker resources (label ddra=1: containers, volumes, the install's egress networks) with
their creation time and owning run, read-only.

Every Docker call goes through a `DockerFn`, so the listing can be tested without a Docker daemon.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from ddra.sandbox.docker_runner import LABEL, RUN_LABEL_KEY, Completed, docker

DockerFn = Callable[[list[str]], Completed]
Kind = Literal["container", "network", "volume"]
_TIME_RE = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)")


@dataclass(frozen=True)
class Resource:
    kind: Kind
    ref: str  # what `docker rm` / `volume rm` / `network rm` is given: container id, volume name, network id
    name: str
    created: datetime | None  # None when Docker gave no readable time: treated as brand new
    run_key: str | None  # the ddra.run label; None on resources made before the label existed


def real_docker(args: list[str]) -> Completed:
    return docker(args, limit=10_000_000)


def parse_time(raw: str) -> datetime | None:
    """Docker's RFC 3339 times (nanoseconds, `Z` or an offset) as an aware datetime, or None."""
    m = _TIME_RE.fullmatch(raw.strip())
    if m is None:
        return None
    fraction = (m[2] or "")[:7]  # Python keeps microseconds: the dot plus six digits
    return datetime.fromisoformat(m[1] + fraction + ("+00:00" if m[3] == "Z" else m[3]))


def list_resources(docker_fn: DockerFn = real_docker) -> list[Resource]:
    """Every ddra=1 container, volume and network. One that vanishes between listing and inspecting is skipped."""
    found: list[Resource] = []
    for cid in _names(docker_fn, ["ps", "-aq", "--no-trunc", "--filter", f"label={LABEL}"]):
        info = _inspect(docker_fn, ["container", "inspect", cid])
        if info is not None:
            labels = (info.get("Config") or {}).get("Labels") or {}
            name = str(info.get("Name") or cid).lstrip("/")
            found.append(Resource("container", cid, name, parse_time(str(info.get("Created", ""))), _key(labels)))
    for vol in _names(docker_fn, ["volume", "ls", "-q", "--filter", f"label={LABEL}"]):
        info = _inspect(docker_fn, ["volume", "inspect", vol])
        if info is not None:
            created = parse_time(str(info.get("CreatedAt", "")))
            found.append(Resource("volume", vol, vol, created, _key(info.get("Labels") or {})))
    for nid in _names(docker_fn, ["network", "ls", "-q", "--no-trunc", "--filter", f"label={LABEL}"]):
        info = _inspect(docker_fn, ["network", "inspect", nid])
        if info is not None:
            name = str(info.get("Name") or nid)
            found.append(
                Resource("network", nid, name, parse_time(str(info.get("Created", ""))), _key(info.get("Labels") or {}))
            )
    return found


def _names(docker_fn: DockerFn, args: list[str]) -> list[str]:
    result = docker_fn(args)
    if result.exit_code != 0 or result.timed_out:
        raise RuntimeError(f"docker {' '.join(args)} failed: {result.output[-500:]}")
    return result.output.split()


def _inspect(docker_fn: DockerFn, args: list[str]) -> dict[str, Any] | None:
    result = docker_fn(args)
    if result.exit_code != 0 or result.timed_out:
        return None
    try:
        data = json.loads(result.output)
    except ValueError:
        return None
    return data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None


def _key(labels: dict[str, Any]) -> str | None:
    value = labels.get(RUN_LABEL_KEY)
    return str(value) if value else None

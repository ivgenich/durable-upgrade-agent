"""Startup sweep: remove sandbox containers, volumes and egress networks left by dead runs, never those of a run
still in flight.

A resource's owner is its `ddra.run` label: a run id, a verify key `{run_id}:base|head|patched`, or a benchmark
id `bench-...` (which has no repair_runs row). Resources made before that label existed are matched by name:
`resource_name()` starts with the slug of the run id, so a name that starts with an active run's slug is spared.

Rules: owner active (non-terminal row) -> spare. Owner terminal -> remove. Owner unknown (no row, a benchmark,
an unlabelled resource) -> remove only when older than the grace period. Unreadable creation time -> spare.
Docker is listed before the database is read, so a listed resource of a new run already has its row.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from ddra.publish.ledger import Conn
from ddra.sandbox.docker_runner import slugify
from ddra.sandbox.resources import DockerFn, Resource, list_resources, real_docker

DEFAULT_GRACE = timedelta(hours=12)
Owner = Literal["active", "terminal", "unknown"]


@dataclass(frozen=True)
class SweepResult:
    removed: tuple[str, ...]
    spared: tuple[str, ...]
    failed: tuple[str, ...]


def sweep(
    conn: Conn, *, grace: timedelta = DEFAULT_GRACE, docker_fn: DockerFn = real_docker, now: datetime | None = None
) -> SweepResult:
    """Remove dead runs' ddra=1 containers (first), then volumes and networks. Returns resource names by outcome."""
    found = list_resources(docker_fn)
    now = now or datetime.now(UTC)
    with conn.transaction():
        active = [str(r[0]) for r in conn.execute("SELECT run_id FROM repair_runs WHERE NOT terminal").fetchall()]
        doomed = [r for r in found if _removable(r, _owner(conn, r, active), now, grace)]
    removed: list[str] = []
    failed: list[str] = []
    for r in sorted(doomed, key=lambda r: r.kind != "container"):  # containers before what they mount or join
        args = {"container": ["rm", "-f"], "volume": ["volume", "rm", "-f"], "network": ["network", "rm"]}[r.kind]
        args = [*args, r.ref]
        result = docker_fn(args)
        (removed if result.exit_code == 0 and not result.timed_out else failed).append(r.name)
    spared = tuple(r.name for r in found if r not in doomed)
    return SweepResult(tuple(removed), spared, tuple(failed))


def _removable(r: Resource, owner: Owner, now: datetime, grace: timedelta) -> bool:
    if owner == "active":
        return False
    if owner == "terminal":
        return True
    return r.created is not None and now - r.created > grace


def _owner(conn: Conn, r: Resource, active: list[str]) -> Owner:
    if r.run_key is None:  # made before the ddra.run label: only the name tells
        return "active" if any(r.name.startswith(_name_prefix(run_id)) for run_id in active) else "unknown"
    rows = conn.execute(
        "SELECT terminal FROM repair_runs WHERE run_id = %s OR starts_with(%s, run_id || ':')",
        (r.run_key, r.run_key),
    ).fetchall()
    if not rows:
        return "unknown"
    return "terminal" if all(bool(row[0]) for row in rows) else "active"


def _name_prefix(run_id: str) -> str:
    """What every `resource_name(run_id, purpose)` starts with (its slug is cut at 60 characters)."""
    return "ddra-" + slugify(run_id).lstrip("-")[:60]

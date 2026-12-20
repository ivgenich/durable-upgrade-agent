"""One sample a second while the burst runs: the service's memory and threads, Postgres connections, DBOS workflow
and run counts, the check slots in use (from /metrics), and Docker networks and containers. The harness's own
Postgres connections (application_name HARNESS: this sampler, the driver's wait loop and its collection) are left
out of the connection count, so it counts the service's connections only."""

import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import psycopg

HARNESS = "ddra-load-harness"
SLOTS = re.compile(r"^ddra_sandbox_slots_in_use (\S+)$", re.MULTILINE)


def rss_kb(pid: int) -> tuple[int | None, int]:
    """(RSS of the process, RSS of its child processes summed), in KiB, from `ps`. None: the process is gone."""
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True, check=False).stdout
    own, children = None, 0
    for line in out.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        p, pp, rss = (int(x) for x in parts)
        if p == pid:
            own = rss
        elif pp == pid:
            children += rss
    return own, children


def threads(pid: int) -> int | None:
    """The process's thread count (`ps -M` prints one line per thread after a header). None: it is gone."""
    done = subprocess.run(["ps", "-M", "-p", str(pid)], capture_output=True, text=True, check=False)
    lines = done.stdout.splitlines()
    return len(lines) - 1 if done.returncode == 0 and len(lines) > 1 else None


def docker_counts() -> dict[str, int | None]:
    """Docker networks and running containers labelled ddra=1 (each install makes an internal network and an egress
    proxy outside the check slot, so these show how many installs are in flight). None: Docker did not answer."""
    out: dict[str, int | None] = {}
    for key, argv in (
        ("ddra_networks", ["docker", "network", "ls", "-q", "--filter", "label=ddra=1"]),
        ("ddra_containers", ["docker", "ps", "-q", "--filter", "label=ddra=1"]),
    ):
        done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=20)
        out[key] = len(done.stdout.split()) if done.returncode == 0 else None
    return out


def _grouped(conn: psycopg.Connection[Any], sql: str, *args: object) -> dict[str, int]:
    return {str(k): int(n) for k, n in conn.execute(sql, args).fetchall()}


def db_sample(conn: psycopg.Connection[Any], dbname: str) -> dict[str, Any]:
    conns = _grouped(
        conn,
        "SELECT coalesce(state, 'none'), count(*) FROM pg_stat_activity"
        " WHERE datname = %s AND application_name IS DISTINCT FROM %s GROUP BY 1",
        dbname,
        HARNESS,
    )
    workflows = _grouped(conn, "SELECT status, count(*) FROM dbos.workflow_status GROUP BY 1")
    runs = _grouped(conn, "SELECT state, count(*) FROM repair_runs GROUP BY 1")
    row = conn.execute("SELECT count(*) FROM webhook_inbox WHERE processed_at IS NULL").fetchone()
    conn.commit()
    return {
        "pg_connections": sum(conns.values()),
        "pg_by_state": conns,
        "workflows": workflows,
        "runs": runs,
        "inbox_unprocessed": int(row[0]) if row else 0,
    }


def slots_in_use(service_url: str) -> float | None:
    try:
        text = httpx.get(f"{service_url}/metrics", timeout=5).text
    except httpx.HTTPError:
        return None
    found = SLOTS.search(text)
    return float(found.group(1)) if found else None


@dataclass
class Sampler:
    database_url: str
    dbname: str
    pid: int
    service_url: str
    interval_s: float = 1.0
    docker: bool = True
    samples: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def sample(self, conn: psycopg.Connection[Any]) -> None:
        t = time.time()
        own, children = rss_kb(self.pid)
        row: dict[str, Any] = {"t": t, "rss_kb": own, "children_rss_kb": children, "threads": threads(self.pid)}
        try:
            row |= db_sample(conn, self.dbname)
        except psycopg.Error as exc:
            conn.rollback()
            self.errors.append(f"{t:.0f} {type(exc).__name__}: {exc}")
        row["slots_in_use"] = slots_in_use(self.service_url)
        if self.docker:
            try:
                row |= docker_counts()
            except subprocess.TimeoutExpired:
                self.errors.append(f"{t:.0f} docker counts timed out")
        self.samples.append(row)

    def _loop(self) -> None:
        with psycopg.connect(self.database_url, application_name=HARNESS) as conn:
            while not self._stop.is_set():
                self.sample(conn)
                self._stop.wait(self.interval_s)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="load-sampler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(30)

    def latest(self) -> dict[str, Any]:
        return self.samples[-1] if self.samples else {}

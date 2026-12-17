"""The processes and databases of a live matrix run: the service, the smee forwarder, one database per scenario.

The database name is fresh per scenario (a new instance id, and no older run is resumed); it is dropped after the
scenario's verdict and on any early exit, because a run in it may still wait for CI or a review, and any later
service on it would resume that run. DDRA_DATABASE_URL_BASE is read from the environment and never printed.
"""

import os
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
FORWARDER = ("npx", "--yes", "smee-client@5.0.0")  # Node 20.18+ or 22+ (the package's engines field)
KILLED = 137  # a failpoint SIGKILLs the service; `uv run` reports it as 128 + 9


def db_base() -> str:
    base = os.environ.get("DDRA_DATABASE_URL_BASE", "").rstrip("/")
    if not base:
        raise SystemExit("DDRA_DATABASE_URL_BASE is not set (read -rs DDRA_DATABASE_URL_BASE && export it)")
    return base


def create_db(name: str) -> str:
    with psycopg.connect(db_base() + "/postgres", autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    return f"{db_base()}/{name}"


def drop_db(name: str) -> None:
    with psycopg.connect(db_base() + "/postgres", autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@dataclass
class Service:
    """One ddra service process; `start` again after a stop or a failpoint kill (same database: it resumes)."""

    port: int
    request_log: Path
    model_log: Path
    logs: Path
    proc: subprocess.Popen[bytes] | None = field(default=None)

    def start(self, model: str, env: dict[str, str], phase: str) -> int:
        self.logs.mkdir(parents=True, exist_ok=True)
        argv = [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "scripts.live_e2e.service",
            "--port",
            str(self.port),
            "--request-log",
            str(self.request_log),
            "--model-log",
            str(self.model_log),
            "--model",
            model,
        ]
        with (self.logs / f"service-{phase.replace(':', '-')}.log").open("ab") as out:
            self.proc = subprocess.Popen(argv, env=env, stdout=out, stderr=subprocess.STDOUT, cwd=ROOT)
        return self.proc.pid

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def wait_exit(self, timeout: float) -> int | None:
        if self.proc is None:
            return None
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        self.proc = None
        return KILLED if rc in (KILLED, -9) else rc

    def stop(self) -> None:
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=30)
        self.proc = None


def listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_forwarder(smee_url: str, target: str, env: dict[str, str], log: Path) -> subprocess.Popen[bytes]:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        return subprocess.Popen(
            [*FORWARDER, "--url", smee_url, "--target", target], env=env, stdout=out, stderr=subprocess.STDOUT
        )

"""The burst's own processes and its throwaway database: started here, stopped here, nothing else touched."""

import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).parents[2]


@contextmanager
def fresh_database(admin_url: str) -> Iterator[tuple[str, str]]:
    """(url, name) of a new empty database, dropped after (WITH FORCE: a stuck service connection must not keep it)."""
    name = f"ddra_load_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield admin_url.rsplit("/", 1)[0] + f"/{name}", name
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def start_service(
    port: int, fake_url: str, env: dict[str, str], sandbox: str, stub_check_s: float, log: Path
) -> subprocess.Popen[bytes]:
    argv = [sys.executable, "-m", "scripts.load.service", "--port", str(port), "--fake-url", fake_url]
    argv += ["--sandbox", sandbox, "--stub-check-s", str(stub_check_s)]
    out = log.open("ab")
    proc = subprocess.Popen(argv, cwd=ROOT, env={**os.environ, **env}, stdout=out, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"the service exited at start ({proc.returncode}); see {log}")
        try:
            httpx.get(f"{url}/healthz", timeout=2)  # any answer: uvicorn serves only after start-up finished
            return proc
        except httpx.TransportError:
            time.sleep(0.25)
    stop(proc)
    raise RuntimeError(f"the service did not answer within 180 s; see {log}")


def stop(proc: subprocess.Popen[bytes], grace_s: float = 30.0) -> int | None:
    """SIGTERM, then SIGKILL after the grace. Returns the exit code."""
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(grace_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(10)
    return proc.returncode


def docker_leftovers(owner: str, remove: bool = False) -> dict[str, int]:
    """Containers and volumes labelled ddra=1 whose run label names one of the burst's repos (only the burst's own
    runs carry that owner). `remove`: delete them after counting."""
    found: dict[str, int] = {}
    for kind in ("container", "volume"):
        argv = ["docker", kind, "ls", "--filter", "label=ddra=1", "--format", '{{.Name}} {{.Label "ddra.run"}}']
        if kind == "container":
            argv[3:3] = ["-a"]
            argv[-1] = '{{.Names}} {{.Label "ddra.run"}}'
        out = subprocess.run(argv, capture_output=True, text=True, check=False).stdout
        ours = [line.split()[0] for line in out.splitlines() if f" ddra:v1:{owner}/" in line]
        found[kind + "s"] = len(ours)
        if remove and ours:
            rm = ["docker", kind, "rm", "-f", *ours] if kind == "container" else ["docker", "volume", "rm", *ours]
            subprocess.run(rm, capture_output=True, check=False)
    return found

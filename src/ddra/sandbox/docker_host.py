"""The Docker daemon the sandbox needs, started on demand, and the container runtime for check containers.

On a Mac, Docker Desktop does not have to run all the time. Before a sandbox call, `ensure_docker` runs
`docker info`. If that fails on macOS, it runs `open -a Docker` and waits up to DDRA_DOCKER_START_S (default 120 s)
for `docker info` to pass. If Docker never comes up, it raises DockerUnavailableError, a SandboxInfraError: the
workflow waits that out with durable sleeps (workflows/durable_retry.sandbox) and ends the run `FAILED
docker_unavailable` only if Docker stays down for about half an hour. Elsewhere (Linux, CI) nothing is started: the
error is raised at once. The same holds for a remote engine (DOCKER_HOST is `tcp://` or `ssh://`,
sandbox/docker_endpoint.py): Docker Desktop on this Mac would not bring that engine back.

A successful check is remembered for OK_TTL_S, so a run's many checks do not each pay for `docker info`. If Docker
stops inside that window, the next `docker` command fails (`docker run` exits 125). `sandbox_call` catches that
failure, forgets the remembered success and runs `docker info` again: if the daemon is gone, the failure becomes
DockerUnavailableError, which the workflow waits out like any other Docker outage.

DDRA_SANDBOX_RUNTIME picks the OCI runtime for the containers that run repository code: `runc` (Docker's default,
no flag) or `runsc` (gVisor, `--runtime=runsc`), which Docker must have registered (docs/OPERATIONS.md, gVisor).
"""

import contextlib
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal

from ddra.sandbox import docker_endpoint
from ddra.sandbox.docker_runner import SandboxInfraError

DEFAULT_START_S = 120.0
POLL_S = 2.0
OK_TTL_S = 30.0
INFO_TIMEOUT_S = 20.0

Runtime = Literal["runc", "runsc"]
Command = Callable[[list[str]], int]  # argv -> exit code (never through a shell)


class DockerUnavailableError(SandboxInfraError):
    """`docker info` kept failing: the daemon is not running and did not start in time."""


def run_command(argv: list[str]) -> int:
    try:
        done = subprocess.run(argv, capture_output=True, timeout=INFO_TIMEOUT_S, check=False)  # noqa: S603 - fixed argv
    except OSError, subprocess.TimeoutExpired:
        return -1
    return done.returncode


@dataclass
class _Config:
    start_s: float = DEFAULT_START_S
    runtime: Runtime = "runc"


_config = _Config()
_lock = threading.Lock()
_ok_at: float | None = None


def configure(*, start_s: float = DEFAULT_START_S, runtime: Runtime = "runc") -> None:
    """Set this process's Docker start wait and container runtime (service start)."""
    global _config
    if start_s <= 0:
        raise ValueError("start_s must be positive")
    _config = _Config(start_s, runtime)


def runtime() -> Runtime:
    return _config.runtime


def runtime_flags() -> list[str]:
    """`docker run` flags for the configured runtime: none for runc, `--runtime=runsc` for gVisor. The helper
    containers (sandbox/volumes.py, install_record.py, the site-packages export) use them too, so under gVisor
    nothing that touches files repo install code wrote runs under runc. The egress proxy is the one exception
    (sandbox/egress_proxy.py)."""
    return [] if _config.runtime == "runc" else [f"--runtime={_config.runtime}"]


def ensure_docker(
    *,
    run: Command = run_command,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    platform: str = sys.platform,
    start_s: float | None = None,
    remote: bool | None = None,
) -> None:
    """Return once `docker info` passes; start Docker Desktop on macOS if it does not. Raises DockerUnavailableError."""
    global _ok_at
    with _lock:  # one caller starts Docker; the others wait for its answer
        if _ok_at is not None and clock() - _ok_at < OK_TTL_S:
            return
        if run(["docker", "info"]) == 0:
            _ok_at = clock()
            return
        _ok_at = None
        is_remote = docker_endpoint.remote() if remote is None else remote
        if is_remote:  # Docker Desktop on this machine would not bring a remote engine back
            raise DockerUnavailableError("docker info failed: the remote Docker engine (DOCKER_HOST) did not answer")
        if platform != "darwin":
            raise DockerUnavailableError("docker info failed: the Docker daemon is not running")
        wait_s = _config.start_s if start_s is None else start_s
        if run(["open", "-a", "Docker"]) != 0:
            raise DockerUnavailableError("docker info failed and `open -a Docker` could not start Docker Desktop")
        deadline = clock() + wait_s
        while clock() < deadline:
            sleep(POLL_S)
            if run(["docker", "info"]) == 0:
                _ok_at = clock()
                return
        raise DockerUnavailableError(f"Docker Desktop did not answer `docker info` within {wait_s:.0f}s of starting")


def forget() -> None:
    """Drop the remembered success (tests; and after Docker was seen failing)."""
    global _ok_at
    with _lock:
        _ok_at = None


@contextlib.contextmanager
def sandbox_call(run: Command | None = None) -> Iterator[None]:
    """Around the Docker commands of one sandbox call: a failure (`docker run` exit 125, a volume or proxy command)
    while the daemon is down is raised as DockerUnavailableError; any other failure as it was."""
    try:
        yield
    except DockerUnavailableError:
        raise
    except RuntimeError as exc:  # SandboxInfraError, VolumeError, EgressError
        forget()
        if (run or run_command)(["docker", "info"]) != 0:
            raise DockerUnavailableError(f"Docker stopped during a sandbox call: {str(exc)[:300]}") from exc
        raise

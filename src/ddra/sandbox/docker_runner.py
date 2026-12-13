"""Hardened `docker run`: a pure argv builder plus a runner with host-side timeouts.

Repository code runs only through `run_argv`. The Docker socket is never mounted into a container,
no host environment variable is forwarded, and the host never uses a shell.
"""

import hashlib
import re
import subprocess
import time
from dataclasses import dataclass

SANDBOX_USER = "10001:10001"
LABEL = "ddra=1"
RUN_LABEL_KEY = "ddra.run"  # which run (or sandbox key) a container/volume belongs to; read by sandbox.sweep
VOLUME_MOUNT = "/sandbox"  # one level above the repo: real tests write to ../
REPO_DIR = "/sandbox/repo"
HELPER_IMAGE = "alpine:3.23"
HOST_GRACE_S = 30  # the host waits this long beyond the in-container timeout before killing the container
OUTPUT_LIMIT = 6000
MAX_FILE_BYTES = 512 * 1024 * 1024  # RLIMIT_FSIZE: no single file the sandbox writes may grow past this

# "none" for checks; an install joins its own `ddra-...` internal network (sandbox.egress_proxy). "bridge" is
# Docker's default network with a route out; nothing in the sandbox uses it any more.
Network = str
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
FIXED_ENV = ("HOME=/tmp", "npm_config_cache=/tmp/.npm", "CI=1")


@dataclass(frozen=True)
class Mount:
    volume: str
    target: str
    read_only: bool = False


@dataclass(frozen=True)
class RunSpec:
    name: str
    image: str
    mounts: tuple[Mount, ...]
    script: str
    timeout_s: int
    network: Network = "none"
    workdir: str = REPO_DIR
    run_id: str | None = None
    env: tuple[tuple[str, str], ...] = ()  # extra fixed variables set by our code (never from the host or repo)


@dataclass(frozen=True)
class Completed:
    exit_code: int
    output: str
    duration_s: float
    timed_out: bool


def slugify(text: str) -> str:
    """Lower-case, every run of other characters collapsed to one dash (the readable part of resource names)."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower())


def resource_name(run_id: str, purpose: str) -> str:
    """Deterministic container/volume name: readable prefix plus a short hash, valid for Docker."""
    slug = slugify(f"{run_id}-{purpose}").strip("-")[:60]
    digest = hashlib.sha256(f"{run_id}\0{purpose}".encode()).hexdigest()[:10]
    return f"ddra-{slug}-{digest}"


def labels(run_id: str | None = None) -> list[str]:
    """`--label` flags for a new container or volume: always ddra=1, plus the owning run when known."""
    flags = ["--label", LABEL]
    if run_id is not None:
        flags += ["--label", f"{RUN_LABEL_KEY}={run_id}"]
    return flags


def _check_name(name: str) -> str:
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"invalid docker resource name: {name!r}")
    return name


def _allowed_network(network: str) -> bool:
    return network in ("none", "bridge") or (network.startswith("ddra-") and bool(_NAME_RE.fullmatch(network)))


def run_argv(spec: RunSpec) -> list[str]:
    """The full hardened argv for one sandboxed command. Pure: no Docker needed to test it."""
    if not _allowed_network(spec.network):
        raise ValueError(f"network must be 'none', 'bridge' or a ddra- network, not {spec.network!r}")
    if spec.timeout_s <= 0:
        raise ValueError("timeout_s must be positive")
    argv = ["docker", "run", "--rm", "--name", _check_name(spec.name), *labels(spec.run_id)]
    argv += ["--user", SANDBOX_USER, "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    argv += ["--read-only", "--tmpfs", "/tmp:rw,size=768m,mode=1777"]  # noqa: S108 - tmpfs inside the container
    argv += ["--pids-limit", "512", "--memory", "3g", "--memory-swap", "3g", "--cpus", "2"]
    argv += ["--ulimit", f"fsize={MAX_FILE_BYTES}:{MAX_FILE_BYTES}"]  # bytes; a disk-filling write gets SIGXFSZ
    argv += ["--network", spec.network]
    for var in FIXED_ENV:
        argv += ["-e", var]
    for key, value in spec.env:
        if not _ENV_KEY_RE.fullmatch(key) or "\0" in value or "\n" in value:
            raise ValueError(f"invalid environment variable: {key!r}")
        argv += ["-e", f"{key}={value}"]
    for m in spec.mounts:
        argv += ["-v", f"{_check_name(m.volume)}:{m.target}{':ro' if m.read_only else ''}"]
    argv += ["-w", spec.workdir, spec.image]
    argv += ["timeout", "-s", "KILL", str(spec.timeout_s), "sh", "-c", spec.script]
    return argv


def docker(
    args: list[str], *, timeout_s: float = 120, stdin: bytes | None = None, limit: int = OUTPUT_LIMIT
) -> Completed:
    """Run one docker CLI command (never through a shell) and capture combined output."""
    start = time.monotonic()
    try:
        proc = subprocess.run(  # noqa: S603 - argv list, no shell
            ["docker", *args],  # noqa: S607 - docker from PATH
            input=stdin,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Completed(-1, "", round(time.monotonic() - start, 2), timed_out=True)
    out = (proc.stdout + proc.stderr).decode(errors="replace")
    return Completed(proc.returncode, out[-limit:], round(time.monotonic() - start, 2), timed_out=False)


def remove_containers(*names: str) -> None:
    if names:
        docker(["rm", "-f", *names])


def run(spec: RunSpec) -> Completed:
    """Run a hardened container. Any old container with the same name is removed first."""
    remove_containers(spec.name)
    argv = run_argv(spec)
    result = docker(argv[1:], timeout_s=spec.timeout_s + HOST_GRACE_S)
    if result.timed_out:
        remove_containers(spec.name)
        return result
    # `timeout -s KILL` exits 124 (or 137 if the kill reaches the whole group); only count it near the limit.
    killed = result.exit_code in (124, 137) and result.duration_s >= spec.timeout_s - 0.5
    return Completed(result.exit_code, result.output, result.duration_s, timed_out=killed)

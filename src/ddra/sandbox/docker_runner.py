"""Hardened `docker run`: a pure argv builder plus a runner with host-side timeouts.

Repository code runs only through `run_argv`. The Docker socket is never mounted into a container,
no host environment variable is forwarded, and the host never uses a shell.
"""

import contextlib
import hashlib
import re
from dataclasses import dataclass

from ddra.core import secret_text
from ddra.sandbox.bounded_capture import OnOverflow, capture

SANDBOX_USER = "10001:10001"
LABEL = "ddra=1"
RUN_LABEL_KEY = "ddra.run"  # which run (or sandbox key) a container/volume belongs to; read by sandbox.sweep
VOLUME_MOUNT = "/sandbox"  # one level above the repo: real tests write to ../
REPO_DIR = "/sandbox/repo"
# Pinned by digest, like core.images.
HELPER_IMAGE = "alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2"
HOST_GRACE_S = 30  # the host waits this long beyond the in-container timeout before killing the container
OUTPUT_LIMIT = 6000
# A sandboxed command may write about this much output in all (stdout and stderr); past it the container is
# removed and the check fails. The host keeps only the tail either way (bounded_capture).
MAX_RUN_OUTPUT_BYTES = 16 * 1024 * 1024
OUTPUT_OVERFLOW = 1  # the exit code of a run stopped for its output: a failed check, never 124/125/137
OVERFLOW_REMOVE_S = 15.0  # at most this long to remove a container stopped for its output
MAX_FILE_BYTES = 512 * 1024 * 1024  # RLIMIT_FSIZE: no single file the sandbox writes may grow past this
MEMORY_BYTES = 3 * 1024**3  # for the processes; a tmpfs work area adds its own size on top
RUNTIMES = frozenset({"runc", "runsc"})
DOCKER_ERROR = 125  # `docker run` itself failed (image, daemon, mount): not the command's exit code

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
    # A size-capped tmpfs at VOLUME_MOUNT instead of a disk volume: every byte the command writes there counts
    # against this cap and the container's memory limit, never against the Docker disk.
    work_tmpfs_bytes: int | None = None
    stdin: bytes | None = None  # sent to the command (`docker run -i`)
    output_limit: int = OUTPUT_LIMIT  # characters of combined output kept (the tail)
    runtime: str = "runc"  # OCI runtime: runc (Docker's default, no flag) or runsc (gVisor; DDRA_SANDBOX_RUNTIME)


class SandboxInfraError(RuntimeError):
    """Docker could not run the container (exit 125): an infrastructure failure, never a test result."""

    def __init__(self, message: str) -> None:
        super().__init__(secret_text.mask(message))  # it quotes the container's output, and is kept with the run


@dataclass(frozen=True)
class Completed:
    exit_code: int
    output: str
    duration_s: float
    timed_out: bool
    stdout: str = ""  # the tail of stdout alone (what a check parses for our own lines; stderr is never parsed)
    stderr: str = ""
    overflowed: bool = False  # stopped because it wrote more than the output cap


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
    if spec.runtime not in RUNTIMES:
        raise ValueError(f"runtime must be one of {sorted(RUNTIMES)}, not {spec.runtime!r}")
    argv = ["docker", "run", "--rm", *(["-i"] if spec.stdin is not None else [])]
    argv += [] if spec.runtime == "runc" else [f"--runtime={spec.runtime}"]
    # No daemon-side copy of the output: `docker run` still relays it to us, but nothing is kept on the Docker disk
    # (a Linux host's default json-file driver has no size limit).
    argv += ["--log-driver", "none"]
    # No pull progress: when the image is not on the host yet, `docker run` pulls it and prints the progress on its
    # stderr, after the command's own output, so the progress was the tail a failed install reported (shadow:
    # basalt#38 on 18 Dec 2026). The image stays pinned by digest; only the progress text goes.
    argv += ["--quiet"]
    argv += ["--name", _check_name(spec.name), *labels(spec.run_id)]
    argv += ["--user", SANDBOX_USER, "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    argv += ["--read-only", "--tmpfs", "/tmp:rw,size=768m,mode=1777"]  # noqa: S108 - tmpfs inside the container
    memory = MEMORY_BYTES
    if spec.work_tmpfs_bytes is not None:
        if spec.work_tmpfs_bytes <= 0:
            raise ValueError("work_tmpfs_bytes must be positive")
        memory += spec.work_tmpfs_bytes
        uid, gid = SANDBOX_USER.split(":")
        opts = f"rw,exec,nosuid,nodev,size={spec.work_tmpfs_bytes},uid={uid},gid={gid},mode=0755"
        argv += ["--tmpfs", f"{VOLUME_MOUNT}:{opts}"]
    argv += ["--pids-limit", "512", "--memory", str(memory), "--memory-swap", str(memory), "--cpus", "2"]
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
    args: list[str],
    *,
    timeout_s: float = 120,
    stdin: bytes | None = None,
    limit: int = OUTPUT_LIMIT,
    max_bytes: int | None = None,
    on_overflow: OnOverflow | None = None,
) -> Completed:
    """Run one docker CLI command (never through a shell) and keep the tail of its output: `output` is the last
    `limit` characters of stdout + stderr, `stdout` and `stderr` the last `limit` of each.

    The host holds at most about 8 * limit bytes per stream (UTF-8 is at most 4 bytes a character, and the buffer
    is trimmed when it doubles). With `max_bytes`, a command that writes more in all is killed, `on_overflow` runs,
    and the result is exit OUTPUT_OVERFLOW with a `ddra:` line at the end of stderr."""
    got = capture(
        ["docker", *args],
        timeout_s=timeout_s,
        keep_bytes=4 * limit + 8,
        stdin=stdin,
        max_bytes=max_bytes,
        on_overflow=on_overflow,
    )
    if got.timed_out:
        return Completed(-1, "", got.duration_s, timed_out=True)
    stdout, stderr = got.stdout.decode(errors="replace"), got.stderr.decode(errors="replace")
    rc = got.returncode
    if got.overflowed:
        stderr += f"\nddra: the container wrote more than {max_bytes} bytes of output; it was stopped\n"
        rc = OUTPUT_OVERFLOW
    out = stdout + stderr
    return Completed(
        rc,
        out[-limit:],
        got.duration_s,
        False,
        stdout=stdout[-limit:],
        stderr=stderr[-limit:],
        overflowed=got.overflowed,
    )


def remove_containers(*names: str) -> None:
    if names:
        docker(["rm", "-f", *names])


def remove_quietly(name: str, timeout_s: float) -> None:
    """Best-effort `docker rm -f` within `timeout_s` (at least 1 s, at most OVERFLOW_REMOVE_S); never raises."""
    with contextlib.suppress(Exception):  # the sweep removes what is left
        docker(["rm", "-f", name], timeout_s=max(1.0, min(OVERFLOW_REMOVE_S, timeout_s)))


def run(spec: RunSpec) -> Completed:
    """Run a hardened container. Any old container with the same name is removed first.

    Raises SandboxInfraError when Docker itself fails (exit 125); scripts must not use 125 for their own result
    (checks._script maps a command's 125 to 1). A container that writes more than MAX_RUN_OUTPUT_BYTES of output
    is removed and reported as a failed run (exit OUTPUT_OVERFLOW), not a timeout."""
    remove_containers(spec.name)
    argv = run_argv(spec)
    result = docker(
        argv[1:],
        timeout_s=spec.timeout_s + HOST_GRACE_S,
        stdin=spec.stdin,
        limit=spec.output_limit,
        max_bytes=MAX_RUN_OUTPUT_BYTES,
        on_overflow=lambda budget_s: remove_quietly(spec.name, budget_s),
    )
    if result.timed_out:
        remove_containers(spec.name)
        return result
    if result.exit_code < 0:
        # The docker CLI was killed by a signal from outside: the container may still run, so remove it.
        remove_quietly(spec.name, OVERFLOW_REMOVE_S)
    if result.exit_code == DOCKER_ERROR:
        raise SandboxInfraError(f"docker run failed (rc {DOCKER_ERROR}): {result.output[-800:]}")
    # `timeout -s KILL` exits 124 (or 137 if the kill reaches the whole group); only count it near the limit.
    killed = result.exit_code in (124, 137) and result.duration_s >= spec.timeout_s - 0.5
    return Completed(
        result.exit_code, result.output, result.duration_s, killed, result.stdout, result.stderr, result.overflowed
    )

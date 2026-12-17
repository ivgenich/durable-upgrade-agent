"""DDRA_REQUIRE_SANDBOX_RUNTIME: refuse to start ddra-serve unless repo code will run under that container runtime.

On a Linux host the check containers share the host's kernel, and that host also holds the service, the App key
and the database connection. The Linux setup (docs/LINUX.md) sets DDRA_SANDBOX_RUNTIME=runsc and
DDRA_REQUIRE_SANDBOX_RUNTIME=runsc, so a typo in the runtime setting, or a Docker without gVisor registered, stops
the service at start instead of running repo code under runc. Unset (the default): no check and no Docker call.
"""

import json
import subprocess
from collections.abc import Callable

INFO = ["docker", "info", "--format", "{{json .Runtimes}}"]
TIMEOUT_S = 20.0

Output = Callable[[list[str]], tuple[int, str]]  # argv -> (exit code, stdout); never through a shell


class SandboxRuntimeError(RuntimeError):
    """The required runtime is not the configured one, or Docker does not have it."""


class SandboxEngineUnreachableError(SandboxRuntimeError):
    """`docker info` did not answer: the engine is down or unreachable, not misconfigured. ddra-serve starts anyway
    (app/main.py): runs wait for the engine, and /healthz shows `sandbox_runtime` failing until it answers."""


def run_output(argv: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, timeout=TIMEOUT_S, check=False)  # noqa: S603 - fixed argv
    except OSError, subprocess.TimeoutExpired:
        return -1, ""
    return done.returncode, done.stdout.decode(errors="replace")


def check(configured: str, required: str | None, run: Output = run_output) -> None:
    """Return when nothing is required, or when the runtime matches and Docker lists it. Raise otherwise."""
    if required is None:
        return
    if configured != required:
        raise SandboxRuntimeError(
            f"DDRA_REQUIRE_SANDBOX_RUNTIME is {required} but DDRA_SANDBOX_RUNTIME is {configured}: "
            f"set DDRA_SANDBOX_RUNTIME={required}"
        )
    code, out = run(INFO)
    if code != 0:
        raise SandboxEngineUnreachableError(
            f"cannot ask Docker for its runtimes (docker info exit {code}); is the Docker daemon running?"
        )
    try:
        runtimes = json.loads(out)
    except ValueError:
        runtimes = None
    if not isinstance(runtimes, dict):
        raise SandboxRuntimeError(f"docker info did not list its runtimes as JSON: {out[:200]!r}")
    if required not in runtimes:
        have = ", ".join(sorted(str(name) for name in runtimes)) or "none"
        raise SandboxRuntimeError(
            f"Docker has no runtime named {required} (it has: {have}). Register it (docs/LINUX.md, gVisor), "
            "then restart Docker and ddra-serve."
        )

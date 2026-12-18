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

# argv -> (exit code, stdout on success, stderr on failure); never through a shell. 127: no docker CLI.
Output = Callable[[list[str]], tuple[int, str]]
NO_CLI = 127
# docker info exited 0 but printed no server section: the engine did not answer. Far below any exit status or
# signal (a process killed by signal N returns -N), so no real exit reads as this.
NO_SERVER = -1000
TLS_WORDS = ("x509", "tls", "certificate")


class SandboxRuntimeError(RuntimeError):
    """The required runtime is not the configured one, or Docker does not have it. `health`: the short text
    /healthz shows for it (app/health_probe.py); empty means "runtime <name> not available"."""

    health = ""

    def __init__(self, message: str, health: str = "") -> None:
        super().__init__(message)
        self.health = health


class SandboxEngineUnreachableError(SandboxRuntimeError):
    """`docker info` did not answer: the engine is down or unreachable, not misconfigured. ddra-serve starts anyway
    (app/main.py): /healthz shows `sandbox_runtime` failing, and the drain loop starts no new run until the engine
    answers (app/drainer.py). Runs already started keep their own retries (about half an hour, then FAILED
    docker_unavailable)."""


class SandboxEngineTLSError(SandboxEngineUnreachableError):
    """The engine answered but the TLS handshake failed: an expired or untrusted certificate. Treated like an
    outage (no crash loop on an expired certificate); /healthz names it."""


def run_output(argv: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, timeout=TIMEOUT_S, check=False)  # noqa: S603 - fixed argv
    except FileNotFoundError:
        return NO_CLI, "docker: command not found"
    except OSError, subprocess.TimeoutExpired:
        return -1, "no answer"
    if done.returncode != 0:
        return done.returncode, done.stderr.decode(errors="replace")
    out = done.stdout.decode(errors="replace")
    if out.strip() in ("", "null"):  # newer CLIs exit 0 with no server section when the engine does not answer
        return NO_SERVER, done.stderr.decode(errors="replace")
    return 0, out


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
        raise failure(code, out)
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


def failure(code: int, err: str) -> SandboxRuntimeError:
    """What a failed `docker info` means. Only the kind is reported, never the CLI's text."""
    low = err.lower()
    if code == NO_CLI:
        return SandboxRuntimeError("the docker CLI is not installed or not on PATH", "docker CLI missing")
    # Any message naming one of the .pem files (missing, unreadable, "ca.pem seems invalid") is about the files
    # on this side; a handshake the engine refuses (an expired certificate) names no file.
    if "unable to resolve docker endpoint" in low or ".pem" in low:
        return SandboxRuntimeError(
            "the docker CLI cannot use its TLS files (missing, not readable by this user, or not valid PEM): check "
            "DOCKER_CERT_PATH and that ca.pem, cert.pem and key.pem are there and readable (group 10100 in the "
            "compose stack, deploy/compose/README.md)",
            "TLS files not readable",
        )
    if "permission denied" in low:
        return SandboxRuntimeError(
            "no access to the Docker socket (permission denied). In the compose local profile, set "
            "DOCKER_SOCKET_GID to the socket's group (deploy/compose/README.md).",
            "no access to the Docker socket",
        )
    how = "no server answer" if code == NO_SERVER else f"docker info exit {code}"
    if any(word in low for word in TLS_WORDS):
        return SandboxEngineTLSError(
            f"the sandbox engine refused the TLS handshake ({how}): check that the client "
            "certificate has not expired and was signed by the engine's CA (docs/RUNBOOK.md)"
        )
    return SandboxEngineUnreachableError(f"cannot ask Docker for its runtimes ({how}); is the Docker daemon running?")

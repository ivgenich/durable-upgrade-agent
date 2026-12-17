"""The Docker context the `docker` CLI uses when DOCKER_HOST is empty: DOCKER_CONTEXT, else `currentContext` in
`$DOCKER_CONFIG/config.json` (default `~/.docker`). Its endpoint is read with `docker context inspect`, the CLI's
own view, so sandbox/docker_endpoint.py can apply the same TLS rules to a context as to DOCKER_HOST.
"""

import json
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_S = 20.0
LOCAL_NAMES = frozenset({"", "default"})


@dataclass(frozen=True)
class ContextEndpoint:
    name: str
    host: str  # as the context stores it: unix://..., tcp://..., ssh://...
    skip_tls_verify: bool
    tls_files: frozenset[str]  # which of ca.pem, cert.pem, key.pem the context holds


class DockerContextError(RuntimeError):
    """The named context cannot be read."""


Inspect = Callable[[str, Mapping[str, str]], str]  # context name, env -> `docker context inspect` JSON


def run_inspect(name: str, env: Mapping[str, str]) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv; the name is one argument
            ["docker", "context", "inspect", "--", name],  # noqa: S607 - the docker CLI on PATH, as the sandbox uses
            env=dict(env),
            capture_output=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DockerContextError(f"cannot run docker context inspect: {type(exc).__name__}") from exc
    if done.returncode != 0:
        raise DockerContextError(f"docker context inspect {name} failed (exit {done.returncode})")
    return done.stdout.decode(errors="replace")


def current_name(env: Mapping[str, str]) -> str:
    """The context the CLI would use: DOCKER_CONTEXT, else the config file's currentContext, else ""."""
    if name := env.get("DOCKER_CONTEXT", "").strip():
        return name
    config_dir = env.get("DOCKER_CONFIG", "").strip()
    home = env.get("HOME", "").strip()
    folder = Path(config_dir) if config_dir else (Path(home) / ".docker" if home else None)
    if folder is None:
        return ""
    try:
        data = json.loads((folder / "config.json").read_text())
    except OSError, ValueError:
        return ""
    value = data.get("currentContext") if isinstance(data, dict) else None
    return value.strip() if isinstance(value, str) else ""


def endpoint(name: str, env: Mapping[str, str], inspect: Inspect = run_inspect) -> ContextEndpoint:
    try:
        entry = json.loads(inspect(name, env))[0]
        docker = entry["Endpoints"]["docker"]
        files = (entry.get("TLSMaterial") or {}).get("docker") or []
        return ContextEndpoint(name, str(docker["Host"]), bool(docker.get("SkipTLSVerify")), frozenset(files))
    except (ValueError, LookupError, TypeError) as exc:
        raise DockerContextError(f"docker context {name}: unreadable endpoint") from exc

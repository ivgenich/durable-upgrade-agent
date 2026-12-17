"""Which Docker engine the sandbox talks to: the local socket, or a remote engine named by DOCKER_HOST.

Every sandbox call goes through the `docker` CLI, which reads DOCKER_HOST, DOCKER_TLS_VERIFY and DOCKER_CERT_PATH
from the environment, so a remote engine needs no code path of its own. Files never reach a container through a
host path: the tree goes in as a tar on stdin and node_modules comes out as a tar on stdout (sandbox/volumes.py),
so the same calls work on a remote engine (docs/REMOTE-SANDBOX.md).

With DOCKER_HOST empty, the CLI uses a Docker context instead (DOCKER_CONTEXT, or the config file's
currentContext); its endpoint gets the same rules (sandbox/docker_context.py). A context on a local socket, such
as Docker Desktop's `desktop-linux`, is the local engine.

This module only reads those settings. `remote()` tells docker_host not to start Docker Desktop for a remote
engine. `check()` refuses, at service start, a `tcp://` engine without TLS verification: a plain TCP Docker API
gives root on that host to anyone who can reach the port.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ddra.sandbox import docker_context
from ddra.sandbox.docker_context import Inspect

Kind = Literal["local", "tcp-tls", "ssh"]
REMOTE_SCHEMES = ("tcp://", "ssh://")
LOCAL_SCHEMES = ("unix://", "npipe://")
CERT_FILES = ("ca.pem", "cert.pem", "key.pem")


class DockerEndpointError(RuntimeError):
    """DOCKER_HOST names a remote engine the service must not use as set."""


@dataclass(frozen=True)
class Endpoint:
    kind: Kind
    host: str  # host:port or user@host for a remote engine; "" for the local socket

    def describe(self) -> str:
        """For the start-up log: the engine's kind and address, never a path to a key."""
        return "local Docker socket" if self.kind == "local" else f"remote Docker engine ({self.kind}, {self.host})"


def remote(env: Mapping[str, str] | None = None, inspect: Inspect = docker_context.run_inspect) -> bool:
    """True when DOCKER_HOST, or with it empty the Docker context, names a `tcp://` or `ssh://` engine."""
    env = os.environ if env is None else env
    value = env.get("DOCKER_HOST", "").strip()
    if value:
        return value.startswith(REMOTE_SCHEMES)
    name = docker_context.current_name(env)
    if name in docker_context.LOCAL_NAMES:
        return False
    try:
        return docker_context.endpoint(name, env, inspect).host.startswith(REMOTE_SCHEMES)
    except docker_context.DockerContextError:
        # A context the CLI cannot read is not a local engine we know how to start: say so (ensure_docker raises
        # DockerUnavailableError for a remote engine) rather than open Docker Desktop. ddra-serve never gets here
        # with such a context: check() refuses it at start.
        return True


DEFAULT_SOCKET = "/var/run/docker.sock"


def socket_problem(env: Mapping[str, str] | None = None) -> str | None:
    """A local socket that exists but this process cannot read and write, named; None otherwise. A missing socket
    is not a problem here (on a Mac, Docker Desktop starts on demand). Only for DOCKER_HOST unset or unix://."""
    env = os.environ if env is None else env
    value = env.get("DOCKER_HOST", "").strip()
    if value and not value.startswith("unix://"):
        return None
    if not value and docker_context.current_name(env) not in docker_context.LOCAL_NAMES:
        return None  # a named context: check() above judged its endpoint
    path = value.removeprefix("unix://") or DEFAULT_SOCKET
    if Path(path).exists() and not os.access(path, os.R_OK | os.W_OK):
        return (
            f"no access to the Docker socket {path}: this user is not in its group. In the compose local profile, "
            "set DOCKER_SOCKET_GID to the socket's group (`getent group docker | cut -d: -f3`)"
        )
    return None


def check(env: Mapping[str, str] | None = None, inspect: Inspect = docker_context.run_inspect) -> Endpoint:
    """The endpoint DOCKER_HOST names, or with it empty the Docker context. Raises DockerEndpointError for `tcp://`
    without mutual TLS (DOCKER_TLS_VERIFY=1 and a DOCKER_CERT_PATH with ca.pem, cert.pem and key.pem; for a
    context: all three files and no skip-tls-verify), for an unreadable context, and for an unknown scheme."""
    env = os.environ if env is None else env
    value = env.get("DOCKER_HOST", "").strip()
    if not value:
        return _from_context(env, inspect)
    if value.startswith(LOCAL_SCHEMES):
        return Endpoint("local", "")
    if value.startswith("ssh://"):
        return Endpoint("ssh", value.removeprefix("ssh://"))
    if not value.startswith("tcp://"):
        raise DockerEndpointError(f"DOCKER_HOST must start with unix://, tcp:// or ssh://, not {value.split(':')[0]}")
    host = value.removeprefix("tcp://")
    if env.get("DOCKER_TLS_VERIFY", "") != "1":
        raise DockerEndpointError(
            f"DOCKER_HOST is tcp://{host} without DOCKER_TLS_VERIFY=1: the Docker API without mutual TLS is root on "
            "that host for anyone who reaches the port (docs/REMOTE-SANDBOX.md)"
        )
    cert_path = env.get("DOCKER_CERT_PATH", "")
    if not cert_path:
        raise DockerEndpointError("DOCKER_TLS_VERIFY=1 needs DOCKER_CERT_PATH (a folder with the client certificates)")
    missing = [name for name in CERT_FILES if not Path(cert_path, name).is_file()]
    if missing:
        raise DockerEndpointError(f"DOCKER_CERT_PATH lacks {', '.join(missing)}")
    return Endpoint("tcp-tls", host)


def _from_context(env: Mapping[str, str], inspect: Inspect) -> Endpoint:
    name = docker_context.current_name(env)
    if name in docker_context.LOCAL_NAMES:
        return Endpoint("local", "")
    try:
        ctx = docker_context.endpoint(name, env, inspect)
    except docker_context.DockerContextError as exc:
        raise DockerEndpointError(str(exc)) from exc
    if ctx.host.startswith(LOCAL_SCHEMES):
        return Endpoint("local", "")
    if ctx.host.startswith("ssh://"):
        return Endpoint("ssh", ctx.host.removeprefix("ssh://"))
    if not ctx.host.startswith("tcp://"):
        raise DockerEndpointError(f"Docker context {name}: unknown endpoint scheme {ctx.host.split(':')[0]}")
    host = ctx.host.removeprefix("tcp://")
    if ctx.skip_tls_verify or not ctx.tls_files >= set(CERT_FILES):
        raise DockerEndpointError(
            f"Docker context {name} is tcp://{host} without mutual TLS (it needs ca.pem, cert.pem and key.pem and "
            "no skip-tls-verify): the Docker API without mutual TLS is root on that host (docs/REMOTE-SANDBOX.md)"
        )
    return Endpoint("tcp-tls", host)

"""Which Docker engine the sandbox talks to: the local socket, or a remote engine named by DOCKER_HOST.

Every sandbox call goes through the `docker` CLI, which reads DOCKER_HOST, DOCKER_TLS_VERIFY and DOCKER_CERT_PATH
from the environment, so a remote engine needs no code path of its own. Files never reach a container through a
host path: the tree goes in as a tar on stdin and node_modules comes out as a tar on stdout (sandbox/volumes.py),
so the same calls work on a remote engine (docs/REMOTE-SANDBOX.md).

This module only reads those variables. `remote()` tells docker_host not to start Docker Desktop for a remote
engine. `check()` refuses, at service start, a `tcp://` engine without TLS verification: a plain TCP Docker API
gives root on that host to anyone who can reach the port.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Kind = Literal["local", "tcp-tls", "ssh"]
REMOTE_SCHEMES = ("tcp://", "ssh://")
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


def remote(env: Mapping[str, str] | None = None) -> bool:
    """True when DOCKER_HOST names a `tcp://` or `ssh://` engine."""
    value = (os.environ if env is None else env).get("DOCKER_HOST", "")
    return value.startswith(REMOTE_SCHEMES)


def check(env: Mapping[str, str] | None = None) -> Endpoint:
    """The endpoint DOCKER_HOST names. Raises DockerEndpointError for `tcp://` without DOCKER_TLS_VERIFY=1 and a
    DOCKER_CERT_PATH that holds ca.pem, cert.pem and key.pem, and for a scheme the CLI would not use remotely."""
    env = os.environ if env is None else env
    value = env.get("DOCKER_HOST", "").strip()
    if not value or value.startswith(("unix://", "npipe://")):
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

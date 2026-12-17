"""The sandbox engine checks ddra-serve runs at start, and the cache /healthz and the drain loop then share.

- The engine endpoint (sandbox/docker_endpoint.py): tcp:// without mutual TLS is refused.
- A local Docker socket that exists but this user cannot use is refused: in the compose local profile that is a
  wrong DOCKER_SOCKET_GID.
- DDRA_REQUIRE_SANDBOX_RUNTIME (sandbox/runtime_check.py): a wrong runtime setting is refused. An engine that does
  not answer, or refuses TLS, is an outage, not a wrong setting: ddra-serve starts anyway, /healthz shows it, and
  the drain loop starts no new run until the engine answers.
"""

import logging
import time

from ddra.app import health
from ddra.app.health_probe import TLS_FAILED, UNREACHABLE, SandboxCache
from ddra.sandbox import docker_endpoint, runtime_check

log = logging.getLogger(__name__)


def check(sandbox_runtime: str, require: str | None, cache: SandboxCache | None = None) -> SandboxCache:
    cache = cache or SandboxCache()
    log.info("sandbox engine: %s", docker_endpoint.check().describe())
    if problem := docker_endpoint.socket_problem():
        raise docker_endpoint.DockerEndpointError(problem)
    if require is None:
        return cache  # no check, no Docker call
    now = time.monotonic()
    try:
        runtime_check.check(sandbox_runtime, require)
        cache.seed(health.OK, now)
    except runtime_check.SandboxEngineUnreachableError as exc:
        tls = isinstance(exc, runtime_check.SandboxEngineTLSError)
        cache.seed(TLS_FAILED if tls else UNREACHABLE, now)
        log.warning("%s. Starting anyway: no new run starts until the engine answers; /healthz shows it.", exc)
    return cache

"""The container runtime for shadow repair and grade, from the environment, checked before any repository code runs.

The benchmark path never configures a runtime, so it uses runc. Shadow runs code from strangers' repositories on a
GitHub-hosted runner, so the nightly workflow installs gVisor and sets DDRA_SANDBOX_RUNTIME=runsc and
DDRA_REQUIRE_SANDBOX_RUNTIME=runsc. With the second set, a missing or mismatched runtime stops the step
(sandbox.runtime_check), as it stops ddra-serve on Linux (docs/LINUX.md).
"""

from collections.abc import Mapping
from typing import cast

from ddra.sandbox import docker_host, runtime_check
from ddra.sandbox.docker_host import Runtime

RUNTIME_ENV = "DDRA_SANDBOX_RUNTIME"
REQUIRE_ENV = "DDRA_REQUIRE_SANDBOX_RUNTIME"


def configure(env: Mapping[str, str], run: runtime_check.Output = runtime_check.run_output) -> Runtime:
    """Check the required runtime (if one is set) and make every sandbox container in this process use it."""
    configured = env.get(RUNTIME_ENV, "").strip() or "runc"
    if configured not in ("runc", "runsc"):
        raise runtime_check.SandboxRuntimeError(f"{RUNTIME_ENV}={configured!r}: use runc or runsc")
    runtime_check.check(configured, env.get(REQUIRE_ENV, "").strip() or None, run)
    docker_host.configure(runtime=cast(Runtime, configured))
    return cast(Runtime, configured)

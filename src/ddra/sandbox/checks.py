"""Install dependencies once per run and run the project's checks offline, each in a fresh volume.

install: deps volume <- canonical base tree without any .npmrc; `npm ci --ignore-scripts` with user and global
npm config pointed at paths that cannot exist, so only npm's defaults (the public registry) apply. The install
container sits on the run's internal network; its only way out is the allowlisting proxy (sandbox.egress_proxy),
which tunnels to registry.npmjs.org:443 and nothing else, and whose log comes back as `CheckResult.egress`.
node_modules exported to a host snapshot the agent can read. run_check: fresh volume <- tree + edits + node_modules;
`--network none`.
"""

from dataclasses import dataclass
from pathlib import Path

from ddra.sandbox import egress_proxy, volumes
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import (
    HOST_GRACE_S,
    OUTPUT_LIMIT,
    VOLUME_MOUNT,
    Completed,
    Mount,
    RunSpec,
    resource_name,
    run,
)
from ddra.sandbox.egress.records import EgressRecord

INSTALL_CMD = "npm ci --ignore-scripts --no-audit --no-fund --userconfig=/ddra-none/user-npmrc"
# A repo's .npmrc could point installs at another registry, add auth headers or set options such as script-shell.
INSTALL_SKIP = frozenset({volumes.NPMRC})
# Paths that cannot exist (read-only root fs): npm skips a missing config file. /dev/null for both is refused by npm 11
# ("double-loading config"), so user and global must be different paths.
INSTALL_ENV = (
    ("npm_config_userconfig", "/ddra-none/user-npmrc"),
    ("npm_config_globalconfig", "/ddra-none/global-npmrc"),
)
INSTALL_TIMEOUT_S = 600
CHECK_TIMEOUT_S = 300


@dataclass(frozen=True)
class CheckResult:
    exit_code: int
    output_tail: str
    duration_s: float
    timed_out: bool
    egress: tuple[EgressRecord, ...] = ()  # install only: every request the proxy saw

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def deps_volume(run_id: str) -> str:
    return resource_name(run_id, "deps")


def _script(command: str, limit: int) -> str:
    """Run the command, keep only the tail of its output in /tmp (the tmpfs), keep its exit code."""
    return f"({command}) > /tmp/ddra-out 2>&1; rc=$?; tail -c {limit} /tmp/ddra-out; exit $rc"


def _result(done: Completed, limit: int) -> CheckResult:
    return CheckResult(done.exit_code, done.output[-limit:], done.duration_s, done.timed_out)


def install(
    tree: CanonicalTree,
    *,
    run_id: str,
    image: str,
    snapshot_dir: Path,
    command: str = INSTALL_CMD,
    timeout_s: int = INSTALL_TIMEOUT_S,
) -> CheckResult:
    """Install from the base tree (the agent cannot edit manifests) and attach the node_modules snapshot."""
    volume = deps_volume(run_id)
    volumes.fill(volume, tree, with_edits=False, run_id=run_id, skip_names=INSTALL_SKIP)
    name = resource_name(run_id, "install")
    lifetime_s = timeout_s + 2 * HOST_GRACE_S
    with egress_proxy.session(run_id, lifetime_s=lifetime_s, attached=(name,)) as egress:
        spec = RunSpec(
            name=name,
            image=image,
            mounts=(Mount(volume, VOLUME_MOUNT),),
            script=_script(command, 2000),
            timeout_s=timeout_s,
            network=egress.network,
            run_id=run_id,
            env=INSTALL_ENV + egress.env,
        )
        done = run(spec)
        log = egress.records()
    result = CheckResult(done.exit_code, done.output[-2000:], done.duration_s, done.timed_out, egress=log)
    if result.passed:
        tree.deps_snapshot = volumes.export_node_modules(volume, snapshot_dir, run_id=run_id)
    return result


def run_check(
    tree: CanonicalTree,
    *,
    run_id: str,
    check_no: int,
    image: str,
    command: str,
    timeout_s: int = CHECK_TIMEOUT_S,
    output_limit: int = OUTPUT_LIMIT,
) -> CheckResult:
    """Run `command` on tree + agent edits with no network. The volume is thrown away afterwards."""
    if tree.deps_snapshot is None:
        raise RuntimeError("run install() before run_check()")
    volume = resource_name(run_id, f"check-{check_no}")
    name = resource_name(run_id, f"check-{check_no}-run")
    try:
        volumes.fill(volume, tree, with_edits=True, run_id=run_id)
        volumes.copy_node_modules(deps_volume(run_id), volume, run_id=run_id)
        spec = RunSpec(
            name=name,
            image=image,
            mounts=(Mount(volume, VOLUME_MOUNT),),
            script=_script(command, output_limit),
            timeout_s=timeout_s,
            network="none",
            run_id=run_id,
        )
        return _result(run(spec), output_limit)
    finally:
        volumes.remove(volume)


def cleanup(run_id: str) -> None:
    """Drop the run's deps volume (check volumes are removed after each check)."""
    volumes.remove(deps_volume(run_id))

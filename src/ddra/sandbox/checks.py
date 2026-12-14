"""Install dependencies once per run and run the project's checks offline, each in a fresh work area.

install: deps volume <- canonical base tree without any .npmrc; `npm ci --ignore-scripts` with user and global
npm config pointed at paths that cannot exist, so only npm's defaults (the public registry) apply. The install
container sits on the run's internal network; its only way out is the allowlisting proxy (sandbox.egress_proxy),
which tunnels to registry.npmjs.org:443 and nothing else, and whose log comes back as `CheckResult.egress`.
node_modules exported to a host snapshot the agent can read. run_check: a fresh size-capped tmpfs work area <- tree
+ edits (a tar on stdin) + node_modules (copied from the deps volume, mounted read-only); `--network none`. Nothing
a check writes reaches the Docker disk: the work area, like /tmp, is memory, capped in size and counted against
the container's memory limit, so a test that writes without end gets ENOSPC instead of filling the disk that
Postgres shares.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ddra.ecosystems.dispatch import PYTHON
from ddra.sandbox import check_limits, egress_proxy, volumes
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import (
    HOST_GRACE_S,
    OUTPUT_LIMIT,
    REPO_DIR,
    VOLUME_MOUNT,
    Completed,
    Mount,
    RunSpec,
    SandboxInfraError,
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
SETUP_FAILED = 120  # the check's work area could not be prepared (too small for repo + node_modules)
_DEPS_MOUNT = "/deps"


@dataclass(frozen=True)
class CheckResult:
    exit_code: int
    output_tail: str
    duration_s: float
    timed_out: bool
    egress: tuple[EgressRecord, ...] = ()  # install only: every request the proxy saw
    outcomes: dict[str, str] | None = None  # Python checks with a reporter: test id -> outcome (verification.outcomes)

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def deps_volume(run_id: str) -> str:
    return resource_name(run_id, "deps")


def _script(command: str, limit: int) -> str:
    """Run the command, keep only the tail of its output in /tmp (the tmpfs), keep its exit code. Exit codes our
    side reads as infrastructure failures (Docker's 125, SETUP_FAILED) are reported as 1 when the command uses them."""
    reserved = f"[ $rc -eq 125 ] || [ $rc -eq {SETUP_FAILED} ] && rc=1"
    return f"({command}) > /tmp/ddra-out 2>&1; rc=$?; {reserved}; tail -c {limit} /tmp/ddra-out; exit $rc"


def _check_script(command: str, limit: int) -> str:
    """Unpack the tree from stdin into the tmpfs work area, copy node_modules in, then run the command."""
    modules = f"{_DEPS_MOUNT}/repo/node_modules"
    setup = (
        f"tar -xf - -C {VOLUME_MOUNT} && mkdir -p {REPO_DIR}"
        f" && if [ -d {modules} ]; then cp -a {modules} {REPO_DIR}/; fi && cd {REPO_DIR}"
    )
    failed = f"echo 'ddra: could not prepare the work area' >&2; exit {SETUP_FAILED}"
    return f"{{ {setup}; }} || {{ {failed}; }}; {_script(command, limit)}"


def _result(done: Completed, limit: int) -> CheckResult:
    return CheckResult(done.exit_code, done.output[-limit:], done.duration_s, done.timed_out)


def install_run(
    tree: CanonicalTree, *, run_id: str, image: str, snapshot_dir: Path, sdists: Sequence[Sequence[object]] = ()
) -> CheckResult:
    """install() for the workflow steps: the allowed source builds are passed only when there are some, so the
    npm call (and a Python one with nothing to build) stays exactly `install(tree, run_id=, image=, snapshot_dir=)`."""
    if sdists:
        return install(tree, run_id=run_id, image=image, snapshot_dir=snapshot_dir, sdists=sdists)
    return install(tree, run_id=run_id, image=image, snapshot_dir=snapshot_dir)


def install(
    tree: CanonicalTree,
    *,
    run_id: str,
    image: str,
    snapshot_dir: Path,
    command: str = INSTALL_CMD,
    timeout_s: int = INSTALL_TIMEOUT_S,
    sdists: Sequence[Sequence[object]] = (),
) -> CheckResult:
    """Install from the base tree (the agent cannot edit manifests) and attach the node_modules snapshot.
    A Python tree (dispatch decided it when the tree was loaded) installs with uv or pip instead; `image` and
    `command` are the npm ones and are not used there."""
    if tree.ecosystem in PYTHON:
        from ddra.ecosystems.python import sandbox as python
        from ddra.ecosystems.python.sdists import Pin

        pins = [Pin.from_list(list(row)) for row in sdists]
        return python.install(tree, run_id=run_id, snapshot_dir=snapshot_dir, timeout_s=timeout_s, pins=pins)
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
    work_bytes: int | None = None,  # None: check_limits.work_bytes() (DDRA_CHECK_WORK_BYTES)
) -> CheckResult:
    """Run `command` on tree + agent edits with no network, in a work area that disappears with the container.
    A Python tree runs in its own pinned Python image (`image` is the npm one and is not used there)."""
    if tree.ecosystem in PYTHON:
        from ddra.ecosystems.python import sandbox as python

        return python.run_check(
            tree, run_id=run_id, check_no=check_no, command=command, timeout_s=timeout_s,
            output_limit=output_limit, work_bytes=work_bytes,
        )  # fmt: skip
    if tree.deps_snapshot is None:
        raise RuntimeError("run install() before run_check()")
    spec = RunSpec(
        name=resource_name(run_id, f"check-{check_no}-run"),
        image=image,
        mounts=(Mount(deps_volume(run_id), _DEPS_MOUNT, read_only=True),),
        script=_check_script(command, output_limit),
        timeout_s=timeout_s,
        network="none",
        workdir=VOLUME_MOUNT,
        run_id=run_id,
        work_tmpfs_bytes=check_limits.work_bytes() if work_bytes is None else work_bytes,
        stdin=volumes.tree_tar(tree, with_edits=True),
    )
    with check_limits.slot():  # process-wide: each check holds its work area in memory
        done = run(spec)
    if done.exit_code == SETUP_FAILED and not done.timed_out:
        raise SandboxInfraError(f"check work area could not be prepared: {done.output[-800:]}")
    return _result(done, output_limit)


def cleanup(run_id: str) -> None:
    """Drop the run's deps volume (checks use no volume of their own)."""
    volumes.remove(deps_volume(run_id))

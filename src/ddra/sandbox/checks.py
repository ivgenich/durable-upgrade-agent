"""Install dependencies once per run and run the project's checks offline, each in a fresh work area.

install: deps volume <- canonical base tree without any .npmrc, .yarnrc, .yarnrc.yml or .yarnclean; then `npm ci
--ignore-scripts`, or for a yarn v1 project `yarn install --frozen-lockfile --ignore-scripts` (sandbox.installers:
which one, and how each is kept to the registry's defaults). The install container sits on the run's internal
network; its only way out is the allowlisting proxy (sandbox.egress_proxy), which tunnels to the npm registry on 443
and nothing else, and whose log comes back as `CheckResult.egress`. After it, sandbox.install_record fails the
install on a node_modules symlink out of the volume, or on anything installed that the lockfile does not hold.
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
from ddra.sandbox import check_limits, docker_host, egress_proxy, install_record, installers, volumes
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

# A repo's .npmrc or .yarnrc could point installs at another registry, add auth headers or set options such as
# script-shell; a .yarnrc `yarn-path` would run a repo file in place of yarn. A .yarnclean makes yarn delete files
# from node_modules during the install.
INSTALL_SKIP = frozenset({volumes.NPMRC, ".yarnrc", ".yarnrc.yml", ".yarnclean"})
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


# Every node_modules folder of the install, each to the same place in the work area: the root one, and the ones a
# workspace install puts in package folders (yarn and npm put a version there when the root holds another one).
# `find` does not follow links, does not descend into a node_modules it found, and fails if a copy fails.
_COPY_MODULES = (
    f"cd {_DEPS_MOUNT}/repo && find . -name node_modules -type d -prune -exec sh -c"
    f' \'for d; do mkdir -p "$0/${{d%/*}}" && cp -a "$d" "$0/$d" || exit 1; done\' {REPO_DIR} {{}} +'
)


def _check_script(command: str, limit: int) -> str:
    """Unpack the tree from stdin into the tmpfs work area, copy node_modules in, then run the command."""
    setup = f"tar -xf - -C {VOLUME_MOUNT} && mkdir -p {REPO_DIR} && ( {_COPY_MODULES} ) && cd {REPO_DIR}"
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
    command: str | None = None,
    timeout_s: int = INSTALL_TIMEOUT_S,
    sdists: Sequence[Sequence[object]] = (),
) -> CheckResult:
    """Install from the base tree (the agent cannot edit manifests) and attach the node_modules snapshot.

    Which installer: the tree decides, here and nowhere else. A Python tree (dispatch decided it when the tree was
    loaded) installs with uv or pip (ecosystems.python.sandbox; `image` and `command` are the npm ones and are not
    used there, `sdists` only there). A JavaScript tree uses sandbox.installers.for_tree: npm or yarn v1.
    `command` (default: the tree's installer's) replaces only the command; the installer's environment stays.
    Raises installers.UnsupportedLockfileError for lockfiles no installer here reads. Every ecosystem runs inside
    docker_host's Docker-on-demand wrapper."""
    docker_host.ensure_docker()  # starts Docker Desktop on a Mac if it is not running
    with docker_host.sandbox_call():
        if tree.ecosystem in PYTHON:
            from ddra.ecosystems.python import sandbox as python
            from ddra.ecosystems.python.sdists import Pin

            pins = [Pin.from_list(list(row)) for row in sdists]
            return python.install(tree, run_id=run_id, snapshot_dir=snapshot_dir, timeout_s=timeout_s, pins=pins)
        return _install(
            tree, run_id=run_id, image=image, snapshot_dir=snapshot_dir, command=command, timeout_s=timeout_s
        )


def _install(
    tree: CanonicalTree, *, run_id: str, image: str, snapshot_dir: Path, command: str | None, timeout_s: int
) -> CheckResult:
    """The JavaScript install (npm or yarn v1)."""
    installer = installers.for_tree(tree)
    volume = deps_volume(run_id)
    volumes.fill(volume, tree, with_edits=False, run_id=run_id, skip_names=INSTALL_SKIP)
    name = resource_name(run_id, "install")
    lifetime_s = timeout_s + 2 * HOST_GRACE_S
    with egress_proxy.session(run_id, lifetime_s=lifetime_s, attached=(name,)) as egress:
        spec = RunSpec(
            name=name,
            image=image,
            mounts=(Mount(volume, VOLUME_MOUNT),),
            script=_script(f"({command or installer.command}) && {install_record.LINK_CHECK}", 2000),
            timeout_s=timeout_s,
            network=egress.network,
            run_id=run_id,
            env=installer.env + egress.env,
            runtime=docker_host.runtime(),
        )
        done = run(spec)
        log = egress.records()
    result = CheckResult(done.exit_code, done.output[-2000:], done.duration_s, done.timed_out, egress=log)
    if result.passed:
        record = install_record.read_record(volume, install_record.record_path(installer.kind), run_id=run_id)
        problem = install_record.verify(installer.kind, tree, record) or install_record.verify_installed(
            installer.kind, tree, install_record.read_installed(volume, run_id=run_id)
        )
        if problem:
            return CheckResult(install_record.EXIT_RECORD, f"ddra: {problem}", done.duration_s, False, egress=log)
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
    docker_host.ensure_docker()
    if tree.ecosystem in PYTHON:
        from ddra.ecosystems.python import sandbox as python

        with docker_host.sandbox_call():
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
        runtime=docker_host.runtime(),
    )
    with check_limits.slot(), docker_host.sandbox_call():  # process-wide: each check holds its work area in memory
        done = run(spec)
    if done.exit_code == SETUP_FAILED and not done.timed_out:
        raise SandboxInfraError(f"check work area could not be prepared: {done.output[-800:]}")
    return _result(done, output_limit)


def cleanup(run_id: str) -> None:
    """Drop the run's deps volume (checks use no volume of their own)."""
    volumes.remove(deps_volume(run_id))

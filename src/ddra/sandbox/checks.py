"""Install dependencies once per run and run the project's checks offline, each in a fresh work area.

install: deps volume <- canonical base tree without any .npmrc, .yarnrc, .yarnrc.yml or .yarnclean; then `npm ci
--ignore-scripts`, or for a yarn v1 project `yarn install --frozen-lockfile --ignore-scripts` (sandbox.installers:
which one, and how each is kept to the registry's defaults). The install container sits on the run's internal
network; its only way out is the allowlisting proxy (sandbox.egress_proxy), which tunnels to the npm registry on 443
and nothing else, and whose log comes back as `CheckResult.egress`. After it, sandbox.install_record fails the
install on a node_modules symlink out of the volume, or on anything installed that the lockfile does not hold (for
yarn, a package inside a pinned parent's own tarball counts as held: sandbox.yarn_bundled; and every entry of
yarn's cache must be a package yarn.lock pins: sandbox.yarn_fetched).
node_modules exported to a host snapshot the agent can read. run_check: a fresh size-capped tmpfs work area <- tree
+ edits (a tar on stdin) + node_modules (copied from the deps volume, mounted read-only); `--network none`. Nothing
a check writes reaches the Docker disk: the work area, like /tmp, is memory, capped in size and counted against
the container's memory limit, so a test that writes without end gets ENOSPC instead of filling the disk that
Postgres shares.

npm per-test check: for `npm test` on a tree whose base `scripts.test` starts a runner verification.npm_outcomes
accepts, the check runs that runner with our reporter and guard instead (sandbox.npm_check_script). Its JS files
come from a volume of the check's own, mounted read-only at /ddra; the result carries the report's outcomes.
"""

import secrets
from collections.abc import Sequence
from pathlib import Path

from ddra.core import secret_text
from ddra.ecosystems import dispatch
from ddra.ecosystems.dispatch import PYTHON
from ddra.ecosystems.npm import instrument as npm_instrument
from ddra.ecosystems.npm import reporter_argv
from ddra.sandbox import (
    check_limits,
    check_result,
    docker_host,
    egress_proxy,
    install_record,
    installers,
    npm_check_script,
    volumes,
    yarn_cache,
    yarn_fetched,
)
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import (
    HOST_GRACE_S,
    OUTPUT_LIMIT,
    VOLUME_MOUNT,
    Completed,
    Mount,
    RunSpec,
    SandboxInfraError,
    resource_name,
    run,
)
from ddra.verification import npm_outcomes, outcomes, runner_guard

# A repo's .npmrc or .yarnrc could point installs at another registry, add auth headers or set options such as
# script-shell; a .yarnrc `yarn-path` would run a repo file in place of yarn. A .yarnclean makes yarn delete files
# from node_modules during the install.
INSTALL_SKIP = frozenset({volumes.NPMRC, ".yarnrc", ".yarnrc.yml", ".yarnclean"})

# Defined in check_result (the Python installer uses them without importing this module); callers import them here.
CheckResult = check_result.CheckResult
deps_volume = check_result.deps_volume
INSTALL_TIMEOUT_S = check_result.INSTALL_TIMEOUT_S
CHECK_TIMEOUT_S = check_result.CHECK_TIMEOUT_S
SETUP_FAILED = check_result.SETUP_FAILED
_DEPS_MOUNT = npm_check_script.DEPS_MOUNT


_script = npm_check_script.script  # the install's script, and the unguarded check's (sandbox.npm_check_script)


def _result(done: Completed, limit: int) -> CheckResult:
    return CheckResult(done.exit_code, npm_check_script.plain(done.output)[-limit:], done.duration_s, done.timed_out)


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
    loaded) installs with uv or pip (sandbox.python_sandbox; `image` and `command` are the npm ones and are not
    used there, `sdists` only there). A JavaScript tree uses sandbox.installers.for_tree: npm or yarn v1.
    `command` (default: the tree's installer's) replaces only the command; the installer's environment stays.
    Raises installers.UnsupportedLockfileError for lockfiles no installer here reads. Every ecosystem runs inside
    docker_host's Docker-on-demand wrapper."""
    docker_host.ensure_docker()  # starts Docker Desktop on a Mac if it is not running
    with docker_host.sandbox_call():
        if tree.ecosystem in PYTHON:
            from ddra.ecosystems.python.sdists import Pin
            from ddra.sandbox import python_sandbox as python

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
        problem = _verify(installer.kind, tree, volume, run_id)
        if problem:
            return CheckResult(install_record.EXIT_RECORD, f"ddra: {problem}", done.duration_s, False, egress=log)
        tree.deps_snapshot = volumes.export_node_modules(volume, snapshot_dir, run_id=run_id)
    return result


def _verify(kind: str, tree: CanonicalTree, volume: str, run_id: str) -> str | None:
    """What install_record (and, for yarn, the yarn cache) says is wrong with the finished install, if anything."""
    record = install_record.read_record(volume, install_record.record_path(kind), run_id=run_id)
    if problem := install_record.verify(kind, tree, record):
        return problem
    reader = yarn_cache.CacheReader(volume, run_id) if kind == "yarn" else None
    if reader is not None and (problem := yarn_fetched.check_tree(tree, reader.metadata())):
        return problem
    return install_record.verify_installed(kind, tree, install_record.read_installed(volume, run_id=run_id), reader)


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
        from ddra.sandbox import python_sandbox as python

        with docker_host.sandbox_call():
            return python.run_check(
                tree, run_id=run_id, check_no=check_no, command=command, timeout_s=timeout_s,
                output_limit=output_limit, work_bytes=work_bytes,
            )  # fmt: skip
    if tree.deps_snapshot is None:
        raise RuntimeError("run install() before run_check()")
    made = guarded(tree, command) if run_id not in _NO_REPORT else None
    if made is not None:
        found = _guarded_check(tree, made, run_id, check_no, image, timeout_s, output_limit, work_bytes)
        if found.outcomes is not None or found.timed_out:
            return found
        # No report (the guard or our reporter failed, or the tests ended the run): the pass or fail is plain
        # `npm test`'s, as without the check, so the check never changes the tests' exit code.
        if check_no == 1 and not tree.patch().files:
            _remember_no_report(run_id)
        purpose = f"check-{check_no}-plain"
    else:
        purpose = f"check-{check_no}-run"
    return _plain_check(tree, command, purpose, run_id, image, timeout_s, output_limit, work_bytes)


def _plain_check(
    tree: CanonicalTree,
    command: str,
    purpose: str,
    run_id: str,
    image: str,
    timeout_s: int,
    output_limit: int,
    work_bytes: int | None,
) -> CheckResult:
    """The npm check without our reporter: the command as it is, stdout and stderr together."""
    spec = RunSpec(
        name=resource_name(run_id, purpose),
        image=image,
        mounts=(Mount(deps_volume(run_id), _DEPS_MOUNT, read_only=True),),
        script=npm_check_script.check_script(command, output_limit),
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
        raise SandboxInfraError(f"check work area could not be prepared: {secret_text.mask(done.output)[-800:]}")
    return _result(done, output_limit)


# Runs in this process whose opening check gave no report: check 1 on the tree with no edits (a round's or a
# bench case's `before`), which shows whether this runner can report at all. Later checks of the run go straight
# to plain `npm test`, so the suite runs twice once at most. An agent's check never decides it (its edits can end
# the run early, and the final check must still try for a report). Cost only: a check here is plain `npm test`,
# the same pass or fail and output a guarded check without a report falls back to. A restarted process tries
# once more.
_NO_REPORT: set[str] = set()
_MAX_REMEMBERED = 1000


def _remember_no_report(run_id: str) -> None:
    if len(_NO_REPORT) >= _MAX_REMEMBERED:
        _NO_REPORT.clear()
    _NO_REPORT.add(run_id)


def guarded(tree: CanonicalTree, command: str) -> npm_instrument.Instrumented | None:
    """The guarded run for an npm check, or None for the old check: the switch is off (npm_outcomes), the command
    is not `npm test`, the base tree's `scripts.test` starts no runner we know, or a coverage wrapper starts it."""
    if command != dispatch.NPM_TEST_CMD or npm_outcomes.runner(tree.npm_runner) is None:
        return None
    assert tree.npm_runner is not None  # npm_outcomes.runner gave a kind
    return npm_instrument.through_npm(tree.npm_runner)


def reporter_files() -> dict[str, bytes]:
    """The JS files mounted read-only at /ddra: the reporters, the guard, the summariser and their helpers."""
    return {f.name: f.read_bytes() for f in sorted(reporter_argv.SOURCE_DIR.iterdir()) if f.suffix in (".cjs", ".mjs")}


def _guarded_check(
    tree: CanonicalTree,
    made: npm_instrument.Instrumented,
    run_id: str,
    check_no: int,
    image: str,
    timeout_s: int,
    output_limit: int,
    work_bytes: int | None,
) -> CheckResult:
    """run_check with our reporter and guard (sandbox.npm_check_script): the JS files come from a volume of this
    check, mounted read-only at /ddra and removed after it; the nonce is made here, per check."""
    nonce = secrets.token_hex(16)
    files = resource_name(run_id, f"check-{check_no}-ddra")
    spec = RunSpec(
        name=resource_name(run_id, f"check-{check_no}-run"),
        image=image,
        mounts=(
            Mount(deps_volume(run_id), _DEPS_MOUNT, read_only=True),
            Mount(files, reporter_argv.REPORTER_DIR, read_only=True),
        ),
        script=npm_check_script.guarded_check_script(made, output_limit),
        timeout_s=timeout_s,
        network="none",
        workdir=VOLUME_MOUNT,
        run_id=run_id,
        env=((runner_guard.NONCE_ENV, nonce),),
        work_tmpfs_bytes=check_limits.work_bytes() if work_bytes is None else work_bytes,
        stdin=volumes.tree_tar(tree, with_edits=True),
        output_limit=output_limit + outcomes.MAX_MARK_BYTES + 100,
        runtime=docker_host.runtime(),
    )
    with check_limits.slot(), docker_host.sandbox_call():
        try:
            volumes.fill_files(files, reporter_files(), run_id=run_id)
            done = run(spec)
        finally:
            volumes.remove(files)
    if done.exit_code == SETUP_FAILED and not done.timed_out:
        raise SandboxInfraError(f"check work area could not be prepared: {secret_text.mask(done.output)[-800:]}")
    tail, report = npm_check_script.split(done.stdout, done.stderr, nonce)
    tail = npm_check_script.plain(tail)
    if report is None:
        return CheckResult(done.exit_code, tail[-output_limit:], done.duration_s, done.timed_out)
    return CheckResult(
        done.exit_code,
        tail[-output_limit:],
        done.duration_s,
        done.timed_out,
        outcomes=report.outcomes,
        results_from_workers=report.results_from_workers,
    )


def image_name(tree: CanonicalTree, image: str) -> str:
    """The image `run_check` uses for this tree, for the evidence. npm: `image`, pinned by digest. Python: the local tag
    of the image we build, which holds a hash of its Dockerfile."""
    if tree.ecosystem in PYTHON:
        from ddra.sandbox import python_sandbox as python

        return python.image_name(tree)
    return image


def cleanup(run_id: str) -> None:
    """Drop the run's deps volume (checks use no volume of their own)."""
    _NO_REPORT.discard(run_id)
    volumes.remove(deps_volume(run_id))

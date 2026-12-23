"""Install a Python project's dependencies once per run, and run its tests offline in a fresh work area.

The same hardened containers as the npm path (sandbox.checks, docker_runner.run_argv): uid 10001, no capabilities,
read-only root, tmpfs work area, memory/pids/CPU limits, `--network none` for tests. What differs:

install  The deps volume gets the base tree. A virtual environment is made at /sandbox/venv in that volume:
           uv:  `uv sync --frozen --no-install-project --no-build` (+ the test extras and groups the project
                declares), with every uv config file ignored (UV_NO_CONFIG) and no Python download;
           pip: `python -m venv`, then `pip --isolated install --only-binary=:all: [--require-hashes --no-deps]
                -r <root requirement files>`, with pip's config file set to /dev/null.
         The project itself is never built or installed: building it runs its build backend (setup.py, hatchling
         plugins), which is repository code, so it is treated like an npm install script and not run. Tests import
         the project from the work tree instead (PYTHONPATH = src/ and the repo root), and a folder with only its
         name and version is added so importlib.metadata finds it (sandbox.python_metadata). No source distribution is
         built either (`--no-build`, `--only-binary`): a package with no wheel stops the install with `needs_build`.
         The only network is the run's egress proxy, which tunnels to pypi.org:443 and files.pythonhosted.org:443.
         site-packages is then copied to a host snapshot the agent's read_file and search_code can read.
check    The tree + edits arrive as a tar on stdin and are unpacked into the tmpfs; /sandbox/venv is a link to the
         read-only venv in the deps volume, so its absolute paths (pyvenv.cfg, script shebangs) still hold.
"""

import json
import re
import secrets
import shlex
import subprocess
from collections.abc import Sequence
from pathlib import Path

from ddra.core import secret_text
from ddra.ecosystems.python import images, sdists
from ddra.ecosystems.python.layout import Layout
from ddra.ecosystems.python.project_metadata import WRITE_FAILED_MARK
from ddra.ecosystems.python.sdists import NEEDS_BUILD_MARK
from ddra.sandbox import check_limits, docker_host, egress_proxy, python_images, python_metadata, volumes
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.check_result import CHECK_TIMEOUT_S, INSTALL_TIMEOUT_S, SETUP_FAILED, CheckResult, deps_volume
from ddra.sandbox.docker_runner import (
    HELPER_IMAGE,
    HOST_GRACE_S,
    OUTPUT_LIMIT,
    REPO_DIR,
    SANDBOX_USER,
    VOLUME_MOUNT,
    Completed,
    Mount,
    RunSpec,
    SandboxInfraError,
    labels,
    resource_name,
    run,
)
from ddra.verification import outcomes, runner_guard

INDEX_URL = "https://pypi.org/simple"
VENV = f"{VOLUME_MOUNT}/venv"
_DEPS_MOUNT = "/deps"
# uv: "... can't be installed because it is marked as `--no-build` but has no binary distribution";
# pip with --only-binary=:all:: "Could not find a version that satisfies the requirement x==1 (from versions: none)".
_NEEDS_BUILD = re.compile(
    r"marked as `--no-build`|has no binary distribution|from versions: none\)|no usable wheels"
    r"|no matching distributions available"  # pip with -c: no wheel for this Python, or an sdist only
)
# Read by uv and pip: no config file of the repo, the image or the user applies; no Python is downloaded.
INSTALL_ENV: tuple[tuple[str, str], ...] = (
    ("UV_NO_CONFIG", "1"),
    ("UV_PYTHON_DOWNLOADS", "never"),
    ("UV_PROJECT_ENVIRONMENT", VENV),
    ("UV_CACHE_DIR", f"{VOLUME_MOUNT}/.uv-cache"),
    ("UV_LINK_MODE", "copy"),
    ("UV_NO_PROGRESS", "1"),
    ("PIP_CONFIG_FILE", "/dev/null"),
    ("PIP_NO_INPUT", "1"),
    ("PYTHONDONTWRITEBYTECODE", "1"),
)
CHECK_ENV: tuple[tuple[str, str], ...] = (
    ("PATH", f"{VENV}/bin:/usr/local/bin:/usr/bin:/bin"),
    ("VIRTUAL_ENV", VENV),
    ("PYTHONPATH", f"{REPO_DIR}/src:{REPO_DIR}"),
    ("PYTHONDONTWRITEBYTECODE", "1"),
    ("PYTHONNOUSERSITE", "1"),
)
# Left out of the install volume at any depth (defence in depth: uv and pip are also told to read no config file).
INSTALL_SKIP = frozenset({"uv.toml", "pip.conf", "pip.ini", ".python-version", ".npmrc"})
# The install's working directory: not the repo, so nothing there is on sys.path (with `-I` as well).
INSTALL_WORKDIR = "/tmp"  # noqa: S108 - the container's own private tmpfs
MAX_SNAPSHOT_BYTES = 2 * 1024**3
MAX_SNAPSHOT_ENTRIES = 300_000


def install_command(layout: Layout, proxy_url: str, pins: Sequence[sdists.Pin] = ()) -> str:
    """The install command for this layout. Every argument is ours or a path the layout check accepted. It runs
    with its working directory outside the repo (INSTALL_WORKDIR) and every Python in isolated mode (`-I`: no
    cwd, PYTHONPATH or user site on sys.path), so no repository module (a root `venv.py` or `logging.py`) is
    imported by venv, pip or the fetch script; files are named by absolute path. uv skips every workspace member
    and the root (`--no-install-workspace`). `--no-sources` is not passed: uv 0.13.13 refuses it with `--frozen`,
    and under `--frozen` the lock alone decides the sources (every non-PyPI source in it is refused by the layout).
    With `pins` (sdists unchanged from base, sdists.allowed), the fetch script runs first, by hash, and the
    install skips what it fetched; the build happens later in a container with no network (build_script)."""
    files = [f"{REPO_DIR}/{_quoted(f)}" for f in layout.requirement_files]
    fetch = ""
    if pins:
        script = shlex.quote(sdists.FETCH_SCRIPT)
        fetch = f"python3 -I -c {script} {' '.join(files) if layout.kind == 'pip' else ''}".rstrip() + " && "
    if layout.kind == "uv":
        sets = [f"--extra {e}" for e in layout.extras] + [f"--group {g}" for g in layout.groups]
        skip = f" $(cat {sdists.SDIST_DIR}/built.txt)" if pins else ""
        uv = (
            f"uv sync --project {REPO_DIR} --frozen --no-install-project --no-install-workspace "
            "--no-build --no-python-downloads --python /usr/local/bin/python3 "
            f"--default-index {INDEX_URL} {' '.join(sets)}"
        ).strip()
        return f"{fetch}{uv}{skip} && rm -rf {VOLUME_MOUNT}/.uv-cache"
    reqs = [f"{sdists.REQ_DIR}/{i}.txt" for i in range(len(files))] if pins else files
    constraints = [f"-c {REPO_DIR}/{_quoted(c)}" for c in layout.constraint_files]
    args = " ".join([*(f"-r {r}" for r in reqs), *constraints])
    hashes = "--require-hashes --no-deps " if layout.hashed else ""
    pip = (
        f"{VENV}/bin/python -I -m pip --isolated install --no-input --disable-pip-version-check --no-cache-dir "
        f"--index-url {INDEX_URL} --proxy {proxy_url} --only-binary=:all: {hashes}{args}"
    )
    return f"python3 -I -m venv {VENV} && {fetch}{pip}"


def _quoted(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", name) or ".." in name.split("/"):
        raise ValueError(f"unexpected requirements file name {name!r}")
    return name


def _script(command: str, limit: int) -> str:
    reserved = f"[ $rc -eq 125 ] || [ $rc -eq {SETUP_FAILED} ] && rc=1"
    return f"({command}) > /tmp/ddra-out 2>&1; rc=$?; {reserved}; tail -c {limit} /tmp/ddra-out; exit $rc"


def needs_build(result: CheckResult) -> bool:
    return not result.passed and NEEDS_BUILD_MARK in result.output_tail


def _layout(tree: CanonicalTree) -> Layout:
    found = tree.layout  # decided once, when the tree was loaded (dispatch, with .github/ddra.toml)
    if not isinstance(found, Layout):
        raise ValueError("not a supported Python project (the preflight refuses it before any install)")
    return found


def image_name(tree: CanonicalTree) -> str:
    """The tag of `image_for`, without building or asking Docker."""
    return images.tag(_layout(tree).python)


def image_for(tree: CanonicalTree) -> str:
    return python_images.ensure(_layout(tree).python)


def install(
    tree: CanonicalTree,
    *,
    run_id: str,
    snapshot_dir: Path,
    timeout_s: int = INSTALL_TIMEOUT_S,
    pins: Sequence[sdists.Pin] = (),
) -> CheckResult:
    """Install from the base tree into the run's deps volume and attach the site-packages snapshot. `pins`: the
    sdists the preflight allows to be built (unchanged from base, hashed); with none, nothing is ever built."""
    layout = _layout(tree)
    image = python_images.ensure(layout.python)
    volume = deps_volume(run_id)
    volumes.fill(volume, tree, with_edits=False, run_id=run_id, skip_names=INSTALL_SKIP)
    name = resource_name(run_id, "install")
    lifetime_s = timeout_s + 2 * HOST_GRACE_S
    with egress_proxy.session(run_id, lifetime_s=lifetime_s, attached=(name,), hosts=egress_proxy.PYPI_HOSTS) as egress:
        spec = RunSpec(
            name=name,
            image=image,
            mounts=(Mount(volume, VOLUME_MOUNT),),
            script=_script(install_command(layout, egress.proxy_url, pins), 2000),
            timeout_s=timeout_s,
            network=egress.network,
            run_id=run_id,
            runtime=docker_host.runtime(),
            env=(*INSTALL_ENV, *egress.env, ("DDRA_SDISTS", json.dumps([p.as_list() for p in pins]))),
            workdir=INSTALL_WORKDIR,
        )
        done = run(spec)
        log = egress.records()
    if done.exit_code == 0 and pins:
        done = _build(image, volume, run_id, timeout_s, done)
    if done.exit_code == 0 and not done.timed_out:
        wrote = python_metadata.write(tree, layout, image=image, volume=volume, venv=VENV, run_id=run_id,
                                      workdir=INSTALL_WORKDIR)  # fmt: skip
        if wrote is not None and (wrote.exit_code != 0 or wrote.timed_out):
            why = "timed out" if wrote.timed_out else wrote.output[-800:]
            note = f"{done.output}\n{WRITE_FAILED_MARK}: could not write the project's name and version: {why}"
            done = Completed(wrote.exit_code or 1, note, done.duration_s, wrote.timed_out)
    tail = done.output[-2000:]
    if done.exit_code != 0 and not done.timed_out and _NEEDS_BUILD.search(tail):
        tail = f"{tail}\n{NEEDS_BUILD_MARK}: a package has no wheel; building it would run its build backend"
    result = CheckResult(done.exit_code, tail, done.duration_s, done.timed_out, egress=log)
    if result.passed:
        tree.deps_snapshot = export_site_packages(volume, snapshot_dir, run_id=run_id)
    return result


def _build(image: str, volume: str, run_id: str, timeout_s: int, installed: Completed) -> Completed:
    """Build the fetched sdists in a container of their own: no network, the deps volume read-only, output to an
    empty volume of its own. Then, in another container with no network, check the wheels against the pins and
    install them offline. The build backend never gets write access to the venv the tests use."""
    out = resource_name(run_id, "wheels")
    volumes.recreate_owned(out, run_id=run_id)
    try:
        steps = (
            ("build", (Mount(volume, VOLUME_MOUNT, read_only=True), Mount(out, sdists.OUT_DIR)),
             sdists.build_script(images.BUILD_VENV)),
            ("install-built", (Mount(volume, VOLUME_MOUNT), Mount(out, sdists.OUT_DIR, read_only=True)),
             sdists.install_built_script(VENV)),
        )  # fmt: skip
        output = installed.output
        for purpose, mounts, script in steps:
            spec = RunSpec(
                name=resource_name(run_id, purpose),
                image=image,
                mounts=mounts,
                script=_script(script, 2000),
                timeout_s=timeout_s,
                network="none",
                run_id=run_id,
                runtime=docker_host.runtime(),
                env=INSTALL_ENV,
                workdir=INSTALL_WORKDIR,
            )
            done = run(spec)
            output += "\n" + done.output
            if done.exit_code != 0:
                note = f"\n{NEEDS_BUILD_MARK}: building an sdist unchanged from base failed ({purpose}; no network)"
                return Completed(done.exit_code, output + note, done.duration_s, done.timed_out)
        return installed
    finally:
        volumes.remove(out)


def _check_script(command: str, limit: int) -> str:
    """Unpack the tree, take the run's nonce out of the environment (so the tests do not inherit it), run the
    (instrumented) command keeping the tail of its output, kill whatever the tests left running, then our summary
    (verification.outcomes): one marker line and our END line, both with the nonce, after the tail on stdout."""
    setup = (
        f"tar -xf - -C {VOLUME_MOUNT} && mkdir -p {REPO_DIR} && ln -s {_DEPS_MOUNT}/venv {VENV}"
        f" && [ -x {VENV}/bin/python ] && cd {REPO_DIR}"
    )
    failed = f"echo 'ddra: could not prepare the work area' >&2; exit {SETUP_FAILED}"
    reserved = f"[ $rc -eq 125 ] || [ $rc -eq {SETUP_FAILED} ] && rc=1"
    nonce = f'N="${runner_guard.NONCE_ENV}"; unset {runner_guard.NONCE_ENV}'
    checked = outcomes.runner(command) is not None
    leftovers = f"{outcomes.KILL_LEFTOVERS}; " if checked else ""
    run_tests = (
        f"({outcomes.instrument(command)}) > /tmp/ddra-out 2>&1; rc=$?; {leftovers}{reserved}; "
        f"tail -c {limit} /tmp/ddra-out"
    )
    marker = f"; {outcomes.summary_command('N')}" if checked else ""
    return f"{nonce}; {{ {setup}; }} || {{ {failed}; }}; {run_tests}{marker}; exit $rc"


def run_check(
    tree: CanonicalTree,
    *,
    run_id: str,
    check_no: int,
    command: str,
    timeout_s: int = CHECK_TIMEOUT_S,
    output_limit: int = OUTPUT_LIMIT,
    work_bytes: int | None = None,
) -> CheckResult:
    """Run `command` (pytest) on tree + agent edits with no network, in a work area that disappears with it."""
    if tree.deps_snapshot is None:
        raise RuntimeError("run install() before run_check()")
    nonce = secrets.token_hex(16)  # made here, per run; the container gets it only through the environment
    spec = RunSpec(
        name=resource_name(run_id, f"check-{check_no}-run"),
        image=image_for(tree),
        mounts=(Mount(deps_volume(run_id), _DEPS_MOUNT, read_only=True),),
        script=_check_script(command, output_limit),
        timeout_s=timeout_s,
        network="none",
        workdir=VOLUME_MOUNT,
        run_id=run_id,
        runtime=docker_host.runtime(),
        env=(*CHECK_ENV, (runner_guard.NONCE_ENV, nonce)),
        work_tmpfs_bytes=check_limits.work_bytes() if work_bytes is None else work_bytes,
        stdin=volumes.tree_tar(tree, with_edits=True),
        output_limit=output_limit + outcomes.MAX_MARK_BYTES + 100,
    )
    with check_limits.slot():
        done = run(spec)
    if done.exit_code == SETUP_FAILED and not done.timed_out:
        raise SandboxInfraError(f"check work area could not be prepared: {secret_text.mask(done.output)[-800:]}")
    tail, found = outcomes.split_output(done.stdout, nonce)  # stdout only: the tests can write to stderr freely
    if done.stderr:
        tail = f"{tail}\n{done.stderr}"
    return CheckResult(done.exit_code, tail[-output_limit:], done.duration_s, done.timed_out, outcomes=found)


def export_site_packages(deps: str, dest: Path, *, run_id: str | None = None, timeout_s: float = 600) -> Path:
    """Stream the venv's site-packages out of the deps volume into `dest/site-packages` (data-only tar filter,
    capped in bytes and entries), for the agent's read_file and search_code."""
    dest.mkdir(parents=True, exist_ok=True)
    script = "cd /deps/venv/lib/python3*/ && tar -cf - site-packages"
    args = ["docker", "run", "--rm", "--quiet", *docker_host.runtime_flags(), "--network", "none", "--read-only"]
    args += ["--security-opt", "no-new-privileges", *labels(run_id), "--cap-drop", "ALL", "--user", SANDBOX_USER]
    args += ["-v", f"{deps}:/deps:ro", HELPER_IMAGE]
    args += ["sh", "-c", script]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:  # noqa: S603
        assert proc.stdout is not None
        try:
            volumes.extract_capped(proc.stdout, dest, max_bytes=MAX_SNAPSHOT_BYTES, max_entries=MAX_SNAPSHOT_ENTRIES)
        except BaseException:
            proc.kill()
            raise
        finally:
            proc.stdout.close()
            rc = proc.wait(timeout=timeout_s)
    if rc != 0:
        raise volumes.VolumeError(f"site-packages export failed (rc {rc})")
    return dest

"""The real Python suite: DepBench `pip` tasks, screened and validated the same way as the npm ones.

A task folder is untrusted data: it is read, never run, and only its id goes into the repository
(benchmarks/real/python/manifest.json). The upstream repository is fetched at the pinned commit with the hardened
git of bench.real.git_fetch; no repository code runs on the host.

screen    from the base checkout and the task's patches (no Docker): the base layout must be one we support
          (ecosystems.python.layout), the bump must change its lock (uv.lock, or a root requirements file), the human
          fix must edit only paths the agent may write (ecosystems.python.paths) and the tests must run at the root.
          Dependabot's uv PRs change pyproject.toml and uv.lock together; when DepBench put the uv.lock hunk in the
          human fix instead, that hunk is moved to the bump (and out of the reference).
validate  in the sandbox (Docker, PyPI through the egress proxy): install head, then
            head + hidden tests          must FAIL
            head + human fix + hidden    must PASS
"""

import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.real import depbench, git_fetch
from ddra.bench.real.case import RealCase
from ddra.bench.real.depbench import DepbenchTask, TaskError
from ddra.bench.real.diffs import touched
from ddra.bench.real.grading import graded_tree
from ddra.bench.real.validate import Step, Validation
from ddra.ecosystems import dispatch
from ddra.ecosystems.python import paths
from ddra.ecosystems.python.layout import Layout, Refusal
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import slugify

ECOSYSTEM = "pip"  # DepBench's name for every Python task (pip, uv, poetry, ...)
_IMAGE = re.compile(r"^FROM\s+(python:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64})\s*$", re.M)
_VENV_PYTHON = re.compile(r"^(?:/app/\.venv/bin/)?python(?:3)? -m pytest\b|^pytest\b")
UV_LOCK = "uv.lock"


class OutOfScopeError(ValueError):
    """The task is not a case for our pipeline (reasons in the message)."""


@dataclass(frozen=True, slots=True)
class PythonTask:
    task: DepbenchTask
    base: Path  # the fetched upstream checkout (`src/`), reset to the base commit


def load(task_id: str, dataset: Path | None = None) -> DepbenchTask:
    """Parse a DepBench pip task: depbench.load_task's rules with a pinned `python:` image instead of `node:`."""
    data = dataset or depbench.dataset_dir()
    root = data / "tasks" / task_id
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", task_id) or not root.is_dir():
        raise TaskError(f"task {task_id} not found under {data}")
    meta = depbench._summary(data).get(task_id, {})
    if meta.get("ecosystem") != ECOSYSTEM:
        raise TaskError(f"{task_id}: ecosystem is {meta.get('ecosystem')!r}, not pip")
    dockerfile = depbench._read(root / "environment" / "Dockerfile")
    image, clone = _IMAGE.search(dockerfile), depbench._CLONE.search(dockerfile)
    run = depbench._RUN.search(depbench._read(root / "tests" / "test_state.py"))
    if image is None or clone is None:
        raise TaskError(f"{task_id}: pinned python image or clone line not found")
    return DepbenchTask(
        task_id=task_id,
        root=root,
        ecosystem=ECOSYSTEM,
        package=meta.get("library", ""),
        old_version=meta.get("old_version", ""),
        new_version=meta.get("new_version", ""),
        image=image.group(1),
        repo_url=clone.group(1),
        base_sha=clone.group(2),
        test_cmd=run.group("cmd") if run else "",  # "" = graded some other way; screen() says so
        test_cwd=depbench._cwd(task_id, run.group("cwd")) if run else "",
        bump_files=depbench._diff_paths(root / "environment" / "patches" / "manifest.patch"),
        fix_files=depbench._diff_paths(root / "solution" / "code.patch"),
        test_files=depbench._diff_paths(root / "tests" / "test.patch"),
    )


def task_ids(dataset: Path | None = None) -> list[str]:
    data = dataset or depbench.dataset_dir()
    return sorted(t for t, meta in depbench._summary(data).items() if meta.get("ecosystem") == ECOSYSTEM)


def test_command(task: DepbenchTask) -> str:
    """DepBench's pytest command with our interpreter: `python -m pytest <its arguments>` (the venv is on PATH)."""
    found = _VENV_PYTHON.match(task.test_cmd)
    if not task.test_cmd:
        raise OutOfScopeError("graded by a Python script (tests/test_state.py), not by one pytest command")
    if found is None:
        raise OutOfScopeError(f"test command is not pytest: {task.test_cmd[:120]!r}")
    return dispatch.PYTHON_TEST_CMD.replace(" -q", "") + task.test_cmd[found.end() :]


def lock_moved(task: DepbenchTask, layout: Layout) -> bool:
    """A uv bump whose uv.lock hunk DepBench put in the human fix (Dependabot changes both in one PR)."""
    return layout.kind == "uv" and UV_LOCK not in task.bump_files and UV_LOCK in task.fix_files


def screen(task: DepbenchTask, base: Path) -> list[str]:
    """Why `task` is out of scope, from the base checkout `base` and its patches (empty if it is in scope)."""
    layout = dispatch.classify_dir(base)
    if layout is None:
        return ["no Python project at the repository root"]
    if isinstance(layout, Refusal):
        return [f"{layout.code}: {layout.detail}"]
    out: list[str] = []
    locks = {UV_LOCK} if layout.kind == "uv" else set(layout.requirement_files)
    if not locks & {*task.bump_files, *(task.fix_files if lock_moved(task, layout) else ())}:
        out.append(f"the bump changes no lock of this {layout.kind} project (changes {list(task.bump_files)})")
    fix = [p for p in task.fix_files if not (p == UV_LOCK and lock_moved(task, layout))]
    if refused := [p for p in fix if paths.write_refusal(p) is not None]:
        out.append(f"human fix edits paths the agent may not write: {refused}")
    if task.test_cwd:
        out.append(f"tests run in {task.test_cwd}, not at the repository root")
    try:
        test_command(task)
    except OutOfScopeError as exc:
        out.append(str(exc))
    return out


def fetch(task: DepbenchTask, root: Path) -> PythonTask:
    src = root / task.task_id / "src"
    git_fetch.fetch(task.repo_url, task.base_sha, src)
    git_fetch.reset(src, task.base_sha)
    return PythonTask(task, src)


def _apply_lock_hunk(task: DepbenchTask, src: Path) -> None:
    git_fetch.git("apply", "--whitespace=nowarn", f"--include={UV_LOCK}", str(task.fix_patch.resolve()), cwd=src)


def build(pt: PythonTask, root: Path) -> RealCase:
    """Lay the task out like a synthetic case under root/<task>/case (repo = base + bump, hidden, reference)."""
    task, src = pt.task, pt.base
    layout = dispatch.classify_dir(src)
    if not isinstance(layout, Layout):
        raise OutOfScopeError(f"base layout: {layout}")
    case_dir = root / task.task_id / "case"
    if case_dir.exists():
        shutil.rmtree(case_dir)
    moved = lock_moved(task, layout)
    git_fetch.reset(src, task.base_sha)
    git_fetch.apply(src, task.bump_patch)
    git_fetch.apply(src, task.fix_patch)
    fixes = [t for t in touched(task.fix_patch.read_text(encoding="utf-8")) if not (moved and t.path == UV_LOCK)]
    if gone := [t.path for t in fixes if t.deleted]:
        raise OutOfScopeError(f"human fix deletes files: {gone}")
    reference = {t.path: (src / t.path).read_text(encoding="utf-8") for t in fixes}
    git_fetch.reset(src, task.base_sha)
    git_fetch.apply(src, task.bump_patch)
    if moved:
        _apply_lock_hunk(task, src)
    shutil.copytree(src, case_dir / "repo", symlinks=True, ignore=shutil.ignore_patterns(".git"))
    git_fetch.apply(src, task.test_patch)
    for t in touched(task.test_patch.read_text(encoding="utf-8")) if task.test_patch.is_file() else []:
        if t.deleted or (src / t.path).is_symlink():
            raise OutOfScopeError(f"hidden test patch deletes or links {t.path}")
        target = case_dir / "hidden" / t.path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / t.path, target)
    git_fetch.reset(src, task.base_sha)
    return RealCase(
        case_id=task.task_id,
        kind="repair",
        expected="patch",
        package=task.package,
        old_version=task.old_version,
        new_version=task.new_version,
        description=f"DepBench {task.task_id}: {task.package} {task.old_version} -> {task.new_version}",
        trap="",
        root=case_dir,
        reference=reference,
        shallow=None,
        image=f"python:{layout.python}",  # informational: the sandbox builds its own pinned image
        test_cmd=test_command(task),
        repo_url=task.repo_url,
        base_sha=task.base_sha,
        project_dir="",
        license="unknown",
    )


def validate(case: RealCase, *, work: Path) -> Validation:
    """Install head in the sandbox, then head + hidden must fail and head + fix + hidden must pass."""
    out = Validation(case.case_id, case.image, "ecosystems.python.sandbox.install_command")
    run_id = f"realpy-{slugify(case.case_id)[:24]}-{secrets.token_hex(3)}"
    scratch = work / run_id
    try:
        tree = CanonicalTree.from_dir(case.repo_dir)
        installed = checks.install(tree, run_id=run_id, image="", snapshot_dir=scratch / "deps")
        out.install = Step.of(installed)
        if not installed.passed:
            out.problems.append(f"install failed (rc {installed.exit_code}): {installed.output_tail[-300:]}")
            return out
        steps: tuple[tuple[str, dict[str, bytes]], ...] = (
            ("head", {}),
            ("fixed", {p: c.encode() for p, c in case.reference.items()}),
        )
        for no, (name, edits) in enumerate(steps, start=1):
            graded = graded_tree(case, edits, scratch / name)
            graded.deps_snapshot = tree.deps_snapshot
            step = Step.of(checks.run_check(graded, run_id=run_id, check_no=no, image="", command=case.test_cmd))
            setattr(out, name, step)
        if out.head is not None and out.head.exit_code == 0:
            out.problems.append("head + hidden tests pass: the bump breaks nothing the tests see")
        if out.fixed is not None and out.fixed.exit_code != 0:
            out.problems.append(f"human fix + hidden tests fail (rc {out.fixed.exit_code})")
    except Exception as exc:  # one broken case must not stop the others; the reason is recorded
        out.problems.append(f"{type(exc).__name__}: {exc}"[:800])
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(scratch, ignore_errors=True)
    return out


def lock_findings(case: RealCase, base: Path) -> list[str]:
    """The preflight's lock findings on this case's base -> head (what the service would say before any install)."""
    from ddra.ecosystems.python import checks as py_checks

    layout = dispatch.classify_dir(base)
    found, _ = py_checks.preflight(base, case.repo_dir, layout)
    return [f"{f.code}: {f.detail}"[:300] for f in found]

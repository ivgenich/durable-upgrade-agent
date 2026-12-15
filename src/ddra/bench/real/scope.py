"""Whether a DepBench task fits the real suite, from its patches alone (no network, no Docker).

In scope: the bump changes exactly one npm lockfile or one yarn lockfile (yarn v1 only: build() checks the format);
the human fix edits only paths our agent may write (the sandbox write allowlist) and never package.json or a lockfile;
fix, hidden tests and the test folder all sit inside the project; the hidden tests delete nothing. A task that fails
a rule is "out of scope" with a reason, not dropped.
"""

from pathlib import PurePosixPath

from ddra.bench.real.depbench import LOCKFILES, SUPPORTED_MANAGERS, DepbenchTask
from ddra.sandbox.path_policy import write_refusal

MANIFEST_NAMES = frozenset({"package.json", *LOCKFILES})


def inside(path: str, project_dir: str) -> bool:
    return not project_dir or path == project_dir or path.startswith(project_dir + "/")


def strip(path: str, project_dir: str) -> str:
    """Repo path -> project path (`server/src/a.ts` -> `src/a.ts` when the project is `server`)."""
    return path[len(project_dir) + 1 :] if project_dir else path


def problems(task: DepbenchTask, *, deleted_tests: tuple[str, ...] = ()) -> list[str]:
    """Why `task` is out of scope (empty if it is in scope)."""
    if task.ecosystem != "npm_and_yarn" or task.package_manager not in SUPPORTED_MANAGERS:
        return [f"package manager is {task.package_manager} (the bump changes no single npm or yarn lockfile)"]
    out: list[str] = []
    project = task.project_dir
    manifests = [p for p in task.fix_files if PurePosixPath(p).name in MANIFEST_NAMES]
    if manifests:
        out.append(f"human fix edits manifests/lockfiles: {manifests}")
    outside = [p for p in (*task.fix_files, *task.test_files) if not inside(p, project)]
    if outside:
        out.append(f"fix or hidden tests outside the npm project {project or '.'}: {outside}")
    refused = [p for p in task.fix_files if inside(p, project) and write_refusal(strip(p, project)) is not None]
    if refused:
        out.append(f"human fix edits paths the agent may not write: {refused}")
    if project and not inside(task.test_cwd, project):
        out.append(f"tests run in {task.test_cwd}, outside the npm project {project}")
    if deleted_tests:
        out.append(f"hidden test patch deletes files: {list(deleted_tests)}")
    return out

"""Parse one DepBench task folder into what the real suite needs. The folder is untrusted data: read, never run.

Layout used (dataset/tasks/<task_id>/):
  environment/Dockerfile                 FROM <pinned image>; `git clone <url> . && git checkout <sha>`
  environment/patches/manifest.patch     the dependency bump (package.json + lockfile) -> "head"
  solution/code.patch                    the human fix
  tests/test.patch                       the hidden tests, applied only at grading
  tests/test_state.py                    the test command and the folder it runs in (`cwd="/app/..."`)
and dataset/task_summary.json for the package and its two versions.
"""

import json
import os
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath

from ddra.bench.real.diffs import DiffError, paths, safe_rel
from ddra.core.paths import work_dir

DEPBENCH_ENV = "DDRA_DEPBENCH_DIR"
APP_DIR = "/app"
LOCKFILES = {"package-lock.json": "npm", "npm-shrinkwrap.json": "npm", "yarn.lock": "yarn", "pnpm-lock.yaml": "pnpm"}
INSTALL_LOCKS = ("package-lock.json", "yarn.lock")  # the lockfiles the sandbox installs from (yarn: v1 only)
SUPPORTED_MANAGERS = ("npm", "yarn")

_IMAGE = re.compile(r"^FROM\s+(node:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64})\s*$", re.M)
_CLONE = re.compile(
    r"git clone (https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)? \. && git checkout ([0-9a-f]{40})\b"
)
# The graded command: `result = subprocess.run(<one string literal>, shell=True, cwd="/app...", ...)`.
_RUN = re.compile(
    r"result\s*=\s*subprocess\.run\(\s*(?P<q>['\"])(?P<cmd>[^\n]+?)(?P=q)\s*,\s*shell=True\s*,\s*cwd=\"(?P<cwd>/app[^\"]*)\"",
    re.S,
)


class TaskError(ValueError):
    """A DepBench task folder is missing, malformed, or outside what the real suite supports."""


@dataclass(frozen=True, slots=True)
class DepbenchTask:
    task_id: str
    root: Path
    ecosystem: str
    package: str
    old_version: str
    new_version: str
    image: str
    repo_url: str
    base_sha: str
    test_cmd: str
    test_cwd: str  # repo-relative folder the command runs in ("" = repo root)
    bump_files: tuple[str, ...]
    fix_files: tuple[str, ...]
    test_files: tuple[str, ...]

    @property
    def bump_patch(self) -> Path:
        return self.root / "environment" / "patches" / "manifest.patch"

    @property
    def fix_patch(self) -> Path:
        return self.root / "solution" / "code.patch"

    @property
    def test_patch(self) -> Path:
        return self.root / "tests" / "test.patch"

    @property
    def package_manager(self) -> str:
        """npm | yarn | pnpm by the lockfile the bump changes; "none" if it changes no lockfile."""
        found = {LOCKFILES[PurePosixPath(p).name] for p in self.bump_files if PurePosixPath(p).name in LOCKFILES}
        return found.pop() if len(found) == 1 else "mixed" if found else "none"

    @property
    def project_dir(self) -> str:
        """Folder of the npm or yarn lockfile the bump changes ("" = repo root): where the install runs."""
        locks = [p for p in self.bump_files if PurePosixPath(p).name in INSTALL_LOCKS]
        if len(locks) != 1:
            raise TaskError(f"{self.task_id}: expected one package-lock.json or yarn.lock in the bump, got {locks}")
        parent = PurePosixPath(locks[0]).parent.as_posix()
        return "" if parent == "." else parent


def dataset_dir() -> Path:
    """DDRA_DEPBENCH_DIR, else <work dir>/depbench/dataset/dataset (the folder holding tasks/ and task_summary.json)."""
    env = os.environ.get(DEPBENCH_ENV)
    return Path(env).expanduser() if env else work_dir("depbench", "dataset", "dataset")


@cache
def _summary(dataset: Path) -> dict[str, dict[str, str]]:
    path = dataset / "task_summary.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TaskError(
            f"{path}: {exc} (run `ddra-bench cases fetch` to download it, or set DDRA_DEPBENCH_DIR)"
        ) from exc
    return {str(r["folder"]): {k: str(v) for k, v in r.items()} for r in rows if isinstance(r, dict) and "folder" in r}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TaskError(f"cannot read {path}: {exc}") from exc


def _cwd(task_id: str, cwd: str) -> str:
    rel = PurePosixPath(cwd).relative_to(APP_DIR).as_posix()
    rel = "" if rel == "." else rel
    if rel and not safe_rel(rel):
        raise TaskError(f"{task_id}: unsafe test folder {cwd!r}")
    return rel


def _diff_paths(path: Path) -> tuple[str, ...]:
    if not path.is_file():
        return ()
    try:
        return tuple(paths(_read(path)))
    except DiffError as exc:
        raise TaskError(f"{path}: {exc}") from exc


def load_task(task_id: str, dataset: Path | None = None) -> DepbenchTask:
    """Parse task `task_id`. Raises TaskError if anything the suite relies on is missing or looks unusual."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", task_id):
        raise TaskError(f"invalid task id {task_id!r}")
    data = dataset or dataset_dir()
    root = data / "tasks" / task_id
    meta = _summary(data).get(task_id)
    if meta is None or not root.is_dir():
        raise TaskError(f"task {task_id} not found under {data}")
    dockerfile = _read(root / "environment" / "Dockerfile")
    image, clone = _IMAGE.search(dockerfile), _CLONE.search(dockerfile)
    run = _RUN.search(_read(root / "tests" / "test_state.py"))
    if image is None or clone is None or run is None:
        missing = [n for n, m in (("pinned node image", image), ("clone line", clone), ("test command", run)) if not m]
        raise TaskError(f"{task_id}: not found: {', '.join(missing)}")
    return DepbenchTask(
        task_id=task_id,
        root=root,
        ecosystem=meta.get("ecosystem", ""),
        package=meta.get("library", ""),
        old_version=meta.get("old_version", ""),
        new_version=meta.get("new_version", ""),
        image=image.group(1),
        repo_url=clone.group(1),
        base_sha=clone.group(2),
        test_cmd=run.group("cmd"),
        test_cwd=_cwd(task_id, run.group("cwd")),
        bump_files=_diff_paths(root / "environment" / "patches" / "manifest.patch"),
        fix_files=_diff_paths(root / "solution" / "code.patch"),
        test_files=_diff_paths(root / "tests" / "test.patch"),
    )


def candidate_task_ids(dataset: Path | None = None) -> list[str]:
    """Every npm_and_yarn task whose bump changes exactly one npm or one yarn lockfile (the real suite's candidates).
    Whether a yarn.lock is v1 or Berry shows only in the repo itself: build() refuses Berry."""
    data = dataset or dataset_dir()
    out = []
    for task_id, meta in sorted(_summary(data).items()):
        if meta.get("ecosystem") != "npm_and_yarn":
            continue
        try:
            if load_task(task_id, data).package_manager in SUPPORTED_MANAGERS:
                out.append(task_id)
        except TaskError:
            continue
    return out

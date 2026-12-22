"""The one place that decides a repository's ecosystem, and what each ecosystem uses.

    npm  package.json (and its lockfile) at the root: the original path, unchanged
    uv   uv.lock at the root, no package.json
    pip  pinned requirements*.txt at the root, no package.json and no other lock

Shared code asks here: the canonical tree (write policy, what read_file maps to the install snapshot), the sandbox
(install and test commands), the preflight and the gates, the agent's prompt and tool texts. Detection reads only
root file names and the bytes of the root manifests, so it gives the same answer for the base tree, the head tree
and head + patch (the agent may not write any file it reads).
"""

import os
import shlex
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from ddra.core import path_policy
from ddra.ecosystems.npm import config_refs, test_runner
from ddra.ecosystems.python import layout as py_layout
from ddra.ecosystems.python import paths as py_paths
from ddra.ecosystems.python import repo_config

Ecosystem = Literal["npm", "uv", "pip"]
Reader = Callable[[str], bytes | None]
PYTHON: frozenset[str] = frozenset({"uv", "pip"})
NPM_TEST_CMD = "npm test"
PYTHON_TEST_CMD = "python -m pytest -q"
SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__"})  # folders the scan never enters
MAX_FILE_BYTES = 20_000_000  # a bigger file is read as missing
MAX_SCAN = 20_000  # paths looked at for a project in a subfolder


def classify(
    root_files: Mapping[str, bytes], all_paths: Iterable[str] = (), read: Reader | None = None
) -> py_layout.Layout | py_layout.Refusal | None:
    """The Python layout of a tree, a refusal with its reason, or None for a non-Python (npm) tree. `read(path)`
    gives any file of the tree; with it, `.github/ddra.toml` (repo_config) decides the layout when present."""
    return py_layout.detect(root_files, all_paths, read)


def ecosystem_of(found: py_layout.Layout | py_layout.Refusal | None) -> Ecosystem:
    return found.kind if isinstance(found, py_layout.Layout) else "npm"


def dir_reader(root: Path) -> Reader:
    """Read a repo-relative file under `root`: regular files only, never through a symlink, at most 20 MB."""

    def read(rel: str) -> bytes | None:
        if not repo_config.safe(rel):
            return None
        path = root.joinpath(*PurePosixPath(rel).parts)
        parents = [root.joinpath(*PurePosixPath(rel).parts[:i]) for i in range(1, len(PurePosixPath(rel).parts))]
        if any(p.is_symlink() for p in (*parents, path)) or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_bytes()

    return read


def _scan(root: Path) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    paths: list[str] = []
    if not root.is_dir():
        return files, paths
    for entry in sorted(root.iterdir()):
        if entry.is_file() and not entry.is_symlink() and entry.stat().st_size <= MAX_FILE_BYTES:
            files[entry.name] = entry.read_bytes()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        here = Path(dirpath)
        for name in filenames:
            paths.append((here / name).relative_to(root).as_posix())
            if len(paths) >= MAX_SCAN:
                return files, paths
    return files, paths


def classify_dir(root: Path) -> py_layout.Layout | py_layout.Refusal | None:
    return classify(*_scan(root), read=dir_reader(root))


def ecosystem_of_dir(root: Path) -> Ecosystem:
    files, _ = _scan(root)
    return ecosystem_of(classify(files, read=dir_reader(root)))


def test_cmd(ecosystem: str, found: py_layout.Layout | py_layout.Refusal | None = None) -> str:  # noqa: PT028
    """The test command: the repo's own from .github/ddra.toml when the layout came from it, else the default."""
    if isinstance(found, py_layout.Layout) and found.test_argv:
        return shlex.join(found.test_argv)
    return PYTHON_TEST_CMD if ecosystem in PYTHON else NPM_TEST_CMD


def npm_runner(read: Reader) -> test_runner.Runner | None:
    """The runner `npm test` starts, from the tree's root package.json (ecosystems/npm/test_runner), or None for a
    script runner. Read on the base tree only: the agent cannot change the scripts or the runner configs."""
    data = read("package.json")
    return None if data is None else test_runner.detect(data)


def write_refusal_for(
    found: py_layout.Layout | py_layout.Refusal | None, read: Reader, files: Collection[str]
) -> Callable[[str], str | None]:
    """The write allowlist of a tree: the ecosystem's, plus the config file and the test command's own files
    when .github/ddra.toml decided the layout (the agent must not change what "the tests" are)."""
    base = write_refusal(ecosystem_of(found))
    if found is None:  # npm: the files the base runner configs point at (ecosystems/npm/config_refs)
        return _NpmRefusal(base, config_refs.scan(read, files))
    if not (isinstance(found, py_layout.Layout) and found.configured):
        return base
    data = read(repo_config.CONFIG_PATH)
    try:
        pinned = set(repo_config.parse(data, read).pinned_paths(read)) if data is not None else set()
    except repo_config.ConfigError:
        pinned = {repo_config.CONFIG_PATH}

    def refusal(rel: str) -> str | None:
        if rel in pinned:
            return f"{rel} is protected: {repo_config.CONFIG_PATH} names it as part of how the tests run"
        return base(rel)

    return refusal


# config_refs.Protection.stopped -> what the agent reads, and the person the run is handed to (handover_steps)
_STOPPED = {
    "files": "name more files than ddra follows",
    "bytes": "load more text than ddra reads",
    "lookups": "name more paths and folders than ddra looks up",
    "size": "load a file over 1 MB, which ddra does not read",
    "depth": "nest deeper than ddra reads",
}


@dataclass(frozen=True, slots=True)
class _NpmRefusal:
    """The npm write allowlist: called with a path, it says why the path may not change."""

    base: Callable[[str], str | None]
    found: config_refs.Protection

    @property
    def stopped(self) -> str | None:
        limit = self.found.stopped
        return None if limit is None else f"the test-runner configs on the base branch {_STOPPED[limit]}"

    def __call__(self, rel: str) -> str | None:
        if rel in self.found.paths:
            return f"{rel} is protected: a test-runner config on the base branch runs it at config or test time"
        if self.stopped is not None and config_refs.is_code(rel):
            return f"{rel} is protected: {self.stopped}, so no JS or TS file may change"
        return self.base(rel)


def all_code_refused(refusal: Callable[[str], str | None]) -> str | None:
    """Why this write allowlist refuses every JS and TS file, or None when it does not (config_refs stopped early)."""
    return refusal.stopped if isinstance(refusal, _NpmRefusal) else None


def write_refusal(ecosystem: str) -> Callable[[str], str | None]:
    """The write allowlist for a normalised repo-relative path."""
    return py_paths.write_refusal if ecosystem in PYTHON else path_policy.write_refusal


def is_deps_path(ecosystem: str, rel: str) -> bool:
    """A path read_file serves from the install snapshot (node_modules/... or site-packages/...)."""
    return py_paths.is_deps(rel) if ecosystem in PYTHON else path_policy.is_node_modules(rel)


def agent_text(ecosystem: str) -> tuple[str, list[dict[str, Any]]]:
    """The system prompt and tool definitions the model gets."""
    if ecosystem in PYTHON:
        from ddra.ecosystems.python import agent_text as py_text

        return py_text.system(ecosystem), py_text.TOOLS
    from ddra.agent.prompt import SYSTEM
    from ddra.agent.tool_schemas import TOOLS

    return SYSTEM, TOOLS

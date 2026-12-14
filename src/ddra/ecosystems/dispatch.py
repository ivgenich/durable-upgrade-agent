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
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from ddra.ecosystems.python import layout as py_layout
from ddra.ecosystems.python import paths as py_paths
from ddra.sandbox import path_policy

Ecosystem = Literal["npm", "uv", "pip"]
PYTHON: frozenset[str] = frozenset({"uv", "pip"})
NPM_TEST_CMD = "npm test"
PYTHON_TEST_CMD = "python -m pytest -q"
_SKIP = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__"})
MAX_SCAN = 20_000  # paths looked at for a project in a subfolder


def classify(root_files: Mapping[str, bytes], all_paths: Iterable[str] = ()) -> py_layout.Layout | py_layout.Refusal | None:
    """The Python layout of a tree, a refusal with its reason, or None for a non-Python (npm) tree."""
    return py_layout.detect(root_files, all_paths)


def ecosystem_of(found: py_layout.Layout | py_layout.Refusal | None) -> Ecosystem:
    return found.kind if isinstance(found, py_layout.Layout) else "npm"


def _scan(root: Path) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    paths: list[str] = []
    if not root.is_dir():
        return files, paths
    for entry in sorted(root.iterdir()):
        if entry.is_file() and not entry.is_symlink() and entry.stat().st_size <= 20_000_000:
            files[entry.name] = entry.read_bytes()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP)
        here = Path(dirpath)
        for name in filenames:
            paths.append((here / name).relative_to(root).as_posix())
            if len(paths) >= MAX_SCAN:
                return files, paths
    return files, paths


def classify_dir(root: Path) -> py_layout.Layout | py_layout.Refusal | None:
    return classify(*_scan(root))


def ecosystem_of_dir(root: Path) -> Ecosystem:
    files, _ = _scan(root)
    return ecosystem_of(classify(files))


def test_cmd(ecosystem: str) -> str:
    return PYTHON_TEST_CMD if ecosystem in PYTHON else NPM_TEST_CMD


def write_refusal(ecosystem: str) -> Callable[[str], str | None]:
    """The write allowlist for a normalised repo-relative path."""
    return py_paths.write_refusal if ecosystem in PYTHON else path_policy.write_refusal


def is_deps_path(ecosystem: str, rel: str) -> bool:
    """A path read_file serves from the install snapshot (node_modules/... or site-packages/...)."""
    return py_paths.is_deps(rel) if ecosystem in PYTHON else path_policy.is_node_modules(rel)


def agent_text(ecosystem: str) -> tuple[str, list[dict[str, Any]]]:
    """The system prompt and tool definitions the model gets."""
    if ecosystem in PYTHON:
        from ddra.ecosystems.python import agent_text as py_text  # noqa: PLC0415 - keeps the npm import path as it was

        return py_text.system(ecosystem), py_text.TOOLS
    from ddra.agent.prompt import SYSTEM  # noqa: PLC0415 - agent.prompt is above this layer
    from ddra.agent.tool_schemas import TOOLS  # noqa: PLC0415

    return SYSTEM, TOOLS

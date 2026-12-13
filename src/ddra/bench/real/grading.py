"""The graded tree: base + hidden test files + the agent's (or the human's) edits, as a fresh canonical tree.

Hidden files win over edits to the same path (DepBench resets a hidden-test target before applying its test patch,
and the spike's grading rule takes such files from the hidden patch). Hidden files may be any type (fixtures, YAML),
so they become part of the base tree rather than going through the agent's write allowlist; the edits still do.
"""

import shutil
from collections.abc import Mapping
from pathlib import Path

from ddra.bench.case_load import Case
from ddra.sandbox.canonical_tree import CanonicalTree


def hidden_paths(case: Case) -> set[str]:
    if not case.hidden_dir.is_dir():
        return set()
    return {p.relative_to(case.hidden_dir).as_posix() for p in case.hidden_dir.rglob("*") if p.is_file()}


def graded_tree(case: Case, edits: Mapping[str, bytes], scratch: Path) -> CanonicalTree:
    """Copy repo/ and hidden/ into `scratch` (must not exist), load it, then apply `edits` outside the hidden files."""
    shutil.copytree(case.repo_dir, scratch, symlinks=True)
    if case.hidden_dir.is_dir():
        shutil.copytree(case.hidden_dir, scratch, symlinks=False, dirs_exist_ok=True)
    hidden = hidden_paths(case)
    graded = CanonicalTree.from_dir(scratch)
    for path, data in edits.items():
        if path not in hidden:
            graded.write(path, data, before_sha256=graded.base_sha256(path))
    return graded

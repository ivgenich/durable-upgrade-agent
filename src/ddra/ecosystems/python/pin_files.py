"""Where a Python PR's bump can be: pinned requirements / constraints files and uv.lock, at any depth.

A Dependabot `pip` PR may change `config/requirements-core.txt`, `.github/ci-requirements.txt` or
`evals/requirements.txt`, not only root files. The preflight lists every such file the PR changed and compares the
list with the files the tests install (the layout's install inputs): a change anywhere else is
`bump_outside_test_env`, named, because the sandbox would test an environment the bump never reaches.
"""

import os
from pathlib import Path, PurePosixPath

from ddra.ecosystems.python import repo_config

_SKIP = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", "site-packages"})
MAX_FILES = 50_000


def is_pin_file(rel: str) -> bool:
    name = PurePosixPath(rel).name
    return name == "uv.lock" or repo_config.is_requirements_name(name) or repo_config.is_constraints_name(name)


def _found(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP)
        for name in filenames:
            seen += 1
            if seen > MAX_FILES:
                return out
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            if is_pin_file(rel) and path.is_file() and not path.is_symlink():
                out[rel] = path
    return out


def changed(base: Path, head: Path) -> list[str]:
    """Pin files added, removed or changed between the two checkouts, sorted."""
    old, new = _found(base), _found(head)
    out = [rel for rel in sorted({*old, *new}) if rel not in old or rel not in new]
    out += [rel for rel in sorted(old.keys() & new.keys()) if old[rel].read_bytes() != new[rel].read_bytes()]
    return sorted(out)

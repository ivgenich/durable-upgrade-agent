"""Preflight: does the bump PR add, change or remove any .npmrc, .yarnrc, .yarnrc.yml or .yarnclean?

A .npmrc can point installs at another registry, attach credentials, or set options such as `script-shell` or
`node-options`. A .yarnrc can do the same for yarn v1, and its `yarn-path` makes `yarn` run a file from the repo
instead of itself. We drop every one of these from the install volume, point npm's user and global config at paths
that cannot exist and run yarn with `--no-default-rc` (sandbox/checks.py, sandbox/installers.py), but a PR that
touches one is still asking for something no dependency bump needs, so a human looks. A .yarnclean lists files
yarn deletes from node_modules at install time; it is left out of the install volume and watched the same way.
"""

import os
from pathlib import Path

from ddra.security.reasons import Finding, Reason

NPMRC = ".npmrc"
YARNRC = ".yarnrc"
YARNRC_YML = ".yarnrc.yml"
YARNCLEAN = ".yarnclean"
WATCHED = {
    NPMRC: Reason.NPMRC_CHANGED,
    YARNRC: Reason.YARNRC_CHANGED,
    YARNRC_YML: Reason.YARNRC_CHANGED,
    YARNCLEAN: Reason.YARNCLEAN_CHANGED,
}
_SKIP_DIRS = frozenset({".git", "node_modules"})


def npmrc_files(root: Path) -> dict[str, bytes]:
    """Every file or link named in WATCHED (any case) under `root`, by repo-relative path.
    Links are not followed: their target text stands in for their content."""
    found: dict[str, bytes] = {}
    if not root.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d.casefold() not in _SKIP_DIRS)
        here = Path(dirpath)
        for name in sorted([*filenames, *dirnames]):
            if name.casefold() not in WATCHED:
                continue
            full = here / name
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                found[rel] = b"symlink -> " + os.fsencode(full.readlink())
            elif full.is_file():
                found[rel] = full.read_bytes()
    return found


def check_files(base: dict[str, bytes], head: dict[str, bytes]) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(set(base) | set(head)):
        name = path.rsplit("/", 1)[-1].casefold()
        code = WATCHED.get(name, Reason.NPMRC_CHANGED)
        if path not in base:
            findings.append(Finding(code, path, f"the PR adds a {name}"))
        elif path not in head:
            findings.append(Finding(code, path, f"the PR removes a {name}"))
        elif base[path] != head[path]:
            findings.append(Finding(code, path, f"the PR changes a {name}"))
    return findings


def check(base_root: Path, head_root: Path) -> list[Finding]:
    """Findings for every .npmrc, .yarnrc or .yarnrc.yml (any depth, any case) that differs between base and head."""
    return check_files(npmrc_files(base_root), npmrc_files(head_root))

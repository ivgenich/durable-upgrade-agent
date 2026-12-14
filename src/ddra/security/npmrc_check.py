"""Preflight: does the bump PR add, change or remove any .npmrc?

A .npmrc can point installs at another registry, attach credentials, or set options such as `script-shell` or
`node-options`. We drop every .npmrc from the install volume and point npm's user and global config at paths that
cannot exist (sandbox/checks.py; npm 11 refuses /dev/null), but a PR that touches one is still asking for something no dependency bump needs, so a human looks.
"""

import os
from pathlib import Path

from ddra.security.reasons import Finding, Reason

NPMRC = ".npmrc"
_SKIP_DIRS = frozenset({".git", "node_modules"})


def npmrc_files(root: Path) -> dict[str, bytes]:
    """Every file or link named .npmrc (any case) under `root`, by repo-relative path. Links are not followed:
    their target text stands in for their content."""
    found: dict[str, bytes] = {}
    if not root.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d.casefold() not in _SKIP_DIRS)
        here = Path(dirpath)
        for name in sorted([*filenames, *dirnames]):
            if name.casefold() != NPMRC:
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
        if path not in base:
            findings.append(Finding(Reason.NPMRC_CHANGED, path, "the PR adds an .npmrc"))
        elif path not in head:
            findings.append(Finding(Reason.NPMRC_CHANGED, path, "the PR removes an .npmrc"))
        elif base[path] != head[path]:
            findings.append(Finding(Reason.NPMRC_CHANGED, path, "the PR changes an .npmrc"))
    return findings


def check(base_root: Path, head_root: Path) -> list[Finding]:
    """Findings for every .npmrc (any depth, any case) that differs between the base and head checkouts."""
    return check_files(npmrc_files(base_root), npmrc_files(head_root))

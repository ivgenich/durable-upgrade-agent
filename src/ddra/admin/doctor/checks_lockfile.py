"""Lockfile kind on the default branch, decided by the service's own code: ecosystems/dispatch.classify (uv, pip, or
why a Python-looking repo is refused), then security/lockfile_kind.detect (npm or yarn v1), as the preflight does.
The preflight reads a PR's base and head; doctor reads the default branch, where bump PRs usually point."""

from collections.abc import Callable
from typing import Any

from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, fail, ok, warn
from ddra.ecosystems import dispatch
from ddra.ecosystems.python import layout as py_layout
from ddra.ecosystems.python import repo_config
from ddra.github.errors import GitHubError
from ddra.security import lockfile_kind, lockfiles

PYTHON_ROOT = frozenset({"package.json", py_layout.PYPROJECT, py_layout.UV_LOCK, *py_layout.OTHER_MANIFESTS})
SYMLINK = "120000"


def _regular(entry: dict[str, Any]) -> bool:
    return entry.get("type") == "blob" and entry.get("mode") != SYMLINK


def _wanted_at_root(name: str) -> bool:
    low = name.casefold()
    return low in PYTHON_ROOT or low in py_layout.UNSUPPORTED_LOCKS or py_layout.is_requirements(low)


def _all_paths(entries: list[dict[str, Any]]) -> list[str]:
    """Every regular file outside the folders dispatch skips, sorted (as its own scan walks), cut at MAX_SCAN."""
    skip = dispatch.SKIP_DIRS
    paths = [str(e["path"]) for e in entries if _regular(e) and not skip & set(str(e["path"]).split("/")[:-1])]
    return sorted(paths)[: dispatch.MAX_SCAN]


def classify(f: Facts, branch: str, entries: list[dict[str, Any]]) -> Line:
    read_file: Callable[[str], bytes | None] = lambda path: f.reader.file(f.name, path, branch)  # noqa: E731
    root = {str(e["path"]): e for e in entries if "/" not in str(e["path"])}
    # As dispatch's scan: a root file that cannot be read (a link, over MAX_FILE_BYTES) is left out.
    read_root = {n: read_file(n) for n, e in root.items() if _regular(e) and _wanted_at_root(n)}
    root_files = {n: data for n, data in read_root.items() if data is not None}

    def read(rel: str) -> bytes | None:
        return read_file(rel) if repo_config.safe(rel) else None

    found = dispatch.classify(root_files, _all_paths(entries), read)
    if isinstance(found, py_layout.Layout):
        return ok("lockfile", f"Python ({found.kind}), Python {found.python}, on {branch}")
    if isinstance(found, py_layout.Refusal):
        why = f"{found.code}: {found.detail} (on {branch})"
        return fail("lockfile", why, "see docs/DECISIONS.md for what is supported")
    locks: dict[str, bytes | None] = {}
    for name in lockfile_kind.LOCK_NAMES:
        if name in root:
            # Only yarn.lock's bytes decide anything (v1 or Berry); the others are not downloaded.
            if not _regular(root[name]):
                locks[name] = None
            else:
                locks[name] = read_file(name) if name == lockfile_kind.YARN_LOCK else b""
    detected = lockfile_kind.detect(locks)
    if detected.kind is None:
        why = f"lockfile_unsupported: {detected.detail} (on {branch})"
        return fail("lockfile", why, "only npm and yarn v1 are supported")
    if lockfiles.installs_nothing(detected.kind, lockfile_kind.PACKAGE_LOCK in root):
        return fail(
            "lockfile",
            f"no_npm_lockfile: no package-lock.json, yarn.lock (v1), uv.lock or pinned requirements at the root"
            f" of {branch}",
            "commit a lockfile at the repo root",
        )
    return ok("lockfile", f"{detected.kind} ({detected.lockfile}) on {branch}")


def lockfile(f: Facts) -> Line:
    if f.repository is None:
        return warn("lockfile", "not checked: the repo could not be read", "fix the lines above")
    branch = str(f.repository.get("default_branch") or "")
    try:
        entries, truncated = f.reader.tree(f.name, branch)
        line = classify(f, branch, entries)
    except GitHubError as exc:
        return warn("lockfile", f"not read from GitHub: {exc}", "run doctor again")
    if truncated and line.status == "OK":
        why = line.why + "; GitHub cut the file list short"
        return warn("lockfile", why, "the subfolder check saw part of the tree")
    return line

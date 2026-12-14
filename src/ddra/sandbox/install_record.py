"""After the install: did it install exactly what the lockfile says, and nothing that points out of the volume?

The preflight (security.declared_deps, yarn_lock, lockfile_diff) is what keeps a PR from installing anything
else; this is a second check on the result, so a gap in the preflight fails the install instead of passing:

- LINK_CHECK runs in the install container right after the install: any symlink under a node_modules folder that
  resolves outside /sandbox (a `link:/etc` dependency) fails the install with EXIT_LINK.
- verify() compares the installer's own record of what it installed with the lockfile in the base tree. yarn v1
  writes `node_modules/.yarn-integrity`, whose `lockfileEntries` maps every pattern it resolved to a URL; each
  pattern must be a yarn.lock specifier and each URL a yarn.lock `resolved`. npm writes
  `node_modules/.package-lock.json`; each of its packages must be in package-lock.json with the same `resolved` and
  `integrity`.
"""

import json
import subprocess
from typing import Any

from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import HELPER_IMAGE, REPO_DIR, SANDBOX_USER, labels
from ddra.security.yarn_lock import YarnLockError, parse

EXIT_LINK = 97
EXIT_RECORD = 98
YARN_RECORD = "node_modules/.yarn-integrity"
NPM_RECORD = "node_modules/.package-lock.json"
MAX_RECORD_BYTES = 64 * 1024 * 1024
# GNU readlink -m resolves the whole chain without needing the target to exist; an empty answer (no GNU
# readlink) is outside /sandbox too, so the check fails closed.
LINK_CHECK = (
    f"{{ find {REPO_DIR} -path '*/node_modules/*' -type l -exec sh -c"
    ' \'for l; do case "$(readlink -m "$l")" in /sandbox/*) ;;'
    ' *) echo "ddra: $l links outside the volume" >&2; exit 1 ;; esac; done\' sh {} +'
    f" || exit {EXIT_LINK}; }}"
)


def read_record(volume: str, path: str, *, run_id: str | None = None) -> bytes | None:
    """The file at repo/`path` in the deps volume, or None if there is none."""
    script = f'f=/deps/repo/{path}; if [ -f "$f" ]; then head -c {MAX_RECORD_BYTES} "$f"; else exit 3; fi'
    args = ["docker", "run", "--rm", "--network", "none", "--read-only", "--security-opt", "no-new-privileges"]
    args += [*labels(run_id), "--cap-drop", "ALL", "--user", SANDBOX_USER, "-v", f"{volume}:/deps:ro", HELPER_IMAGE]
    proc = subprocess.run([*args, "sh", "-c", script], capture_output=True, timeout=300, check=False)  # noqa: S603
    if proc.returncode == 3:
        return None
    if proc.returncode != 0:
        raise RuntimeError(f"reading {path} from the deps volume failed (rc {proc.returncode})")
    return proc.stdout


def _json(data: bytes) -> dict[str, Any] | None:
    try:
        doc = json.loads(data)
    except ValueError, UnicodeDecodeError:
        return None
    return doc if isinstance(doc, dict) else None


def verify_yarn(lock: bytes, record: bytes | None) -> str | None:
    """None when every pattern yarn resolved is in yarn.lock with the same URL; else what is wrong."""
    try:
        entries = parse(lock)
    except YarnLockError as exc:
        return f"yarn.lock: {exc}"
    if record is None:
        return None if not entries else f"yarn wrote no {YARN_RECORD}"
    doc = _json(record)
    resolved_by = doc.get("lockfileEntries") if doc else None
    if not isinstance(resolved_by, dict):
        return f"{YARN_RECORD} has no lockfileEntries map"
    locked = {spec for e in entries.values() for spec in e.specifiers}
    urls = {e.resolved for e in entries.values()}
    for pattern, url in sorted(resolved_by.items()):
        if pattern not in locked:
            return f"yarn installed {pattern!r}, which yarn.lock does not have"
        # Not per pattern: in a workspace yarn can record a pattern against another entry's URL (decap-cms 5178
        # records react-redux@^4.0.0 with the 7.2.3 tarball, both locked); every URL must still be a yarn.lock one.
        if url not in urls:
            return f"yarn installed {pattern!r} from {str(url)[:200]!r}, which yarn.lock does not have"
    return None


def verify_npm(lock: bytes, record: bytes | None) -> str | None:
    """None when every package npm recorded is in package-lock.json with the same resolved URL and integrity."""
    doc = _json(lock)
    packages = doc.get("packages") if doc else None
    if not isinstance(packages, dict):
        return None  # lockfileVersion 1: the preflight already sends it to a human; nothing to compare with
    if record is None:
        return None if not any(packages.keys() - {""}) else f"npm wrote no {NPM_RECORD}"
    hidden = _json(record)
    installed = hidden.get("packages") if hidden else None
    if not isinstance(installed, dict):
        return f"{NPM_RECORD} has no packages map"
    for path, meta in sorted(installed.items()):
        want = packages.get(path)
        if not isinstance(want, dict) or not isinstance(meta, dict):
            return f"npm installed {path!r}, which package-lock.json does not have"
        for field in ("resolved", "integrity"):
            if field in meta and meta[field] != want.get(field):
                return f"npm installed {path!r} with another {field} than package-lock.json"
    return None


def verify(kind: str, tree: CanonicalTree, record: bytes | None) -> str | None:
    if kind == "yarn":
        return verify_yarn(tree.base_bytes("yarn.lock") or b"", record)
    return verify_npm(tree.base_bytes("package-lock.json") or b"", record)


def record_path(kind: str) -> str:
    return YARN_RECORD if kind == "yarn" else NPM_RECORD

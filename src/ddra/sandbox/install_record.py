"""After the install: did it install exactly what the lockfile says, and nothing that points out of the volume?

The preflight (security.declared_deps, yarn_lock, lockfile_diff) is what keeps a PR from installing anything
else; this is a second check on the result, so a gap in the preflight fails the install instead of passing:

- LINK_CHECK runs in the install container right after the install: any symlink under a node_modules folder that
  resolves outside /sandbox (a `link:/etc` dependency) fails the install with EXIT_LINK.
- verify() compares the installer's own record of what it installed with the lockfile in the base tree. yarn v1
  writes `node_modules/.yarn-integrity`, whose `lockfileEntries` maps every pattern it resolved to a URL; each
  URL must be a yarn.lock `resolved` (a tarball the lockfile pins with its integrity), and the map must not be
  empty when yarn.lock is not. npm writes `node_modules/.package-lock.json`; each of its packages must be in
  package-lock.json with the same `resolved` and `integrity`.
- verify_installed() does not trust those records (code that runs during the install can rewrite them): it reads
  the package.json of every package in the install tree (`node_modules/<name>`, nested `node_modules` included)
  and requires each (name, version) to be a yarn.lock entry for that name, or for npm the package-lock.json entry
  at that path. npm's lockfile lists bundled packages (`inBundle`) with their versions, so npm needs no exception.
  yarn.lock does not list them; for yarn, a package yarn.lock does not pin passes only when it is byte for byte
  in a pinned parent's own tarball, proved by that tarball's hash (sandbox.yarn_bundled). A declared bundled
  package the tarball does not ship (yarn v1 fetches it live) gets no pass.

Code that runs during the install can still rewrite a package's files and keep its package.json, so none of this
is the primary control: with install scripts off, only a dependency that runs code at install time (a git
dependency's `prepare`) can tamper, and the preflight refuses those before anything installs.
"""

import json
import re
import subprocess
import uuid
from collections.abc import Callable
from typing import Any

from ddra.sandbox import docker_host
from ddra.sandbox.bounded_capture import capture
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import HELPER_IMAGE, REPO_DIR, SANDBOX_USER, labels, remove_quietly, resource_name
from ddra.sandbox.yarn_bundled import Bundled, BundleReader
from ddra.security.yarn_lock import YarnLockError, parse

EXIT_LINK = 97
EXIT_RECORD = 98
YARN_RECORD = "node_modules/.yarn-integrity"
NPM_RECORD = "node_modules/.package-lock.json"
MAX_RECORD_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 32 * 1024 * 1024  # @mui/icons-material's package.json is over 1 MiB
MAX_MANIFESTS_BYTES = 512 * 1024 * 1024
# A package the installer placed: a folder outside every node_modules, then one or more node_modules/<name>
# (<name> may be @scope/name; no name starts with a dot). A package.json deeper inside a package (a test fixture
# in its tarball) is not one.
_INSTALLED = re.compile(
    r"(?P<prefix>(?:[^/]+/)*?)(?P<chain>(?:node_modules/(?:@[^/.][^/]*/)?[^/.][^/]*/)+)package\.json"
)
# GNU readlink -m resolves the whole chain without needing the target to exist; an empty answer (no GNU
# readlink) is outside /sandbox too, so the check fails closed.
LINK_CHECK = (
    f"{{ find {REPO_DIR} -path '*/node_modules/*' -type l -exec sh -c"
    ' \'for l; do case "$(readlink -m "$l")" in /sandbox/*) ;;'
    ' *) echo "ddra: $l links outside the volume" >&2; exit 1 ;; esac; done\' sh {} +'
    f" || exit {EXIT_LINK}; }}"
)


READ_MANIFESTS_TIMEOUT_S = 600


def helper_argv(volume: str, run_id: str | None, name: str | None = None) -> list[str]:
    """`docker run` of the helper image on the deps volume, read-only, with no daemon-side copy of the output."""
    args = ["docker", "run", "--rm", "--quiet", *docker_host.runtime_flags(), "--log-driver", "none"]
    args += ["--name", name] if name else []
    args += ["--network", "none", "--read-only", "--security-opt", "no-new-privileges"]
    return [
        *args,
        *labels(run_id),
        "--cap-drop",
        "ALL",
        "--user",
        SANDBOX_USER,
        "-v",
        f"{volume}:/deps:ro",
        HELPER_IMAGE,
    ]


def read_record(volume: str, path: str, *, run_id: str | None = None) -> bytes | None:
    """The file at repo/`path` in the deps volume, or None if there is none (`head -c` bounds what it prints)."""
    script = f'f=/deps/repo/{path}; if [ -f "$f" ]; then head -c {MAX_RECORD_BYTES} "$f"; else exit 3; fi'
    args = helper_argv(volume, run_id)
    proc = subprocess.run([*args, "sh", "-c", script], capture_output=True, timeout=300, check=False)  # noqa: S603
    if proc.returncode == 3:
        return None
    if proc.returncode != 0:
        raise RuntimeError(f"reading {path} from the deps volume failed (rc {proc.returncode})")
    return proc.stdout


def read_installed(volume: str, *, run_id: str | None = None) -> dict[str, bytes]:
    """repo-relative path -> bytes of every regular package.json under a node_modules folder in the deps volume
    (find does not follow symlinks, so a workspace link is not walked twice)."""
    emit = f'for f; do printf "%s\\0" "${{f#./}}"; head -c {MAX_MANIFEST_BYTES + 1} "$f"; printf "\\0"; done'
    find = "find . -path '*/node_modules/*' -name package.json -type f -print0"
    # pipefail: a folder find cannot read (install-time code can chmod one) fails the read instead of hiding it.
    script = f"set -o pipefail; cd /deps/repo && {find} | xargs -0 -r sh -c '{emit}' sh"
    # Read through a bounded capture: past MAX_MANIFESTS_BYTES the container is removed and the read fails, so a
    # crafted install tree cannot make the host hold more than about that.
    name = resource_name(run_id or volume, f"manifests-{uuid.uuid4().hex[:8]}")
    got = capture(
        [*helper_argv(volume, run_id, name), "sh", "-c", script],
        timeout_s=READ_MANIFESTS_TIMEOUT_S,
        keep_bytes=MAX_MANIFESTS_BYTES,
        max_bytes=MAX_MANIFESTS_BYTES,
        on_overflow=lambda budget_s: remove_quietly(name, budget_s),
    )
    if got.timed_out:
        remove_quietly(name, 15.0)
    if got.returncode != 0 or got.timed_out or got.overflowed:
        why = "timed out" if got.timed_out else f"over {MAX_MANIFESTS_BYTES} bytes" if got.overflowed else ""
        raise RuntimeError(
            f"reading the installed package.json files failed (rc {got.returncode}{' ' + why if why else ''})"
        )
    parts = got.stdout.split(b"\0")
    if parts[-1] != b"" or len(parts) % 2 != 1:
        raise RuntimeError("reading the installed package.json files: a file holds a NUL byte")
    return {parts[i].decode("utf-8", "surrogateescape"): parts[i + 1] for i in range(0, len(parts) - 1, 2)}


def verify_installed(
    kind: str, tree: CanonicalTree, manifests: dict[str, bytes], reader: BundleReader | None = None
) -> str | None:
    """None when every installed package's (name, version) is one the base lockfile pins; else what is wrong.
    yarn: `reader` (the run's yarn cache and installed files) lets a package shipped in a pinned parent's tarball
    pass; without it none does."""
    lock = tree.base_bytes("yarn.lock" if kind == "yarn" else "package-lock.json") or b""
    committed = set(tree.list_files())
    if kind == "yarn":
        try:
            entries = parse(lock)
        except YarnLockError as exc:
            return f"yarn.lock: {exc}"
        pinned = {(name, e.version) for e in entries.values() for name in e.names()}
        bundled = Bundled(entries, manifests, reader) if reader is not None else None

        def yarn_locked(key: str, name: str, version: str) -> bool:
            return (name, version) in pinned or (bundled is not None and bundled.accepts(key))

        problem = _check_installed(manifests, committed, yarn_locked)
        if problem and bundled is not None:  # the overlay rule's own reason, when it was the one that refused
            problem += "".join(f" ({why})" for key, why in bundled.why.items() if f"installed {key} is " in problem)
        return problem
    doc = _json(lock)
    packages = doc.get("packages") if doc else None
    if not isinstance(packages, dict):
        return None  # lockfileVersion 1: the preflight already sends it to a human

    def locked(key: str, _name: str, version: str) -> bool:
        want = packages.get(key)
        return isinstance(want, dict) and want.get("version") == version

    return _check_installed(manifests, committed, locked)


def _check_installed(
    manifests: dict[str, bytes], committed: set[str], locked: Callable[[str, str, str], bool]
) -> str | None:
    docs = {path: _json(data) if len(data) <= MAX_MANIFEST_BYTES else None for path, data in manifests.items()}
    for path in sorted(docs):
        m = _INSTALLED.fullmatch(path)
        if m is None or path in committed or "node_modules/" in m["prefix"]:
            continue  # inside a package's own files, or a file the repo itself holds
        key = (m["prefix"] + m["chain"]).rstrip("/")
        doc = docs[path]
        version = doc.get("version") if doc else None
        name = key.rsplit("node_modules/", 1)[1]
        if not isinstance(version, str):
            return (
                f"installed {key} has no readable package.json version (not JSON, or over {MAX_MANIFEST_BYTES} bytes)"
            )
        if not locked(key, name, version):
            return f"installed {key} is {name}@{version[:80]}, which the lockfile does not pin"
    return None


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
    if not isinstance(resolved_by, dict) or (entries and not resolved_by):
        return f"{YARN_RECORD} has no lockfileEntries map, or an empty one while yarn.lock is not empty"
    urls = {e.resolved for e in entries.values()}
    for pattern, url in sorted(resolved_by.items()):
        # Not per pattern: yarn resolves a transitive range yarn.lock lacks (decap-cms 6305: debug@^4.3.3) against
        # a locked version, and in a workspace records a pattern against another entry's URL (decap-cms 5178:
        # react-redux@^4.0.0 with the 7.2.3 tarball). What it fetched must still be a tarball yarn.lock pins.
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

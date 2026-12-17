"""yarn v1: did the install fetch anything yarn.lock does not pin? Read from yarn's own cache, not its record.

Every package yarn fetches gets a cache entry with a `.yarn-metadata.json` (sandbox.yarn_cache). Its
`remote.resolved` is the URL yarn fetched and its `manifest.version` the version it got. Each entry must name a
yarn.lock `resolved` URL, with that entry's version. An entry without readable metadata fails too.

The resolved URL is what makes this safe. `manifest.version` comes from the fetched package itself, so a tarball
can claim any version; only the URL, written by yarn from where it fetched, ties the entry to yarn.lock.

This repeats the `.yarn-integrity` check (install_record.verify_yarn) from a second source. It matters for bundled
packages: yarn v1 can fetch a package live and merge its files into a bundled copy inside a pinned parent
(sandbox.yarn_bundled), and the live fetch shows up here as an entry yarn.lock does not have.
"""

import json
from collections.abc import Mapping, Sequence

from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.security.yarn_lock import YarnEntry, YarnLockError, parse


def check(entries: Mapping[str, YarnEntry], metadata: Sequence[tuple[str, bytes]]) -> str | None:
    """None when every cache entry is a package yarn.lock pins; else what is wrong."""
    pinned: dict[str, set[str]] = {}
    for entry in entries.values():
        if entry.resolved and entry.version:
            pinned.setdefault(entry.resolved, set()).add(entry.version)
    for name, data in sorted(metadata):
        try:
            doc = json.loads(data) if data else None
        except ValueError, UnicodeDecodeError:
            doc = None
        remote = doc.get("remote") if isinstance(doc, dict) else None
        manifest = doc.get("manifest") if isinstance(doc, dict) else None
        url = remote.get("resolved") if isinstance(remote, dict) else None
        version = manifest.get("version") if isinstance(manifest, dict) else None
        if not isinstance(url, str) or not isinstance(version, str):
            return f"yarn cache entry {name[:200]!r} has no readable .yarn-metadata.json"
        if version not in pinned.get(url, set()):
            return f"yarn fetched {url[:200]!r} ({version[:80]}), which yarn.lock does not pin"
    return None


def check_tree(tree: CanonicalTree, metadata: Sequence[tuple[str, bytes]]) -> str | None:
    """check() against the base tree's yarn.lock."""
    try:
        entries = parse(tree.base_bytes("yarn.lock") or b"")
    except YarnLockError as exc:
        return f"yarn.lock: {exc}"
    return check(entries, metadata)

"""yarn v1: a pinned copy that yarn unpacked into a bundled package's folder, on top of the bundled files.

The parent P ships N in its tarball (bundleDependencies). P also depends on N with a range, and yarn.lock resolves
that range to another version of N (with its integrity). When yarn cannot hoist that version, it unpacks it into
`P/node_modules/N`, where the bundled copy already is. It does not overwrite: every bundled file stays as it was,
and the files only the pinned copy has are added. Shadow case web-threeds#46 (yarn 1.22.22): `npm@10.9.4` bundles
chalk 5.4.1 and depends on `chalk ^5.4.1`, which yarn.lock resolves to 5.6.2; the folder ended up with the bundled
package.json and code plus five files only 5.6.2 ships (readme.md and four .d.ts files).

`extras_pinned` passes such a folder only when all of this holds (sandbox.yarn_bundled has already proved P's
tarball and that N's package.json is the bundled one):
- N sits right under P (`P/node_modules/N`), not deeper;
- P's package.json (the one in its pinned tarball) lists N in `dependencies` or `optionalDependencies` with a
  range R, and yarn.lock has an entry for exactly `N@R` with a version and an integrity;
- a cached tarball for N hashes to that integrity;
- every bundled file of N is on disk with the bundled sha256 (nothing was replaced);
- every other file of the folder is in that pinned tarball at the same path with the same sha256.
So every byte in the folder comes from a tarball yarn.lock pins by hash. A file from a live fetch (checker round
2, S1), from a version of N that yarn.lock does not give for R, or changed in any way is still refused.
"""

import json
from collections.abc import Callable, Collection, Mapping
from typing import Any, Protocol

from ddra.sandbox.tarball_files import OTHER, TWICE, file_hashes, matches
from ddra.security.yarn_lock import YarnEntry

_DEP_FIELDS = ("dependencies", "optionalDependencies")


class TarballReader(Protocol):
    def tarball(self, name: str, wanted: Callable[[bytes], bool]) -> bytes | None: ...


def pinned_entry(entries: Mapping[str, YarnEntry], parent_doc: Mapping[str, Any], name: str) -> YarnEntry | None:
    """The yarn.lock entry for the range P's own package.json gives `name`, when it has a version and an integrity."""
    ranges = {
        r
        for field in _DEP_FIELDS
        if isinstance(deps := parent_doc.get(field), dict) and isinstance(r := deps.get(name), str)
    }
    if len(ranges) != 1:
        return None
    spec = f"{name}@{ranges.pop()}"
    found = [e for e in entries.values() if spec in e.specifiers]
    if len(found) != 1 or found[0].version is None or not (found[0].integrity or "").strip():
        return None
    return found[0]


def pinned_files(reader: TarballReader, name: str, entry: YarnEntry, keep: Collection[str]) -> dict[str, str] | None:
    """path -> sha256, for the paths in `keep` only, of the cached tarball for `name` that hashes to the entry's
    integrity; None if none does (or it cannot be read). The rest of the tarball's map is dropped at once."""
    integrity = entry.integrity or ""
    tarball = reader.tarball(name, lambda data: matches(integrity, data))
    found = file_hashes(tarball) if tarball is not None else None
    del tarball
    return None if found is None else {path: found[path] for path in keep if path in found}


def extras_pinned(bundled: Mapping[str, str], on_disk: Mapping[str, str], pinned: Mapping[str, str]) -> bool:
    """The folder's files (`on_disk`, path under N -> sha256) are the bundled ones, unchanged, plus files that are
    in the pinned tarball with the same sha256. There must be at least one such extra file."""
    if any(on_disk.get(path) != digest for path, digest in bundled.items()):
        return False
    extras = {path: digest for path, digest in on_disk.items() if path not in bundled}
    if not extras:
        return False
    return all(digest not in {OTHER, TWICE} and pinned.get(path) == digest for path, digest in extras.items())


def parent_doc(data: bytes | None) -> dict[str, Any]:
    try:
        doc = json.loads(data) if data is not None else None
    except ValueError, UnicodeDecodeError:
        return {}
    return doc if isinstance(doc, dict) else {}

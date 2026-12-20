"""yarn v1: a package that came inside a pinned parent's own tarball (bundleDependencies) is as pinned as the parent.

A package such as `npm` ships its dependencies inside its tarball, under its own `node_modules`. yarn.lock lists the
parent with its integrity, not the packages in its tarball, so install_record's pin check refused them
(shadow: web-threeds#46, `node_modules/npm/node_modules/@npmcli/promise-spawn`).

`Bundled.accepts(key)` passes an installed package that yarn.lock does not pin only when all of this holds for an
enclosing package P (`<P>/node_modules/...`, the nearest P is tried before outer ones):
- P's (name, version) is a yarn.lock entry with an integrity hash;
- one of the cached tarballs for P's name (yarn's own copy in its cache, read back from the deps volume) hashes to
  that integrity, with the strongest algorithm the entry lists;
- that tarball's package.json is byte for byte P's installed package.json, and it declares `bundleDependencies`
  (or `bundledDependencies`): a non-empty list, or true;
- every file of the package's folder outside its own `node_modules` is in that tarball at the same place under P
  with the same sha256, and the folder holds no other file and no link. One exception, for a package right under
  P: the extra files of the pinned copy yarn unpacks on top of the bundled one, proved by that copy's own
  yarn.lock integrity (sandbox.yarn_overlay; at most MAX_PINNED_COPIES copies are read per install);
- every file inside its own `node_modules` is either in that tarball at that path with the same sha256, or under
  a nested package folder that is itself pinned or passes this same check. Anything else (a loose file, a
  folder with no package.json, a link) fails.
At most MAX_PARENTS parents are tried per install; past that nothing more passes.

The tarball is the proof, not the declaration: yarn v1 fetches a declared bundled dependency the tarball does not
ship, live and unpinned (review P4), and that package is not in the tarball, so it stays refused. The declared
list itself is not required to name the package: npm packs the bundled names and everything they depend on
(npm 10.9.11 ships 174 top-level packages and lists 68), and the hash covers all of it.

Every file is compared, not only package.json: yarn v1 can fetch a package live and merge its files into the
bundled copy, keeping the bundled package.json (checker round 2, S1). sandbox.yarn_fetched also refuses the live
fetch itself (docs/THREAT_MODEL.md, "yarn bundled dependencies").
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ddra.sandbox import yarn_overlay
from ddra.sandbox.tarball_files import OTHER, TWICE, file_hashes, matches
from ddra.security.yarn_lock import YarnEntry

MAX_PARENTS = 16  # bundling parents read back per install (each starts a few helper containers)
MAX_PINNED_COPIES = 16  # pinned copies unpacked over a bundled folder read back per install (yarn_overlay)
_SEP = "/node_modules/"


class BundleReader(Protocol):
    """What the check reads back from the deps volume (sandbox.yarn_cache.CacheReader)."""

    def tarball(self, name: str, wanted: Callable[[bytes], bool]) -> bytes | None: ...

    def files(self, package_key: str) -> dict[str, str] | None: ...


@dataclass(frozen=True)
class _Proof:
    packed: dict[str, str]  # the pinned tarball: path under P -> sha256
    installed: dict[str, str]  # P's installed node_modules: path under P -> sha256


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _declares_bundle(doc: Mapping[str, Any]) -> bool:
    bundled = doc.get("bundleDependencies", doc.get("bundledDependencies"))
    return bundled is True or (isinstance(bundled, list) and len(bundled) > 0)


def _json(data: bytes | None) -> dict[str, Any] | None:
    try:
        doc = json.loads(data) if data is not None else None
    except ValueError, UnicodeDecodeError:
        return None
    return doc if isinstance(doc, dict) else None


def enclosing(key: str) -> list[str]:
    """The package keys that enclose `key`, the nearest one leading (`a/node_modules/p/node_modules/q` -> [.../p])."""
    out: list[str] = []
    at = key.rfind(_SEP)
    while at > 0:
        parent = key[:at]
        if "node_modules/" in parent:
            out.append(parent)
        at = key.rfind(_SEP, 0, at)
    return out


def _own_files(files: Mapping[str, str], folder: str) -> dict[str, str]:
    """The files of the package at `folder`, without those of the packages in its own node_modules."""
    prefix, nested = f"{folder}/", f"{folder}/node_modules/"
    return {p: h for p, h in files.items() if p.startswith(prefix) and not p.startswith(nested)}


def _package_folders(path: str) -> list[str]:
    """The package folders (`.../node_modules/<name>`, scoped names too) that hold the file at `path`, deepest
    leading."""
    segments = path.split("/")[:-1]
    out: list[str] = []
    for i, segment in enumerate(segments):
        if segment != "node_modules" or i + 1 >= len(segments):
            continue
        end = i + 3 if segments[i + 1].startswith("@") else i + 2
        if end <= len(segments) and all(s and not s.startswith(".") for s in segments[i + 1 : end]):
            out.append("/".join(segments[:end]))
    return out[::-1]


class Bundled:
    """Decides, per unpinned installed package, whether it came inside a pinned parent's tarball."""

    def __init__(self, entries: Mapping[str, YarnEntry], manifests: Mapping[str, bytes], reader: BundleReader):
        self._integrity: dict[tuple[str, str], list[str]] = {}
        for entry in entries.values():
            if entry.version is not None and entry.integrity and entry.integrity.strip():
                for name in entry.names():
                    self._integrity.setdefault((name, entry.version), []).append(entry.integrity)
        self._pinned = {(name, e.version) for e in entries.values() for name in e.names()}
        self._entries = entries
        self._copies_read = 0  # pinned copies read back (yarn_overlay), capped at MAX_PINNED_COPIES
        self.why: dict[str, str] = {}  # package key -> why the overlay rule refused it, when it was tried
        self._manifests = manifests
        self._reader = reader
        self._proofs: dict[str, _Proof | None] = {}
        self._accepted: dict[str, bool] = {}
        self._read = 0

    def accepts(self, key: str) -> bool:
        if key not in self._accepted:
            self._accepted[key] = False  # while it is being decided: a cycle proves nothing
            self._accepted[key] = self._accepts(key)
        return self._accepted[key]

    def _accepts(self, key: str) -> bool:
        installed = self._manifests.get(f"{key}/package.json")
        if installed is None:
            return False
        for parent in enclosing(key):
            rel = key[len(parent) + 1 :]
            if not rel.startswith("node_modules/") or any(s in {"", ".", ".."} for s in rel.split("/")):
                return False
            proof = self._proof(parent)
            if proof is None or proof.packed.get(f"{rel}/package.json") != _sha(installed):
                continue
            packed, on_disk = _own_files(proof.packed, rel), _own_files(proof.installed, rel)
            if {OTHER, TWICE} & set(packed.values()):
                return False
            if packed != on_disk and not self._overlaid(key, parent, rel, packed, on_disk):
                return False
            nested = f"{rel}/node_modules/"
            return all(
                self._accounted(parent, nested, path, digest, proof)
                for path, digest in proof.installed.items()
                if path.startswith(nested)
            )
        return False

    def _overlaid(self, key: str, parent: str, rel: str, packed: dict[str, str], on_disk: dict[str, str]) -> bool:
        """The bundled files of `rel`, unchanged, plus files of the pinned copy yarn unpacked on top
        (sandbox.yarn_overlay). Only for a package right under the parent. A refusal after the copy was looked
        for is kept in `why`."""
        name = rel.removeprefix("node_modules/")
        segments = name.split("/")
        if len(segments) != (2 if name.startswith("@") else 1) or "node_modules" in segments:
            return False
        entry = yarn_overlay.pinned_entry(
            self._entries, yarn_overlay.parent_doc(self._manifests.get(f"{parent}/package.json")), name
        )
        if entry is None:
            return False
        prefix = f"{rel}/"
        bundled = {p.removeprefix(prefix): h for p, h in packed.items()}
        folder = {p.removeprefix(prefix): h for p, h in on_disk.items()}
        if self._copies_read >= MAX_PINNED_COPIES:
            self.why[key] = f"more than {MAX_PINNED_COPIES} pinned copies over bundled folders; not read"
            return False
        self._copies_read += 1
        pinned = yarn_overlay.pinned_files(self._reader, name, entry, keep=folder.keys() - bundled.keys())
        if pinned is None:
            self.why[key] = f"no cached tarball for {name[:100]} matches yarn.lock's integrity for {entry.key[:100]}"
            return False
        return yarn_overlay.extras_pinned(bundled, folder, pinned)

    def _accounted(self, parent: str, nested: str, path: str, digest: str, proof: _Proof) -> bool:
        """A file in a bundled package's own node_modules: in the parent tarball at that path with the same sha256,
        or under a nested package that is itself pinned or proved bundled."""
        if digest not in {OTHER, TWICE} and proof.packed.get(path) == digest:
            return True
        folders = [f for f in _package_folders(path) if f.startswith(nested)]  # inside the package, not itself
        return any(self._pinned_or_bundled(f"{parent}/{folder}") for folder in folders)

    def _pinned_or_bundled(self, key: str) -> bool:
        doc = _json(self._manifests.get(f"{key}/package.json"))
        version = doc.get("version") if doc else None
        if not isinstance(version, str):
            return False
        return (key.rsplit("node_modules/", 1)[1], version) in self._pinned or self.accepts(key)

    def _proof(self, parent: str) -> _Proof | None:
        if parent not in self._proofs:
            self._proofs[parent] = self._prove(parent)
        return self._proofs[parent]

    def _prove(self, parent: str) -> _Proof | None:
        """The parent's tarball files and installed files, when the tarball is the pinned one and its package.json
        is the installed one."""
        own = self._manifests.get(f"{parent}/package.json")
        doc = _json(own)
        version = doc.get("version") if doc else None
        if own is None or doc is None or not isinstance(version, str) or not _declares_bundle(doc):
            return None
        name = parent.rsplit("node_modules/", 1)[1]
        hashes = self._integrity.get((name, version))
        if not hashes or self._read >= MAX_PARENTS:
            return None
        self._read += 1
        tarball = self._reader.tarball(name, lambda data: any(matches(h, data) for h in hashes))
        packed = file_hashes(tarball) if tarball is not None else None
        del tarball
        if packed is None or packed.get("package.json") != _sha(own):
            return None
        installed = self._reader.files(parent)
        return _Proof(packed, installed) if installed is not None else None

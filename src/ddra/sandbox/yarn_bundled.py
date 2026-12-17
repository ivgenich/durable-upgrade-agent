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
- that tarball holds the package's package.json at the same place under P, once, byte for byte the installed one.

The tarball is the proof, not the declaration: yarn v1 fetches a declared bundled dependency the tarball does not
ship, live and unpinned (review P4), and that package is not in the tarball, so it stays refused. The declared
list itself is not required to name the package: npm packs the bundled names and everything they depend on
(npm 10.9.11 ships 174 top-level packages and lists 68), and the hash covers all of it.

Only package.json bytes are compared, not every file of the package. With install scripts off, nothing else
writes under P during the install (docs/THREAT_MODEL.md, "yarn bundled dependencies").
"""

import base64
import hashlib
import io
import json
import tarfile
from collections.abc import Callable, Mapping
from typing import Any

from ddra.security.yarn_lock import YarnEntry

# Strongest to weakest; anything else in an integrity string is ignored.
_ALGORITHMS = ("sha512", "sha384", "sha256", "sha1")
MAX_MEMBERS = 200_000
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 32 * 1024 * 1024
_SEP = "/node_modules/"

TarballLoader = Callable[[str], list[bytes]]  # package name -> the cached tarballs yarn kept for that name


def matches(integrity: str, data: bytes) -> bool:
    """True when `data` has the hash of the strongest algorithm `integrity` lists (any of its hashes for that one)."""
    by_algo: dict[str, set[str]] = {}
    for item in integrity.split():
        algo, sep, digest = item.partition("-")
        if sep and algo in _ALGORITHMS:
            by_algo.setdefault(algo, set()).add(digest.split("?", 1)[0])
    for algo in _ALGORITHMS:
        if algo in by_algo:
            return base64.b64encode(hashlib.new(algo, data).digest()).decode() in by_algo[algo]
    return False


def package_jsons(tarball: bytes) -> dict[str, bytes | None] | None:
    """Every package.json in the tarball by its path without the top folder; None (for that path) when it appears
    twice. None for the whole tarball when it cannot be read or is past the size caps."""
    found: dict[str, bytes | None] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
            for count, member in enumerate(tar, start=1):
                total += max(member.size, 0)
                if count > MAX_MEMBERS or total > MAX_UNPACKED_BYTES:
                    return None
                name = member.name.removeprefix("./")
                rel = name.split("/", 1)[1] if "/" in name else ""
                if rel != "package.json" and not rel.endswith("/package.json"):
                    continue
                if rel in found:
                    found[rel] = None
                    continue
                handle = tar.extractfile(member) if member.isfile() else None
                data = handle.read(MAX_MANIFEST_BYTES + 1) if handle else None
                found[rel] = data if data is not None and len(data) <= MAX_MANIFEST_BYTES else None
    except tarfile.TarError, OSError, EOFError, ValueError:
        return None
    return found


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


class Bundled:
    """Decides, per unpinned installed package, whether it came inside a pinned parent's tarball."""

    def __init__(self, entries: Mapping[str, YarnEntry], manifests: Mapping[str, bytes], load: TarballLoader):
        self._integrity: dict[tuple[str, str], list[str]] = {}
        for entry in entries.values():
            if entry.version is not None and entry.integrity and entry.integrity.strip():
                for name in entry.names():
                    self._integrity.setdefault((name, entry.version), []).append(entry.integrity)
        self._manifests = manifests
        self._load = load
        self._contents: dict[str, dict[str, bytes | None] | None] = {}  # parent key -> its proven tarball's files

    def accepts(self, key: str) -> bool:
        installed = self._manifests.get(f"{key}/package.json")
        if installed is None:
            return False
        for parent in enclosing(key):
            rel = key[len(parent) + 1 :]
            if not rel.startswith("node_modules/") or any(s in {"", ".", ".."} for s in rel.split("/")):
                return False
            files = self._parent_files(parent)
            if files is not None and files.get(f"{rel}/package.json") == installed:
                return True
        return False

    def _parent_files(self, parent: str) -> dict[str, bytes | None] | None:
        if parent not in self._contents:
            self._contents[parent] = self._prove(parent)
        return self._contents[parent]

    def _prove(self, parent: str) -> dict[str, bytes | None] | None:
        """The parent's tarball files, when the tarball is the pinned one and matches what is installed."""
        own = self._manifests.get(f"{parent}/package.json")
        doc = _json(own)
        version = doc.get("version") if doc else None
        if own is None or doc is None or not isinstance(version, str) or not _declares_bundle(doc):
            return None
        name = parent.rsplit("node_modules/", 1)[1]
        hashes = self._integrity.get((name, version))
        if not hashes:
            return None
        for tarball in self._load(name):
            if not any(matches(h, tarball) for h in hashes):
                continue
            files = package_jsons(tarball)
            if files is not None and files.get("package.json") == own:
                return files
        return None

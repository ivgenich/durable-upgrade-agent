"""Which packages a yarn v1 bump PR upgrades: the yarn.lock counterpart of `bumps.bumps_from_lockfiles`.

yarn.lock has no root entry, so the declared ranges come from the package.json files (the root, and in a yarn
workspace each package's own), and each range is looked up in the lockfile (`name@range` is one of an entry's
specifiers) for the version it installs. The same rules as npm: a
direct dependency's installed version wins over its declared range; a package that is not a direct dependency
counts only when no direct dependency changed, and only when base and head each lock exactly one version of it.
Never raises: unreadable input gives no bumps.
"""

import json
from collections.abc import Sequence
from typing import Any

from ddra.security.bumps import clean_range, declared_in
from ddra.security.npm_names import valid_name, valid_version
from ddra.security.risk_rules import Bump
from ddra.security.yarn_lock import YarnEntry, YarnLockError, parse, versions


def _entries(data: bytes) -> dict[str, YarnEntry]:
    try:
        return parse(data)
    except YarnLockError:
        return {}


def _pkg(data: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(data)
    except ValueError, UnicodeDecodeError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _single_versions(entries: dict[str, YarnEntry]) -> dict[str, str]:
    """name -> version, for names the lockfile locks at exactly one version."""
    seen: dict[str, set[str]] = {}
    for e in entries.values():
        if e.version:
            for name in e.names():
                seen.setdefault(name, set()).add(e.version)
    return {name: next(iter(vs)) for name, vs in seen.items() if len(vs) == 1}


def _ok(name: str, old: str, new: str) -> bool:
    return old != new and valid_name(name) and valid_version(old) and valid_version(new)


def bumps_from_yarn(base_lock: bytes, head_lock: bytes, manifests: Sequence[tuple[bytes, bytes]]) -> list[Bump]:
    """The packages the PR upgrades, sorted by name. `manifests`: (base, head) bytes of each package.json, the root
    first; a package two manifests bump keeps the first one's bump."""
    base_entries, head_entries = _entries(base_lock), _entries(head_lock)
    old_spec, new_spec = versions(base_entries), versions(head_entries)
    direct: dict[str, Bump] = {}
    direct_names: set[str] = set()
    for base_pkg, head_pkg in manifests:
        old_decl, new_decl = declared_in(_pkg(base_pkg)), declared_in(_pkg(head_pkg))
        direct_names |= set(old_decl) | set(new_decl)
        for name in sorted(set(old_decl) & set(new_decl) - set(direct)):
            old_inst, new_inst = old_spec.get(f"{name}@{old_decl[name]}"), new_spec.get(f"{name}@{new_decl[name]}")
            if old_inst and new_inst and _ok(name, old_inst, new_inst):
                direct[name] = Bump(name, old_inst, new_inst)
                continue
            old, new = clean_range(old_decl[name]), clean_range(new_decl[name])
            if _ok(name, old, new):
                direct[name] = Bump(name, old, new)
    if direct:
        return [direct[name] for name in sorted(direct)]
    old_one, new_one = _single_versions(base_entries), _single_versions(head_entries)
    return [
        Bump(name, old_one[name], new_one[name])
        for name in sorted(set(old_one) & set(new_one))
        if name not in direct_names and _ok(name, old_one[name], new_one[name])
    ]

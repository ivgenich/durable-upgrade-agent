"""Which Python packages a bump PR upgrades, read from uv.lock or the requirements files, never from the PR title.

uv.lock: a package counts if its locked version differs between base and head. Direct dependencies of the root
project (its `dependencies`, `optional-dependencies` and `dev-dependencies` in the lock) come first; transitive
packages count only when no direct one changed (a security bump of a transitive package). Requirements: a pin that
differs between the base and head file. Names are normalised (PEP 503). Never raises: unreadable input gives none.
"""

import re
import tomllib
from typing import Any

from ddra.ecosystems.python import requirements as reqs
from ddra.security.risk_rules import Bump

_VERSION = re.compile(r"^[0-9][0-9A-Za-z.+!_-]{0,63}$")
_ROOT_SOURCES = ({"virtual": "."}, {"editable": "."})


def _lock(data: bytes) -> list[dict[str, Any]]:
    try:
        packages = tomllib.loads(data.decode("utf-8")).get("package", [])
    except tomllib.TOMLDecodeError, UnicodeDecodeError:
        return []
    return [p for p in packages if isinstance(p, dict)] if isinstance(packages, list) else []


def _versions(packages: list[dict[str, Any]]) -> dict[str, str]:
    """name -> version, for names locked at exactly one version (a forked resolution is ambiguous: skipped)."""
    seen: dict[str, set[str]] = {}
    for p in packages:
        name, version = p.get("name"), p.get("version")
        if isinstance(name, str) and isinstance(version, str) and p.get("source") not in _ROOT_SOURCES:
            seen.setdefault(reqs.normalize(name), set()).add(version)
    return {n: v.pop() for n, v in seen.items() if len(v) == 1}


def _direct(packages: list[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for p in packages:
        if p.get("source") not in _ROOT_SOURCES:
            continue
        groups = [p.get("dependencies", [])]
        for table in ("optional-dependencies", "dev-dependencies"):
            extra = p.get(table)
            if isinstance(extra, dict):
                groups += list(extra.values())
        for deps in groups:
            names |= {reqs.normalize(d["name"]) for d in deps if isinstance(d, dict) and isinstance(d.get("name"), str)}
    return names


def lock_versions(data: bytes) -> dict[str, str]:
    """name -> version of every package in a uv.lock (empty when it does not parse)."""
    return _versions(_lock(data))


def _bumps(old: dict[str, str], new: dict[str, str], direct: set[str]) -> list[Bump]:
    changed = {
        n: Bump(n, old[n], new[n])
        for n in sorted(set(old) & set(new))
        if old[n] != new[n] and _VERSION.fullmatch(old[n]) and _VERSION.fullmatch(new[n])
    }
    chosen = {n: b for n, b in changed.items() if n in direct} or changed
    return [chosen[n] for n in sorted(chosen)]


def from_uv_lock(base_lock: bytes, head_lock: bytes) -> list[Bump]:
    base, head = _lock(base_lock), _lock(head_lock)
    return _bumps(_versions(base), _versions(head), _direct(base) | _direct(head))


def from_requirements(files: list[tuple[bytes, bytes]]) -> list[Bump]:
    """(base, head) bytes of each root requirements file. Every pinned name counts as direct."""
    old: dict[str, str] = {}
    new: dict[str, str] = {}
    for base, head in files:
        old |= reqs.pins(base.decode("utf-8", errors="replace"))
        new |= reqs.pins(head.decode("utf-8", errors="replace"))
    return _bumps(old, new, set(new))
